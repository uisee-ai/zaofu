"""Workdir planning and opt-in git worktree preparation."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.safety import (
    PathGuard,
    PathGuardError,
    assert_owned_workdir,
    write_workdir_owner_marker,
)
from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.setup_execution import (
    heal_empty_worktree_shell,
    non_interactive_git_env,
    run_teardown_hook,
)
from zf.runtime.worktree_env import provision_worktree_env, run_project_setup


@dataclass(frozen=True)
class WorkdirPlan:
    instance_id: str
    role_name: str
    role_kind: str
    backend: str
    workdir: str
    project_path: str
    branch_or_ref: str
    source_ref: str
    mode: str
    enabled: bool
    checkout_policy: str = ""


@dataclass(frozen=True)
class WorkdirRemovalResult:
    status: str
    workdir: str
    project_path: str
    reason: str

    @property
    def removed(self) -> bool:
        return self.status == "removed"


class WorkdirManager:
    def __init__(
        self,
        *,
        state_dir: Path,
        project_root: Path,
        config: ZfConfig,
    ) -> None:
        self.state_dir = state_dir
        self.project_root = project_root
        self.config = config
        self.root = self._resolve_root(Path(config.runtime.workdirs.root))
        PathGuard.assert_under(self.root, state_dir)

    def _resolve_root(self, root: Path) -> Path:
        if root.is_absolute():
            return root
        if root.parts and root.parts[0] == ".zf":
            return self.state_dir.joinpath(*root.parts[1:])
        return self.project_root / root

    def _frozen_input_rel_dirs(self) -> list[str]:
        raw = list(getattr(self.config.runtime.workdirs, "frozen_input_dirs", []) or [])
        out: list[str] = []
        for item in raw:
            rel = str(item or "").strip().strip("/")
            if rel and rel not in out:
                out.append(rel)
        return out

    def _ensure_worktree_git_excludes(self, project_path: Path, rel_dirs: list[str]) -> None:
        if not rel_dirs:
            return
        try:
            raw_exclude = self._git(project_path, "rev-parse", "--git-path", "info/exclude").strip()
        except Exception:
            return
        if not raw_exclude:
            return
        exclude_path = Path(raw_exclude)
        if not exclude_path.is_absolute():
            exclude_path = (project_path / exclude_path).resolve()
        try:
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
            existing_lines = {line.strip() for line in existing.splitlines() if line.strip()}
            to_add = [
                f"/{rel_dir}"
                for rel_dir in rel_dirs
                if f"/{rel_dir}" not in existing_lines and rel_dir not in existing_lines
            ]
            if to_add:
                prefix = "" if (not existing or existing.endswith("\n")) else "\n"
                with exclude_path.open("a", encoding="utf-8") as fh:
                    fh.write(prefix + "\n".join(to_add) + "\n")
        except OSError:
            return

    def _attach_frozen_input_dirs(self, project_path: Path) -> None:
        frozen_dirs = self._frozen_input_rel_dirs()
        if not frozen_dirs:
            return
        from zf.runtime.frozen_prd_bundle import attach_frozen_prd_readonly, freeze_prd_directory

        attached: list[str] = []
        for rel_dir in frozen_dirs:
            src = (self.project_root / rel_dir).resolve()
            if not src.is_dir():
                continue
            bundle_name = rel_dir.replace("/", "-").strip("-") or "inputs"
            frozen = freeze_prd_directory(self.state_dir, src, bundle_name=bundle_name)
            target = project_path / rel_dir
            if target.exists() and not target.is_symlink():
                continue
            attach_frozen_prd_readonly(Path(frozen["content_root"]), target)
            attached.append(rel_dir)
        self._ensure_worktree_git_excludes(project_path, attached)

    def _run_declared_setup(
        self,
        role: RoleConfig,
        project_path: Path,
        *,
        workspace_kind: str = "workspace",
        target_ref: str = "",
        untrusted_source: bool = False,
    ) -> None:
        """执行 project.scripts.setup(若声明)。失败 fail-closed:
        worktree 不可运行时派活只会烧 token,宁可铸造失败走既有补救。"""
        self._attach_frozen_input_dirs(project_path)
        setup = self.config.project.setup_script
        result = run_project_setup(
            project_path,
            setup,
            marker_dir=self.root / role.instance_id,
            setup_inputs=getattr(self.config.project, "setup_inputs", []),
            required_paths=self.config.runtime.workdirs.required_paths,
            setup_scope=self.config.project.setup_scope,
            project_root=self.project_root,
            state_dir=self.state_dir,
            workspace_kind=workspace_kind,
            target_ref=target_ref,
            setup_steps=getattr(self.config.project, "setup_steps", []),
            untrusted_source=untrusted_source,
            trust_policy=getattr(self.config.project, "setup_trust_policy", "trust"),
            local_setup_script=getattr(self.config.project, "local_setup_script", ""),
        )
        if not result.ok:
            from zf.runtime.environment_usage import EnvironmentInUse
            if result.approval_required:
                from zf.runtime.reader_snapshots import SetupApprovalRequiredError
                from zf.runtime.setup_execution import script_content_sha256

                raise SetupApprovalRequiredError(
                    result.detail,
                    digest=script_content_sha256(setup) if setup else "",
                )
            if workspace_kind == "reader":
                from zf.runtime.required_environment import raise_reader_setup_error

                raise_reader_setup_error(project_path, result)
            if result.waiting_for_resources:
                raise EnvironmentInUse(result.detail)
            raise RuntimeError(
                f"workdir setup failed for {role.instance_id}"
                f" (exit {result.exit_code}): {result.detail}"
            )
        from zf.runtime.required_environment import require_workspace_environment

        require_workspace_environment(
            project_path, self.config.runtime.workdirs.required_paths,
            qualified_setup=bool(setup), bootstrap_uv_dev=True,
            python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
        )

    def _reader_checkout_mode(self) -> str:
        raw = str(getattr(self.config.runtime.workdirs, "reader_checkout_mode", "auto") or "auto").strip().lower()
        return raw if raw in {"auto", "reuse_if_idle", "zero_checkout", "isolated"} else "auto"

    def _role_stage_requires_code_checkout(
        self,
        role: RoleConfig,
        *,
        allow_head_baseline: bool = False,
    ) -> bool:
        """True if any workflow stage owned by ``role`` explicitly declares a git ``target_ref``."""
        workflow = getattr(self.config, "workflow", None)
        stages = getattr(workflow, "stages", None) or []
        role_ids = {str(role.name or "").strip(), str(role.instance_id or "").strip()}
        for stage in stages:
            declared = str(getattr(stage, "target_ref", "") or "").strip()
            if not declared:
                continue
            if allow_head_baseline and declared in {"HEAD", "head"}:
                continue
            stage_roles = set()
            for attr in ("role", "roles", "owner", "members"):
                val = getattr(stage, attr, None)
                if isinstance(val, str) and val.strip():
                    stage_roles.add(val.strip())
                elif isinstance(val, (list, tuple, set)):
                    for item in val:
                        if isinstance(item, str) and item.strip():
                            stage_roles.add(item.strip())
                        elif hasattr(item, "role") and getattr(item, "role"):
                            stage_roles.add(str(getattr(item, "role")).strip())
            if stage_roles & role_ids:
                return True
        return False

    def _uses_zero_checkout(self, role: RoleConfig, role_kind: str) -> bool:
        if role_kind != "reader" or self.config.runtime.workdirs.reader_strategy == "commit_snapshot":
            return False
        mode = self._reader_checkout_mode()
        if mode == "isolated":
            return False
        if mode == "zero_checkout":
            return True
        if mode == "auto" and role.transport == "tmux":
            from zf.runtime.light_flow import light_flow_entry_triggers

            # A persistent provider holds its checkout's shared environment lock
            # even while idle. Leave the primary checkout available for L1 handoff.
            if light_flow_entry_triggers(self.config):
                return False
        from zf.runtime.frozen_prd_bundle import (
            role_is_baseline_readonly_planner,
            role_is_pure_report_judge,
        )

        if role_is_pure_report_judge(role):
            return not self._role_stage_requires_code_checkout(role)
        if role_is_baseline_readonly_planner(role):
            return not self._role_stage_requires_code_checkout(role, allow_head_baseline=True)
        return False

    def effective_project_path(self, role: RoleConfig) -> Path:
        """Return the concrete workspace path for a role (reused candidate/writer worktree, own worktree, or project_root)."""
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree":
            return Path(self.project_root)
        meta_path = Path(plan.workdir) / "meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                reused = str(meta.get("reused_workspace_path") or "").strip()
                if reused and Path(reused).is_dir():
                    return Path(reused)
                if meta.get("git_worktree_created") is False:
                    return Path(self.project_root)
            except (OSError, json.JSONDecodeError):
                pass
        project_path = Path(plan.project_path)
        if project_path.is_dir():
            return project_path
        return Path(self.project_root)

    def _find_reusable_candidate_worktree(
        self,
        target_ref: str,
        pinned_commit: str,
    ) -> Path | None:
        """Reuse an existing clean candidates/<pdd_id>/worktree when its HEAD matches pinned_commit."""
        candidates_root = self.state_dir / "candidates"
        if not candidates_root.is_dir():
            return None
        prefix = f"{self.config.runtime.git.candidate_branch_prefix}/"
        cleaned = str(target_ref or "").strip()
        if cleaned.startswith("refs/heads/"):
            cleaned = cleaned[len("refs/heads/"):]
        preferred: list[Path] = []
        if cleaned.startswith(prefix):
            pdd_id = cleaned[len(prefix):].strip("/")
            if pdd_id:
                preferred.append(candidates_root / pdd_id / "worktree")
        for entry in sorted(candidates_root.iterdir()):
            wt = entry / "worktree"
            if wt not in preferred:
                preferred.append(wt)
        for wt in preferred:
            if not wt.is_dir() or not (wt / ".git").exists():
                continue
            try:
                head = self._git(wt, "rev-parse", "HEAD").strip()
                if head != pinned_commit:
                    continue
                status = self._git(wt, "status", "--porcelain")
                if self._reader_reportable_status(wt, status).strip():
                    continue
                self._attach_frozen_input_dirs(wt)
                return wt
            except RuntimeError:
                continue
        return None

    def _find_reusable_idle_writer_worktree(
        self,
        *,
        task_id: str,
        pinned_commit: str,
    ) -> Path | None:
        """Reuse a clean writer worktree at pinned_commit only when its writer role is confirmed idle."""
        from zf.core.state.role_sessions import RoleSessionRegistry

        candidates: list[tuple[str, Path]] = []
        meta = self.task_ref_metadata(task_id) if task_id else {}
        preferred_writer = str(meta.get("writer_instance") or meta.get("instance_id") or "").strip()
        if preferred_writer:
            candidates.append((preferred_writer, self.root / preferred_writer / "project"))
        for role in (self.config.roles or []):
            if _resolve_role_kind(role) == "writer" and role.instance_id != preferred_writer:
                candidates.append((role.instance_id, self.root / role.instance_id / "project"))
        if not candidates:
            return None
        registry = RoleSessionRegistry(self.state_dir / "role_sessions.yaml", self.project_root)
        busy_states = {"busy", "working", "refreshing"}
        for inst_id, wt in candidates:
            if not wt.is_dir() or not (wt / ".git").exists():
                continue
            inst_meta = registry.instance_meta().get(inst_id, {})
            hb = inst_meta.get("last_heartbeat_payload") if isinstance(inst_meta, dict) else {}
            state = str(hb.get("state") or "").strip().lower() if isinstance(hb, dict) else ""
            if state in busy_states:
                continue
            try:
                head = self._git(wt, "rev-parse", "HEAD").strip()
                if head != pinned_commit:
                    continue
                status = self._git(wt, "status", "--porcelain")
                if self._reader_reportable_status(wt, status).strip():
                    continue
                self._attach_frozen_input_dirs(wt)
                return wt
            except RuntimeError:
                continue
        return None

    def plan(self, role: RoleConfig) -> WorkdirPlan:
        workdir = self.root / role.instance_id
        role_kind = _resolve_role_kind(role)
        source_ref = self._source_ref() if self.config.runtime.workdirs.mode == "worktree" else ""
        zero_checkout = self._uses_zero_checkout(role, role_kind)
        from zf.runtime.frozen_prd_bundle import (
            role_is_baseline_readonly_planner,
            role_is_pure_report_judge,
        )

        if zero_checkout:
            if role_is_pure_report_judge(role):
                checkout_policy = "zero_checkout_judge"
            elif role_is_baseline_readonly_planner(role):
                checkout_policy = "reuse_baseline_readonly"
            else:
                checkout_policy = "zero_checkout_reader"
        else:
            checkout_policy = ""
        return WorkdirPlan(
            instance_id=role.instance_id,
            role_name=role.name,
            role_kind=role_kind,
            backend=role.backend,
            workdir=str(workdir),
            project_path=str(workdir / "project"),
            branch_or_ref=self._branch_or_ref(role, role_kind),
            source_ref=source_ref,
            mode=self.config.runtime.workdirs.mode,
            enabled=self.config.runtime.workdirs.enabled,
            checkout_policy=checkout_policy,
        )

    def prepare(
        self,
        role: RoleConfig,
        *,
        eager_startup: bool = False,
        require_checkout: bool | None = None,
    ) -> WorkdirPlan:
        from zf.runtime.frozen_prd_bundle import should_defer_eager_workdir

        plan = self.plan(role)
        if not plan.enabled:
            return plan
        zero_checkout = (
            require_checkout is False
            or (require_checkout is not True and self._uses_zero_checkout(role, plan.role_kind))
        )
        if should_defer_eager_workdir(role, eager_startup=eager_startup) or zero_checkout:
            self._write_metadata(role, plan, git_worktree_created=False)
            return plan
        if plan.mode == "dry-run":
            self._write_metadata(role, plan, git_worktree_created=False)
            return plan
        if plan.mode == "worktree":
            if plan.role_kind == "reader" and require_checkout is not True:
                meta_path = Path(plan.workdir) / "meta.json"
                if meta_path.is_file():
                    try:
                        existing_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                        reused = str(existing_meta.get("reused_workspace_path") or "").strip()
                        if reused and Path(reused).is_dir():
                            return plan
                    except (OSError, json.JSONDecodeError):
                        pass
            # Defensive: drop any stale ``.git/worktrees/<name>`` registry
            # entry whose target path no longer exists. Without this, an
            # operator-initiated ``rm -rf .zf`` (or a non-graceful watcher
            # crash) leaves git's worktree registry stuck on prunable
            # entries, and the subsequent ``git worktree add`` fails with
            # "missing but already registered worktree".
            self._clear_stale_worktree_registration(plan)
            if plan.role_kind != "writer":
                if plan.role_kind == "reader":
                    if getattr(self.config.runtime.workdirs, "reader_strategy", "role") == "commit_snapshot":
                        from zf.runtime.reader_snapshot_runtime import persist_role_snapshot_env
                        from zf.runtime.reader_snapshots import ReaderSnapshotPool

                        pool = ReaderSnapshotPool(
                            state_dir=self.state_dir,
                            project_root=self.project_root,
                            config=self.config,
                        )
                        role_key = role.instance_id or role.name
                        lease = pool.active_lease_for_role(role_key) or pool.acquire(role, "HEAD")
                        persist_role_snapshot_env(self.state_dir, role_key, lease.env_overrides)
                        return WorkdirPlan(
                            instance_id=plan.instance_id,
                            role_name=plan.role_name,
                            role_kind=plan.role_kind,
                            backend=plan.backend,
                            workdir=lease.snapshot_dir,
                            project_path=lease.project_path,
                            branch_or_ref=lease.commit,
                            source_ref=lease.commit,
                            mode=plan.mode,
                            enabled=plan.enabled,
                        )
                    self._prepare_reader_worktree(role, plan)
                else:
                    self._write_metadata(role, plan, git_worktree_created=False)
                return plan
            self._prepare_writer_worktree(role, plan)
            self._install_local_only_push_guard(plan)
            return plan
        raise NotImplementedError(f"unsupported workdir mode: {plan.mode}")

    def _install_local_only_push_guard(self, plan: WorkdirPlan) -> None:
        """K5(2026-06-11,审计 Q2 高危 prose 补门):remote_policy=local_only
        时给**受管 writer worktree** 装 pre-push 拒绝钩。

        误伤面防护(评估时点名):worktree 默认共享主仓 .git/hooks 与
        config——直接写会拦到操作者本人。故走 `extensions.worktreeConfig`
        + `git config --worktree core.hooksPath`,作用域 = 仅本 worktree;
        主 checkout 与其他 worktree 不受影响。best-effort:失败仅降级回
        prose 提示(briefing 仍有 remote_policy 行),不阻断 spawn。
        """
        try:
            policy = str(
                getattr(self.config.runtime.git, "remote_policy", "") or ""
            )
            if policy != "local_only":
                return
            project_path = Path(plan.project_path)
            if not project_path.exists():
                return
            hooks_dir = project_path / ".zf-hooks"
            hooks_dir.mkdir(parents=True, exist_ok=True)
            hook = hooks_dir / "pre-push"
            hook.write_text(
                "#!/bin/sh\n"
                "echo 'zf: git push blocked — runtime.git.remote_policy="
                "local_only (本 worktree 受管;如需发布请走 harness 流程"
                "或调整 zf.yaml)' >&2\n"
                "exit 1\n",
                encoding="utf-8",
            )
            hook.chmod(0o755)
            # 仅本 worktree 生效的 config(主仓只开 extensions 开关,
            # 该开关本身不改变任何行为,worktree 级 config 才生效)。
            self._git(
                self.project_root, "config", "extensions.worktreeConfig", "true",
            )
            self._git(
                project_path, "config", "--worktree",
                "core.hooksPath", str(hooks_dir),
            )
        except Exception:
            return

    def _clear_stale_worktree_registration(self, plan: WorkdirPlan) -> None:
        """Best-effort: prune git worktree registry entries that point at
        non-existent paths, focusing on the path we are about to (re)create.

        Idempotent. Never raises — if pruning fails the caller's
        ``git worktree add`` will surface the real error.
        """
        try:
            self._require_git_repo()
        except RuntimeError:
            return
        project_path = Path(plan.project_path)
        if project_path.exists():
            return
        try:
            listing = self._git(
                self.project_root, "worktree", "list", "--porcelain",
            )
        except RuntimeError:
            return
        target = str(project_path.resolve())
        prunable_target = False
        current_path: str | None = None
        prunable_current = False
        for raw in listing.splitlines():
            if raw.startswith("worktree "):
                if current_path is not None and prunable_current:
                    try:
                        current_resolved = str(Path(current_path).resolve())
                    except (OSError, RuntimeError):
                        current_resolved = current_path
                    if current_resolved == target:
                        prunable_target = True
                current_path = raw[len("worktree "):].strip()
                prunable_current = False
            elif raw == "prunable" or raw.startswith("prunable "):
                prunable_current = True
        if current_path is not None and prunable_current:
            try:
                current_resolved = str(Path(current_path).resolve())
            except (OSError, RuntimeError):
                current_resolved = current_path
            if current_resolved == target:
                prunable_target = True
        if not prunable_target:
            return
        try:
            self._git(self.project_root, "worktree", "prune")
        except RuntimeError:
            return

    def _write_metadata(
        self,
        role: RoleConfig,
        plan: WorkdirPlan,
        *,
        git_worktree_created: bool,
    ) -> None:
        workdir = Path(plan.workdir)
        preserved_dependency = self._preserved_dependency_metadata(role, plan)
        if workdir.exists():
            assert_owned_workdir(workdir, state_dir=self.state_dir)
        write_workdir_owner_marker(
            workdir,
            project_name=self.config.project.name,
            instance_id=role.instance_id,
            project_root=self.project_root,
            created_by="zf-workdir-manager",
        )
        meta = {
            **asdict(plan),
            **preserved_dependency,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "git_worktree_created": git_worktree_created,
        }
        atomic_write_text(
            workdir / "meta.json",
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        )

    def _preserved_dependency_metadata(
        self,
        role: RoleConfig,
        plan: WorkdirPlan,
    ) -> dict[str, object]:
        """Keep a live writer's dependency boundary across control restarts."""
        if plan.role_kind != "writer":
            return {}
        meta_path = Path(plan.workdir) / "meta.json"
        project_path = Path(plan.project_path)
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(existing, dict):
            return {}
        if str(existing.get("instance_id") or "") != role.instance_id:
            return {}
        dependency_after = str(existing.get("dependency_after") or "").strip()
        if not dependency_after or not (project_path / ".git").exists():
            return {}
        if not self._is_ancestor(project_path, dependency_after, "HEAD"):
            return {}
        keys = (
            "dependency_base_before",
            "dependency_after",
            "dependency_refs",
            "dependency_refs_skipped",
            "dependency_refs_updated_at",
        )
        return {key: existing[key] for key in keys if key in existing}

    def _clear_dependency_metadata(
        self,
        role: RoleConfig,
        plan: WorkdirPlan,
    ) -> None:
        """Clear the previous task's boundary after an explicit writer sync."""
        meta_path = Path(plan.workdir) / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if (
            not isinstance(meta, dict)
            or str(meta.get("instance_id") or "") != role.instance_id
        ):
            return
        keys = (
            "dependency_base_before",
            "dependency_after",
            "dependency_refs",
            "dependency_refs_skipped",
            "dependency_refs_updated_at",
        )
        changed = False
        for key in keys:
            if key in meta:
                meta.pop(key)
                changed = True
        if changed:
            atomic_write_text(
                meta_path,
                json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            )

    def _prepare_writer_worktree(self, role: RoleConfig, plan: WorkdirPlan) -> None:
        self._require_git_repo()
        workdir = Path(plan.workdir)
        project_path = Path(plan.project_path)
        branch = plan.branch_or_ref

        if workdir.exists():
            assert_owned_workdir(workdir, state_dir=self.state_dir)
        else:
            write_workdir_owner_marker(
                workdir,
                project_name=self.config.project.name,
                instance_id=role.instance_id,
                project_root=self.project_root,
                created_by="zf-workdir-manager",
            )

        if project_path.exists():
            if not (project_path / ".git").exists():
                heal_empty_worktree_shell(
                    project_path,
                    extra_known_caches=self.config.runtime.workdirs.provision_paths,
                )
        if project_path.exists():
            current = self._git(project_path, "rev-parse", "--abbrev-ref", "HEAD").strip()
            if current != branch:
                status = self._git(project_path, "status", "--porcelain").strip()
                if status:
                    self._stash_dirty_worktree(
                        project_path,
                        role.instance_id,
                        reason=f"branch-mismatch:{current}->{branch}",
                    )
                self._ensure_branch(branch)
                self._git(project_path, "checkout", branch)
        else:
            self._ensure_branch(branch)
            self._git(
                self.project_root,
                "worktree",
                "add",
                str(project_path),
                branch,
            )

        provision_worktree_env(
            project_path,
            self.project_root,
            self.config.runtime.workdirs.provision_paths,
            bootstrap_uv_dev=True,
            copy_paths=getattr(self.config.runtime.workdirs, "copy_paths", []),
            copy_max_bytes=getattr(self.config.runtime.workdirs, "copy_max_bytes", 512 * 1024 * 1024),
            python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
            state_dir=self.state_dir,
            workspace_kind="writer",
            target_ref=branch,
        )
        self._run_declared_setup(role, project_path, workspace_kind="writer", target_ref=branch)
        self._write_metadata(role, plan, git_worktree_created=True)

    def _prepare_reader_worktree(self, role: RoleConfig, plan: WorkdirPlan) -> None:
        self._require_git_repo()
        workdir = Path(plan.workdir)
        project_path = Path(plan.project_path)
        if workdir.exists():
            assert_owned_workdir(workdir, state_dir=self.state_dir)
        else:
            write_workdir_owner_marker(
                workdir,
                project_name=self.config.project.name,
                instance_id=role.instance_id,
                project_root=self.project_root,
                created_by="zf-workdir-manager",
            )
        if project_path.exists() and not (project_path / ".git").exists():
            heal_empty_worktree_shell(
                project_path,
                extra_known_caches=self.config.runtime.workdirs.provision_paths,
            )
        if not project_path.exists():
            self._git(
                self.project_root,
                "worktree",
                "add",
                "--detach",
                str(project_path),
                "HEAD",
            )
        provision_worktree_env(
            project_path,
            self.project_root,
            self.config.runtime.workdirs.provision_paths,
            bootstrap_uv_dev=True,
            copy_paths=getattr(self.config.runtime.workdirs, "copy_paths", []),
            copy_max_bytes=getattr(self.config.runtime.workdirs, "copy_max_bytes", 512 * 1024 * 1024),
            python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
            state_dir=self.state_dir,
            workspace_kind="reader",
            target_ref="HEAD",
        )
        self._run_declared_setup(role, project_path, workspace_kind="reader", target_ref="HEAD")
        self._write_metadata(role, plan, git_worktree_created=True)

    def checkout_reader_task_ref(self, role: RoleConfig, task_id: str) -> str | None:
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader":
            return None
        target_ref = f"{self.config.runtime.git.task_ref_prefix}/{task_id}"
        source_commit = self.task_ref_metadata(task_id).get("source_commit", "")
        return self.checkout_reader_ref(role, target_ref, source_commit=source_commit, task_id=task_id)

    def checkout_reader_ref(
        self,
        role: RoleConfig,
        target_ref: str,
        *,
        source_commit: str = "",
        operation_id: str = "",
        run_id: str = "",
        fanout_id: str = "",
        task_id: str = "",
    ) -> str | None:
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader":
            return None
        if getattr(self.config.runtime.workdirs, "reader_strategy", "role") == "commit_snapshot":
            lease = self.pin_reader_snapshot(
                role,
                target_ref,
                operation_id=operation_id,
                run_id=run_id,
                fanout_id=fanout_id,
            )
            return lease.commit
        existing_wt = Path(plan.project_path)
        if (
            not self._uses_zero_checkout(role, plan.role_kind)
            and (existing_wt / ".git").exists()
        ):
            self._git(existing_wt, "reset", "--hard", "HEAD")
            self._clean_managed_worktree(existing_wt)
        checkout_ref = self._resolve_reader_checkout_ref(target_ref)
        resolved_commit = self._git(
            self.project_root, "rev-parse", f"{checkout_ref}^{{commit}}",
        ).strip()
        if self._uses_zero_checkout(role, plan.role_kind):
            from zf.runtime.frozen_prd_bundle import role_is_pure_report_judge

            head_commit = ""
            if not role_is_pure_report_judge(role):
                try:
                    head_commit = self._git(self.project_root, "rev-parse", "HEAD^{commit}").strip()
                except RuntimeError:
                    head_commit = ""
            if role_is_pure_report_judge(role) or (head_commit and resolved_commit == head_commit):
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=source_commit or resolved_commit,
                    git_worktree_created=False,
                    reused_workspace_path=str(self.project_root),
                    checkout_policy=plan.checkout_policy or "zero_checkout_reader",
                )
                return target_ref
        mode = self._reader_checkout_mode()
        if mode in {"auto", "reuse_if_idle"}:
            reused_cand = self._find_reusable_candidate_worktree(target_ref, resolved_commit)
            if reused_cand is not None:
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=source_commit or resolved_commit,
                    git_worktree_created=False,
                    reused_workspace_path=str(reused_cand),
                    checkout_policy="reuse_candidate_worktree",
                )
                return target_ref
        if mode == "reuse_if_idle":
            reused_writer = self._find_reusable_idle_writer_worktree(
                task_id=task_id, pinned_commit=resolved_commit,
            )
            if reused_writer is not None:
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=source_commit or resolved_commit,
                    git_worktree_created=False,
                    reused_workspace_path=str(reused_writer),
                    checkout_policy="reuse_idle_writer_worktree",
                )
                return target_ref
        self.prepare(role, require_checkout=True)
        project_path = Path(plan.project_path)
        self._git(project_path, "reset", "--hard", "HEAD")
        self._clean_managed_worktree(project_path)
        self._git(project_path, "checkout", "--detach", checkout_ref)
        provision_worktree_env(
            project_path,
            self.project_root,
            self.config.runtime.workdirs.provision_paths,
            bootstrap_uv_dev=True,
        )
        self._run_declared_setup(role, project_path)
        self._write_task_metadata(
            role,
            plan,
            target_ref=target_ref,
            source_commit=source_commit or resolved_commit,
        )
        return target_ref

    def pin_reader_snapshot(
        self,
        role: RoleConfig,
        target_ref: str,
        *,
        operation_id: str = "",
        run_id: str = "",
        fanout_id: str = "",
        requested_tier: str = "",
        requires_runnable: bool = False,
        untrusted_source: bool = False,
        cancel_event=None,
        on_progress=None,
    ):
        """Acquire a commit-keyed shared/exclusive reader snapshot lease (ZF-SPEC-005)."""
        from zf.runtime.reader_snapshots import ReaderSnapshotPool

        pool = ReaderSnapshotPool(
            state_dir=self.state_dir,
            project_root=self.project_root,
            config=self.config,
        )
        return pool.acquire(
            role,
            target_ref,
            requested_tier=requested_tier,
            requires_runnable=requires_runnable,
            operation_id=operation_id,
            run_id=run_id,
            fanout_id=fanout_id,
            untrusted_source=untrusted_source,
            cancel_event=cancel_event,
            on_progress=on_progress,
        )

    def pin_reader_target(
        self,
        role: RoleConfig,
        target_ref: str,
        *,
        operation_id: str = "",
        untrusted_source: bool = False,
    ) -> str:
        """FIX-9/15①(bizsim r4 F9):按 commit 锁定 reader 审计对象。

        返回锁定的 commit sha;非 worktree reader 返回 ""(无 workdir 可审计,
        由调用方决定是否放行)。解析/checkout/HEAD 校验任一步失败抛
        RuntimeError——fail-closed 由派发方兑现,禁止静默降级到旧 HEAD。
        """
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader":
            return ""
        if getattr(self.config.runtime.workdirs, "reader_strategy", "role") == "commit_snapshot":
            lease = self.pin_reader_snapshot(
                role,
                target_ref,
                operation_id=operation_id,
                untrusted_source=untrusted_source,
            )
            return lease.commit
        checkout_ref = self._resolve_reader_checkout_ref(target_ref)
        pinned = self._git(
            self.project_root, "rev-parse", f"{checkout_ref}^{{commit}}",
        ).strip()
        if self._uses_zero_checkout(role, plan.role_kind):
            from zf.runtime.frozen_prd_bundle import role_is_pure_report_judge

            head_commit = ""
            if not role_is_pure_report_judge(role):
                try:
                    head_commit = self._git(self.project_root, "rev-parse", "HEAD^{commit}").strip()
                except RuntimeError:
                    head_commit = ""
            if role_is_pure_report_judge(role) or (head_commit and pinned == head_commit):
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=pinned,
                    git_worktree_created=False,
                    reused_workspace_path=str(self.project_root),
                    checkout_policy=plan.checkout_policy or "zero_checkout_judge",
                )
                return pinned
        mode = self._reader_checkout_mode()
        if mode in {"auto", "reuse_if_idle"}:
            reused_cand = self._find_reusable_candidate_worktree(target_ref, pinned)
            if reused_cand is not None:
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=pinned,
                    git_worktree_created=False,
                    reused_workspace_path=str(reused_cand),
                    checkout_policy="reuse_candidate_worktree",
                )
                return pinned
        if mode == "reuse_if_idle":
            reused_writer = self._find_reusable_idle_writer_worktree(
                task_id="", pinned_commit=pinned,
            )
            if reused_writer is not None:
                self._write_task_metadata(
                    role,
                    plan,
                    target_ref=target_ref,
                    source_commit=pinned,
                    git_worktree_created=False,
                    reused_workspace_path=str(reused_writer),
                    checkout_policy="reuse_idle_writer_worktree",
                )
                return pinned
        from zf.runtime.environment_usage import assert_workspace_idle
        if Path(plan.project_path).exists():
            assert_workspace_idle(Path(plan.project_path))
        self.prepare(role, require_checkout=True)
        project_path = Path(plan.project_path)
        self._git(project_path, "reset", "--hard", "HEAD")
        self._clean_managed_worktree(project_path)
        self._git(project_path, "checkout", "--detach", pinned)
        head = self._git(project_path, "rev-parse", "HEAD").strip()
        if head != pinned:
            raise RuntimeError(
                f"reader workdir HEAD {head[:12]} != pinned target {pinned[:12]}",
            )
        provision_worktree_env(
            project_path,
            self.project_root,
            self.config.runtime.workdirs.provision_paths,
            bootstrap_uv_dev=True,
            copy_paths=getattr(self.config.runtime.workdirs, "copy_paths", []),
            copy_max_bytes=getattr(self.config.runtime.workdirs, "copy_max_bytes", 512 * 1024 * 1024),
            python_extras=getattr(self.config.project, "python_setup_extras", ["dev"]),
            state_dir=self.state_dir,
            workspace_kind="reader",
            target_ref=pinned,
        )
        self._run_declared_setup(
            role,
            project_path,
            workspace_kind="reader",
            target_ref=pinned,
            untrusted_source=untrusted_source,
        )
        self._write_task_metadata(
            role,
            plan,
            target_ref=target_ref,
            source_commit=pinned,
        )
        return pinned

    def _resolve_reader_checkout_ref(self, target_ref: str) -> str:
        ref = str(target_ref or "HEAD").strip() or "HEAD"
        candidates: list[str]
        if ref == "HEAD" or ref.startswith("refs/"):
            candidates = [ref]
        else:
            candidates = [f"refs/heads/{ref}", ref]
        last_error = ""
        attempted: list[str] = []
        for candidate in candidates:
            attempted.append(candidate)
            try:
                self._git(self.project_root, "rev-parse", "--verify", candidate)
                return candidate
            except RuntimeError as exc:
                last_error = str(exc)
        tried = ", ".join(attempted)
        detail = f"; last error: {last_error}" if last_error else ""
        raise RuntimeError(f"git ref not found: {ref}; tried: {tried}{detail}")

    def task_ref_metadata(self, task_id: str) -> dict[str, str]:
        index_path = self.state_dir / "refs" / "task-index.json"
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        entry = data.get(task_id)
        if not isinstance(entry, dict):
            return {}
        return {
            str(key): str(value)
            for key, value in entry.items()
            if value is not None
        }

    def current_writer_head(self, role: RoleConfig) -> str:
        """Return the current commit for a managed writer worktree."""

        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "writer":
            return ""
        project_path = Path(plan.project_path)
        if not (project_path / ".git").exists():
            return ""
        return self._git(project_path, "rev-parse", "HEAD").strip()

    def reset_reader_if_dirty(
        self,
        role: RoleConfig,
        *,
        workdir_override: Path | None = None,
        actor: str = "",
        operation_id: str = "",
        trigger_event: str = "",
    ) -> str:
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "reader":
            return ""
        if workdir_override is not None or getattr(self.config.runtime.workdirs, "reader_strategy", "role") == "commit_snapshot":
            from zf.runtime.reader_snapshots import ReaderSnapshotPool

            pool = ReaderSnapshotPool(
                state_dir=self.state_dir,
                project_root=self.project_root,
                config=self.config,
            )
            target_path = workdir_override
            if target_path is None:
                active = pool.active_lease_for_role(role.instance_id)
                target_path = Path(active.project_path) if active is not None else None
            if target_path is not None and pool.find_snapshot_dir(target_path) is not None:
                res = pool.check_and_quarantine_if_dirty(
                    target_path,
                    actor=actor or role.instance_id,
                    operation_id=operation_id,
                    trigger_event=trigger_event,
                )
                return str(res.get("status") or "")
        if self._uses_zero_checkout(role, plan.role_kind):
            return ""
        meta_path = Path(plan.workdir) / "meta.json"
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if meta.get("git_worktree_created") is False or meta.get("reused_workspace_path"):
                    return ""
            except (OSError, json.JSONDecodeError):
                pass
        project_path = Path(plan.project_path)
        if project_path.resolve(strict=False) == Path(self.project_root).resolve(strict=False):
            return ""
        if not (project_path / ".git").exists():
            return ""
        status = self._git(project_path, "status", "--porcelain")
        status = self._reader_reportable_status(project_path, status)
        if status.strip():
            self._git(project_path, "reset", "--hard", "HEAD")
            self._clean_managed_worktree(project_path)
        return status

    def _reader_reportable_status(self, project_path: Path, status: str) -> str:
        """Filter runtime-only files from reader dirty checks.

        Codex may write ``.codex/hooks.json`` into a reader worktree while
        approving hooks. That file is runtime projection, not product output,
        so it must not trigger reader reset/clean or dirty diagnostics.
        """
        lines = [
            line
            for line in status.splitlines()
            if not self._is_runtime_codex_hook_status(project_path, line)
            and not self._is_compiled_python_artifact(line)
            and not self._is_runtime_tooling_artifact(line)
        ]
        if not lines:
            return ""
        suffix = "\n" if status.endswith("\n") else ""
        return "\n".join(lines) + suffix

    def _is_runtime_codex_hook_status(self, project_path: Path, line: str) -> bool:
        if len(line) < 4:
            return False
        path = line[3:].strip()
        if not path:
            return False
        if path == ".codex/hooks.json":
            return True
        if " -> " in path:
            parts = [part.strip() for part in path.split(" -> ")]
            return bool(parts) and all(part == ".codex/hooks.json" for part in parts)
        if path != ".codex/":
            return False
        codex_dir = project_path / ".codex"
        if not codex_dir.exists():
            return False
        files = {
            candidate.relative_to(codex_dir).as_posix()
            for candidate in codex_dir.rglob("*")
            if candidate.is_file()
        }
        return bool(files) and files <= {"hooks.json"}

    def _is_compiled_python_artifact(self, line: str) -> bool:
        """Filter compiled-python build artifacts from reader dirty checks.

        Verification gates such as ``python3 -m py_compile`` / ``-m unittest``
        write ``__pycache__/`` + ``*.pyc`` into a reader worktree. Those are
        build artifacts, not product output, so they must not trigger a
        ``reader.write_violation`` / reset (the calc-fullflow read-only-gate
        false positive).
        """
        if len(line) < 4:
            return False
        path = line[3:].strip()
        if not path:
            return False
        parts = (
            [p.strip() for p in path.split(" -> ")] if " -> " in path else [path]
        )

        def _is_pyc(p: str) -> bool:
            return (
                p.endswith((".pyc", ".pyo"))
                or p == "__pycache__/"
                or p.endswith("/__pycache__")
                or p.endswith("/__pycache__/")
                or "__pycache__/" in p
            )

        return bool(parts) and all(_is_pyc(p) for p in parts)

    def _is_runtime_tooling_artifact(self, line: str) -> bool:
        """Filter local tooling artifacts from read-only gate dirty checks."""
        if len(line) < 4:
            return False
        path = line[3:].strip()
        if not path:
            return False
        parts = (
            [p.strip() for p in path.split(" -> ")] if " -> " in path else [path]
        )

        def _is_tooling_path(p: str) -> bool:
            normalized = p.strip().strip("/")
            return (
                normalized == ".venv"
                or normalized.startswith(".venv/")
                or normalized == ".pytest_cache"
                or normalized.startswith(".pytest_cache/")
                or normalized == ".coverage"
                or normalized.startswith(".coverage.")
            )

        return bool(parts) and all(_is_tooling_path(p) for p in parts)

    @staticmethod
    def classify_reader_status(status: str) -> dict[str, object]:
        """Classify a filtered reader dirty status for diagnostics."""
        lines = [line for line in status.splitlines() if line.strip()]
        has_untracked = any(line.startswith("??") for line in lines)
        has_tracked = any(not line.startswith("??") for line in lines)
        if has_tracked and has_untracked:
            classification = "mixed_source_mutation"
        elif has_tracked:
            classification = "tracked_source_mutation"
        elif has_untracked:
            classification = "untracked_source_mutation"
        else:
            classification = "clean"
        return {
            "classification": classification,
            "line_count": len(lines),
            "has_tracked": has_tracked,
            "has_untracked": has_untracked,
        }

    def sync_writer_to_source_ref(
        self,
        role: RoleConfig,
        *,
        source_ref_override: str = "",
    ) -> dict[str, str]:
        """Reset an idle, clean writer worktree to the current project HEAD.

        Writer worktrees use stable branches such as ``worker/dev-1``. After a
        task is accepted and projected into ``main``, the stable worker branch
        may still point at the old task commit. A new dispatch must start from
        the current source ref, not from a stale stacked branch.
        """
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "writer":
            return {}
        self.prepare(role)
        source_ref = source_ref_override or plan.source_ref
        if not source_ref:
            return {}
        project_path = Path(plan.project_path)
        if not (project_path / ".git").exists():
            return {}
        before = self._git(project_path, "rev-parse", "HEAD").strip()
        branch = self._git(project_path, "rev-parse", "--abbrev-ref", "HEAD").strip()
        status = self._git(project_path, "status", "--porcelain").strip()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        # If the worker pane was killed mid-task (orphan timeout, crash,
        # operator kill), uncommitted product still sits in the worktree.
        # Don't lose it — stash to a backup ref so operators can recover.
        # Original behavior raised here, causing dispatch retry death loop.
        stashed_ref = ""
        if status:
            stashed_ref = (
                f"refs/zf/workdir-stash/{role.instance_id}/{stamp}"
            )
            # Make a one-shot commit on a detached temp branch that captures
            # both staged and untracked files, then point a permanent ref at
            # it and reset HEAD back so the regular sync logic below can
            # proceed cleanly.
            try:
                self._git(project_path, "add", "-A")
                # author/committer may not be configured per-worktree;
                # rely on git env fallbacks. --allow-empty avoids failing
                # when add -A produced nothing (race against status read).
                self._git(
                    project_path,
                    "-c", "user.email=zf-orphan-stash@zaofu.local",
                    "-c", "user.name=zf-orphan-stash",
                    "commit", "-m",
                    f"zf-orphan-stash: {role.instance_id} {stamp}",
                    "--allow-empty",
                )
                stash_commit = self._git(
                    project_path, "rev-parse", "HEAD",
                ).strip()
                self._git(project_path, "update-ref", stashed_ref, stash_commit)
                # Undo the stash commit but keep the ref pointing at it.
                self._git(project_path, "reset", "--hard", before)
            except RuntimeError:
                # Best-effort: if commit/ref creation failed we still
                # need to clear the dirty state. Reset hard discards
                # the uncommitted changes (last resort).
                self._git(project_path, "reset", "--hard", before)
                self._clean_managed_worktree(project_path)
                stashed_ref = ""
        if before == source_ref and not stashed_ref:
            self._attach_frozen_input_dirs(project_path)
            self._clear_dependency_metadata(role, plan)
            return {
                "project_path": str(project_path),
                "branch": branch,
                "before": before,
                "after": before,
                "source_ref": source_ref,
                "synced": "false",
                "backup_ref": "",
                "stashed_ref": "",
            }
        backup_ref = f"refs/zf/workdir-backups/{role.instance_id}/{stamp}"
        self._git(project_path, "update-ref", backup_ref, before)
        self._git(project_path, "reset", "--hard", source_ref)
        self._clean_managed_worktree(project_path)
        self._attach_frozen_input_dirs(project_path)
        after = self._git(project_path, "rev-parse", "HEAD").strip()
        self._clear_dependency_metadata(role, plan)
        return {
            "project_path": str(project_path),
            "branch": branch,
            "before": before,
            "after": after,
            "source_ref": source_ref,
            "synced": "true",
            "backup_ref": backup_ref,
            "stashed_ref": stashed_ref,
        }

    def _stash_dirty_worktree(
        self,
        project_path: Path,
        instance_id: str,
        *,
        reason: str,
    ) -> str:
        """Snapshot uncommitted writer changes to a permanent ref, then clean.

        Startup/restart recovery must not let a stale dirty worktree crash the
        whole harness. The content is preserved under refs/zf/workdir-stash so
        operators can inspect or restore it, then the managed worktree becomes
        safe to checkout/reset for the current run.
        """
        status = self._git(project_path, "status", "--porcelain").strip()
        if not status:
            return ""
        before = self._git(project_path, "rev-parse", "HEAD").strip()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
        stashed_ref = f"refs/zf/workdir-stash/{instance_id}/{stamp}"
        try:
            self._git(project_path, "add", "-A")
            self._git(
                project_path,
                "-c", "user.email=zf-orphan-stash@zaofu.local",
                "-c", "user.name=zf-orphan-stash",
                "commit", "-m",
                f"zf-orphan-stash: {instance_id} {reason} {stamp}",
                "--allow-empty",
            )
            stash_commit = self._git(project_path, "rev-parse", "HEAD").strip()
            self._git(project_path, "update-ref", stashed_ref, stash_commit)
            self._git(project_path, "reset", "--hard", before)
            self._clean_managed_worktree(project_path)
            return stashed_ref
        except RuntimeError:
            self._git(project_path, "reset", "--hard", before)
            self._clean_managed_worktree(project_path)
            return ""

    def _clean_managed_worktree(self, project_path: Path) -> None:
        """Clean a managed worktree, repairing same-owner directory modes once."""

        # Reader targets may be pinned after provider activation. Removing its
        # runtime hook file here races Codex discovery and loses tool receipts.
        # Preserve this exact projection and any configured frozen input mounts.
        clean_args_list = ["clean", "-fd", "-e", "/.codex/hooks.json"]
        for rel_dir in self._frozen_input_rel_dirs():
            clean_args_list.extend(["-e", f"/{rel_dir}"])
        clean_args = tuple(clean_args_list)
        try:
            self._git(project_path, *clean_args)
            return
        except RuntimeError as first_error:
            changed = self._restore_managed_directory_write_bits(project_path)
            if not changed:
                raise
            try:
                self._git(project_path, *clean_args)
                return
            except RuntimeError as retry_error:
                raise RuntimeError(
                    f"{retry_error}; initial clean failure: {first_error}"
                ) from retry_error

    def _restore_managed_directory_write_bits(self, project_path: Path) -> bool:
        resolved = PathGuard.assert_under(project_path, self.root)
        assert_owned_workdir(resolved.parent, state_dir=self.state_dir)
        if not (resolved / ".git").exists():
            raise RuntimeError(f"managed project is not a git worktree: {resolved}")

        changed = False

        def make_owner_writable(path: Path) -> bool:
            nonlocal changed
            PathGuard.assert_under(path, resolved)
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                return False
            if info.st_uid != os.geteuid():
                return False
            mode = stat.S_IMODE(info.st_mode)
            wanted = mode | stat.S_IWUSR | stat.S_IXUSR
            if wanted != mode:
                os.chmod(path, wanted, follow_symlinks=False)
                changed = True
            return True

        make_owner_writable(resolved)
        for current_root, dir_names, _file_names in os.walk(
            resolved,
            topdown=True,
            followlinks=False,
        ):
            current = Path(current_root)
            safe_names: list[str] = []
            for name in dir_names:
                candidate = current / name
                if candidate.is_symlink():
                    continue
                if make_owner_writable(candidate):
                    safe_names.append(name)
            dir_names[:] = safe_names
        return changed

    def apply_dependency_task_refs(
        self,
        role: RoleConfig,
        dependency_task_ids: list[str],
    ) -> dict[str, object]:
        """Apply completed dependency task refs to a writer worktree.

        ``blocked_by`` is a scheduling dependency, but writer worktrees also
        need the completed upstream code before the downstream worker starts.
        This method is called by the deterministic dispatcher after the writer
        branch is reset to its dispatch base and before the briefing is sent.
        """
        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or plan.role_kind != "writer":
            return {}
        deps = _dedupe_strings(dependency_task_ids)
        if not deps:
            return {}
        self.prepare(role)
        project_path = Path(plan.project_path)
        if not (project_path / ".git").exists():
            return {}
        before = self._git(project_path, "rev-parse", "HEAD").strip()
        branch = self._git(project_path, "rev-parse", "--abbrev-ref", "HEAD").strip()
        status = self._git(project_path, "status", "--porcelain").strip()
        if status:
            raise RuntimeError(
                f"workdir {project_path} is dirty before dependency apply"
            )

        applied: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        for task_id in deps:
            entry = self.task_ref_metadata(task_id)
            target_ref = str(entry.get("task_ref") or "").strip()
            if not target_ref:
                target_ref = f"{self.config.runtime.git.task_ref_prefix}/{task_id}"
            full_ref = f"refs/heads/{target_ref}"
            source_commit = str(entry.get("source_commit") or "").strip()
            try:
                commit = self._git(
                    self.project_root,
                    "rev-parse",
                    "--verify",
                    f"{source_commit or full_ref}^{{commit}}",
                ).strip()
            except RuntimeError as exc:
                raise RuntimeError(
                    f"{task_id}: missing dependency task ref {target_ref}"
                ) from exc
            if self._is_ancestor(project_path, commit, "HEAD"):
                skipped.append({
                    "task_id": task_id,
                    "task_ref": target_ref,
                    "source_commit": commit,
                    "reason": "already_ancestor",
                })
                continue
            try:
                self._git(project_path, "merge", "--no-edit", "--no-ff", commit)
            except RuntimeError as exc:
                self._abort_merge(project_path)
                raise RuntimeError(
                    f"{task_id}: dependency task ref {target_ref} could not be merged: {exc}"
                ) from exc
            applied.append({
                "task_id": task_id,
                "task_ref": target_ref,
                "source_commit": commit,
            })

        after = self._git(project_path, "rev-parse", "HEAD").strip()
        if applied:
            provision_worktree_env(
                project_path,
                self.project_root,
                self.config.runtime.workdirs.provision_paths,
                bootstrap_uv_dev=True,
            )
            self._run_declared_setup(role, project_path)
        self._record_dependency_metadata(
            role,
            plan,
            before=before,
            after=after,
            applied=applied,
            skipped=skipped,
        )
        return {
            "project_path": str(project_path),
            "branch": branch,
            "before": before,
            "after": after,
            "applied_dependency_refs": applied,
            "skipped_dependency_refs": skipped,
        }

    def _is_ancestor(self, cwd: Path, ancestor: str, descendant: str) -> bool:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode == 0

    @staticmethod
    def _cherry_pick_empty(detail: str) -> bool:
        text = detail.lower()
        return (
            "previous cherry-pick is now empty" in text
            or "nothing to commit" in text
            or "the previous cherry-pick is empty" in text
        )

    def _abort_cherry_pick(self, cwd: Path) -> None:
        try:
            self._git(cwd, "cherry-pick", "--abort")
        except RuntimeError:
            pass

    def _abort_merge(self, cwd: Path) -> None:
        try:
            self._git(cwd, "merge", "--abort")
        except RuntimeError:
            pass

    def _record_dependency_metadata(
        self,
        role: RoleConfig,
        plan: WorkdirPlan,
        *,
        before: str,
        after: str,
        applied: list[dict[str, str]],
        skipped: list[dict[str, str]],
    ) -> None:
        workdir = Path(plan.workdir)
        meta_path = workdir / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                meta = {}
        except (FileNotFoundError, json.JSONDecodeError):
            meta = {**asdict(plan)}
        meta.update({
            "dependency_base_before": before,
            "dependency_after": after,
            "dependency_refs": applied,
            "dependency_refs_skipped": skipped,
            "dependency_refs_updated_at": datetime.now(timezone.utc).isoformat(),
            "instance_id": role.instance_id,
        })
        atomic_write_text(
            meta_path,
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        )

    def _write_task_metadata(
        self,
        role: RoleConfig,
        plan: WorkdirPlan,
        *,
        target_ref: str,
        source_commit: str = "",
        git_worktree_created: bool = True,
        reused_workspace_path: str = "",
        checkout_policy: str = "",
    ) -> None:
        workdir = Path(plan.workdir)
        meta = {
            **asdict(plan),
            "branch_or_ref": target_ref,
            "target_ref": target_ref,
            "source_commit": source_commit,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "git_worktree_created": git_worktree_created,
        }
        if reused_workspace_path:
            meta["reused_workspace_path"] = reused_workspace_path
            meta["project_path"] = reused_workspace_path
        if checkout_policy:
            meta["checkout_policy"] = checkout_policy
        write_workdir_owner_marker(
            workdir,
            project_name=self.config.project.name,
            instance_id=role.instance_id,
            project_root=self.project_root,
            created_by="zf-workdir-manager",
        )
        atomic_write_text(
            workdir / "meta.json",
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        )

    def _require_git_repo(self) -> None:
        try:
            self._git(self.project_root, "rev-parse", "--show-toplevel")
            self._git(self.project_root, "rev-parse", "--verify", "HEAD")
        except RuntimeError as exc:
            raise RuntimeError(
                f"worktree mode requires {self.project_root} to be a git repo with HEAD"
            ) from exc

    def _ensure_branch(self, branch: str) -> None:
        try:
            self._git(self.project_root, "rev-parse", "--verify", f"refs/heads/{branch}")
        except RuntimeError:
            self._git(self.project_root, "branch", branch, "HEAD")

    def _source_ref(self) -> str:
        try:
            return self._git(self.project_root, "rev-parse", "HEAD").strip()
        except RuntimeError:
            return ""

    @staticmethod
    def _git(cwd: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=non_interactive_git_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {detail}")
        return result.stdout

    def doctor(self) -> list[str]:
        issues: list[str] = []
        if not self.root.exists():
            if self.config.runtime.workdirs.enabled:
                for role in self.config.roles:
                    issues.append(f"{role.instance_id}: missing workdir")
            return issues
        for role in self.config.roles:
            plan = self.plan(role)
            workdir = self.root / role.instance_id
            if not workdir.exists():
                if self.config.runtime.workdirs.enabled:
                    issues.append(f"{role.instance_id}: missing workdir")
                continue
            try:
                assert_owned_workdir(workdir, state_dir=self.state_dir)
            except PathGuardError as exc:
                issues.append(f"{role.instance_id}: {exc}")
                continue
            meta_path = workdir / "meta.json"
            if not meta_path.is_file():
                issues.append(f"{role.instance_id}: missing meta.json")
            else:
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    issues.append(f"{role.instance_id}: invalid meta.json: {exc}")
                else:
                    if meta.get("instance_id") != role.instance_id:
                        issues.append(f"{role.instance_id}: meta instance_id mismatch")
                    if meta.get("branch_or_ref") and meta.get("branch_or_ref") != plan.branch_or_ref:
                        if plan.role_kind != "reader" or "<task_id>" not in plan.branch_or_ref:
                            issues.append(f"{role.instance_id}: meta branch_or_ref mismatch")
            project_path = Path(plan.project_path)
            if project_path.exists() and (project_path / ".git").exists():
                try:
                    branch = self._git(project_path, "rev-parse", "--abbrev-ref", "HEAD").strip()
                    status = self._git(project_path, "status", "--porcelain").strip()
                except RuntimeError as exc:
                    issues.append(f"{role.instance_id}: git status failed: {exc}")
                    continue
                if plan.role_kind == "writer" and branch != plan.branch_or_ref:
                    issues.append(
                        f"{role.instance_id}: branch {branch!r}, expected {plan.branch_or_ref!r}"
                    )
                if plan.role_kind == "reader" and branch != "HEAD":
                    issues.append(f"{role.instance_id}: reader is not detached")
                if plan.role_kind == "reader":
                    status = self._reader_reportable_status(project_path, status)
                if status:
                    issues.append(f"{role.instance_id}: dirty worktree")
        if (self.root / "snapshots").is_dir():
            from zf.runtime.reader_snapshots import ReaderSnapshotPool, open_mailbox_held_roles

            pool = ReaderSnapshotPool(
                state_dir=self.state_dir,
                project_root=self.project_root,
                config=self.config,
            )
            for row in pool.doctor(mailbox_held_roles=open_mailbox_held_roles(self.state_dir)):
                for issue in row["issues"]:
                    issues.append(f"snapshot:{row['snapshot_id']}: {issue}")
        return issues

    def repair(self, instance_id: str) -> list[str]:
        role = next(
            (candidate for candidate in self.config.roles if candidate.instance_id == instance_id),
            None,
        )
        if role is None:
            raise RuntimeError(f"unknown role instance: {instance_id}")
        workdir = self.root / role.instance_id
        if workdir.exists():
            assert_owned_workdir(workdir, state_dir=self.state_dir)
        before_meta = (workdir / "meta.json").exists()
        before_project = (workdir / "project").exists()
        plan = self.prepare(role)
        actions: list[str] = []
        if not before_meta and (workdir / "meta.json").exists():
            actions.append(f"restored meta.json for {role.instance_id}")
        if not before_project and Path(plan.project_path).exists():
            actions.append(f"restored project worktree for {role.instance_id}")
        if not actions:
            actions.append(f"{role.instance_id} already healthy")
        return actions

    def remove(self, role: RoleConfig) -> "WorkdirRemovalResult":
        """Remove a retired workspace, or return blocked while it is in use."""
        from zf.runtime.environment_usage import environment_mutation

        plan = self.plan(role)
        if not plan.enabled or plan.mode != "worktree" or not Path(plan.project_path).exists():
            return self._remove_unoccupied(role)
        try:
            with environment_mutation(Path(plan.project_path)):
                return self._remove_unoccupied(role)
        except (TimeoutError, OSError) as exc:
            return WorkdirRemovalResult(status="blocked", workdir=plan.workdir,
                project_path=plan.project_path, reason=f"environment in use or lock unavailable: {exc}")

    def _remove_unoccupied(self, role: RoleConfig) -> "WorkdirRemovalResult":
        """Tear down a previously prepared worktree for a retired worker.

        Returns a structured result describing what happened so callers can
        emit a ``workdir.retired`` event and surface failures without
        breaking the retire main path. ``status`` is one of:

        * ``"removed"``    — worktree existed and was removed cleanly
        * ``"skipped"``    — workdirs disabled, not a worktree, or path missing
        * ``"dirty"``      — refused to remove because the worktree had
                              uncommitted changes
        * ``"failed"``     — git/filesystem error during removal
        """
        plan = self.plan(role)
        workdir = Path(plan.workdir)
        project_path = Path(plan.project_path)
        if not plan.enabled or plan.mode != "worktree":
            return WorkdirRemovalResult(
                status="skipped",
                workdir=str(workdir),
                project_path=str(project_path),
                reason="workdir disabled or non-worktree mode",
            )
        if not project_path.exists():
            return WorkdirRemovalResult(
                status="skipped",
                workdir=str(workdir),
                project_path=str(project_path),
                reason="project path does not exist",
            )

        # Refuse to remove a worktree with uncommitted changes — caller
        # must ensure clean state before retire.
        try:
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=project_path,
                check=False,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            return WorkdirRemovalResult(
                status="failed",
                workdir=str(workdir),
                project_path=str(project_path),
                reason=f"git status failed: {exc}",
            )
        if status.returncode != 0:
            return WorkdirRemovalResult(
                status="failed",
                workdir=str(workdir),
                project_path=str(project_path),
                reason=(status.stderr or status.stdout or "git status nonzero").strip(),
            )
        if status.stdout.strip():
            return WorkdirRemovalResult(
                status="dirty",
                workdir=str(workdir),
                project_path=str(project_path),
                reason="workdir has uncommitted changes",
            )

        from zf.runtime.reader_snapshots import open_mailbox_held_roles
        from zf.runtime.workspace_retention import workspace_retention_reason

        held_roles = open_mailbox_held_roles(self.state_dir)
        if role.instance_id in held_roles or role.name in held_roles:
            return WorkdirRemovalResult(
                status="blocked",
                workdir=str(workdir),
                project_path=str(project_path),
                reason="held by open durable mailbox obligation",
            )
        retained = workspace_retention_reason(project_path,
            provision_paths=self.config.runtime.workdirs.provision_paths, bookkeeping_dir=workdir)
        if retained:
            return WorkdirRemovalResult(status="dirty", workdir=str(workdir),
                project_path=str(project_path), reason=retained)
        teardown_script = str(getattr(self.config.project, "teardown_script", "") or "").strip()
        if teardown_script:
            teardown_timeout = float(getattr(self.config.project, "teardown_timeout_seconds", 60) or 60)
            td = run_teardown_hook(
                project_path,
                teardown_script,
                project_root=self.project_root,
                state_dir=self.state_dir,
                workspace_kind=plan.role_kind,
                target_ref=plan.branch_or_ref,
                timeout_s=teardown_timeout,
            )
            if not td.ok:
                return WorkdirRemovalResult(
                    status="failed",
                    workdir=str(workdir),
                    project_path=str(project_path),
                    reason=f"teardown hook failed: {td.output}",
                )
        try:
            subprocess.run(
                ["git", "worktree", "remove", str(project_path)],
                cwd=self.project_root,
                check=True,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except subprocess.CalledProcessError as exc:
            return WorkdirRemovalResult(
                status="failed",
                workdir=str(workdir),
                project_path=str(project_path),
                reason=(exc.stderr or exc.stdout or str(exc)).strip(),
            )
        except OSError as exc:
            return WorkdirRemovalResult(
                status="failed",
                workdir=str(workdir),
                project_path=str(project_path),
                reason=str(exc),
            )

        # Drop the workdir bookkeeping directory if it still exists
        # (project/ has been removed by git worktree; meta.json may remain).
        if workdir.exists():
            try:
                import shutil as _shutil

                _shutil.rmtree(workdir, ignore_errors=True)
            except OSError:
                pass

        return WorkdirRemovalResult(
            status="removed",
            workdir=str(workdir),
            project_path=str(project_path),
            reason="",
        )

    def _branch_or_ref(self, role: RoleConfig, role_kind: str) -> str:
        git = self.config.runtime.git
        if role_kind == "writer":
            return f"{git.writer_branch_prefix}/{role.instance_id}"
        if role_kind == "reader":
            return f"{git.task_ref_prefix}/<task_id>"
        return "auto"


def _resolve_role_kind(role: RoleConfig) -> str:
    if role.role_kind != "auto":
        return role.role_kind
    if role.name in {"review", "test", "judge", "verify"}:
        return "reader"
    return "writer"


def _dedupe_strings(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out
