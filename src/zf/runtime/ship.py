"""Deterministic ship service for task and candidate refs."""

from __future__ import annotations

import fcntl
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType

from zf.core.config.schema import ZfConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.delivery_receipt import (
    load_delivery_receipt,
    validate_receipt_for_landing,
)
from zf.runtime.git_capture import git_env
from zf.runtime.ship_conflict_classifier import (
    classify_conflict,
    preflight_merge_tree_check,
)
from zf.runtime.ship_pr_adapter import merge_remote_pr, sync_remote_pr
from zf.runtime.ship_worktree import exact_delivery_current, ship_in_isolated_worktree
from zf.runtime.worktree_cleanup import (
    run_post_merge_security_check,
    safe_cleanup_worktree_and_branch,
    scan_unreviewed_work,
)


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TERMINAL_CANDIDATES = ("judge.passed", "verify.passed", "test.passed", "review.approved")


@dataclass(frozen=True)
class ShipResult:
    status: str
    ok: bool
    event_type: str
    payload: dict


class MainLockBusy(RuntimeError):
    pass


class MainLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh = None

    def __enter__(self) -> "MainLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a+")
        try:
            fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._fh.close()
            self._fh = None
            raise MainLockBusy("main lock is already held") from exc
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._fh is None:
            return
        try:
            fcntl.flock(self._fh, fcntl.LOCK_UN)
        finally:
            self._fh.close()
            self._fh = None


class ShipService:
    def __init__(
        self,
        *,
        state_dir: Path,
        project_root: Path,
        config: ZfConfig,
        event_log: EventLog,
    ) -> None:
        self.state_dir = state_dir
        self.project_root = project_root
        self.config = config
        self.event_log = event_log

    def ship(
        self,
        *,
        target_ref: str = "",
        expected_source_commit: str = "",
        require_exact_head: bool = False,
        pdd_id: str = "",
        task_id: str = "",
        event_writer: EventWriter | None = None,
        causation_id: str | None = None,
        correlation_id: str | None = None,
    ) -> ShipResult:
        target = self._resolve_target_ref(
            target_ref=target_ref,
            pdd_id=pdd_id,
            task_id=task_id,
        )
        payload_base = self._payload_base(target, pdd_id=pdd_id, task_id=task_id)
        lock_path = self.state_dir / "locks" / "main.lock"
        try:
            with MainLock(lock_path):
                from zf.runtime.delivery_phase import delivery_approval_error
                error = delivery_approval_error(self.state_dir, self.event_log, correlation_id or "",
                                                self.config.runtime.git.ship_target_branch, target, expected_source_commit)
                if error:
                    return self._blocked(payload_base, [error], event_writer=event_writer,
                                         causation_id=causation_id, correlation_id=correlation_id)
                if require_exact_head:
                    if not expected_source_commit or not target.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/"):
                        return self._blocked(payload_base, ["exact delivery requires a pinned candidate"],
                                             event_writer=event_writer, causation_id=causation_id, correlation_id=correlation_id)
                    payload_base["require_exact_head"] = True
                if expected_source_commit:
                    try:
                        current = self._git(self.project_root, "rev-parse", "--verify", target)
                    except RuntimeError:
                        current = ""
                    if current != expected_source_commit:
                        return self._blocked(
                            payload_base, ["candidate commit changed since approval"],
                            event_writer=event_writer, causation_id=causation_id,
                            correlation_id=correlation_id,
                        )
                    payload_base["expected_source_commit"] = expected_source_commit
                completed = self._completed_delivery(target, payload_base)
                if completed is not None:
                    if require_exact_head and not exact_delivery_current(self.project_root, completed, expected_source_commit,
                                                                         self.config.runtime.git.ship_target_branch):
                        return self._blocked(payload_base, ["previous delivery does not match the verified head"],
                                             event_writer=event_writer, causation_id=causation_id, correlation_id=correlation_id)
                    return ShipResult(
                        status="completed",
                        ok=True,
                        event_type="ship.completed",
                        payload={**completed, "idempotent": True},
                    )
                self._emit(
                    event_writer,
                    "ship.lock_acquired",
                    payload_base,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
                try:
                    return self._ship_locked(
                        target,
                        payload_base=payload_base,
                        event_writer=event_writer,
                        causation_id=causation_id,
                        correlation_id=correlation_id,
                    )
                finally:
                    self._emit(
                        event_writer,
                        "ship.lock_released",
                        payload_base,
                        causation_id=causation_id,
                        correlation_id=correlation_id,
                    )
        except MainLockBusy as exc:
            return self._blocked(
                payload_base,
                [str(exc)],
                event_writer=event_writer,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )

    def preflight_check_ref(
        self,
        *,
        target_branch: str,
        candidate_ref: str,
        task_id: str = "",
        workflow_run_id: str = "",
        event_writer: EventWriter | None = None,
    ) -> dict:
        """Run zero-token read-only ``git merge-tree --write-tree`` preflight check."""
        result = preflight_merge_tree_check(self.project_root, target_branch, candidate_ref)
        if result.has_conflict and event_writer is not None:
            self._emit(
                event_writer,
                "ship.preflight.conflict_detected",
                {
                    "workflow_run_id": workflow_run_id,
                    "task_id": task_id,
                    "target_branch": target_branch,
                    "candidate_ref": candidate_ref,
                    "behind_count": result.behind_count,
                    "conflict_files": result.conflict_files,
                },
                causation_id=None,
                correlation_id=workflow_run_id or None,
            )
        return {
            "ok": result.ok,
            "has_conflict": result.has_conflict,
            "behind_count": result.behind_count,
            "conflict_files": result.conflict_files,
            "tree_oid": result.tree_oid,
        }

    def sync_pr(
        self,
        *,
        operation_key: str,
        branch: str,
        head_commit: str,
        title: str,
        body: str = "",
        task_id: str = "",
        targets: list[dict] | None = None,
        transport=None,
        event_writer: EventWriter | None = None,
    ):
        """Idempotent remote PR/MR sync gated by BranchPatternPolicy (Design 219 Phase 4)."""
        return sync_remote_pr(
            self.state_dir,
            operation_key=operation_key,
            branch=branch,
            head_commit=head_commit,
            title=title,
            body=body,
            task_id=task_id,
            allowed_patterns=self.config.runtime.git.allowed_agent_branch_patterns,
            targets=targets,
            transport=transport,
            event_writer=event_writer,
        )

    def merge_pr(
        self,
        *,
        operation_key: str,
        expected_head_sha: str,
        live_head_sha: str,
        target_branch: str,
        task_id: str = "",
        merge_queue_required: bool = False,
        stacked_layers: list[dict] | None = None,
        human_takeover: bool = False,
        human_touchpoints: int = 0,
        revert_of: str = "",
        merge_transport=None,
        event_writer: EventWriter | None = None,
    ) -> dict:
        """Remote PR merge with --match-head-commit and Merge Queue adaptation."""
        return merge_remote_pr(
            self.state_dir,
            operation_key=operation_key,
            expected_head_sha=expected_head_sha,
            live_head_sha=live_head_sha,
            target_branch=target_branch,
            task_id=task_id,
            merge_queue_required=merge_queue_required and self.config.runtime.git.remote_pr_auto_detect_merge_queue,
            stacked_layers=stacked_layers,
            human_takeover=human_takeover,
            human_touchpoints=human_touchpoints,
            revert_of=revert_of,
            merge_transport=merge_transport,
            event_writer=event_writer,
        )

    def cleanup_after_ship(
        self,
        *,
        branch: str,
        target_branch: str,
        worktree_path: Path | None = None,
        active_occupants: list[str] | None = None,
        evidence_archived: bool = True,
    ):
        """4-condition safe worktree & branch cleanup with quarantine Squash/Rebase proof."""
        return safe_cleanup_worktree_and_branch(
            self.project_root,
            branch=branch,
            target_branch=target_branch,
            worktree_path=worktree_path,
            active_occupants=active_occupants,
            evidence_archived=evidence_archived,
            keep_when=self.config.runtime.git.cleanup_keep_when,
            prove_squash_rebase_equivalence=self.config.runtime.git.cleanup_prove_squash_rebase_equivalence,
        )

    def run_post_ship_guards(self, *, base_commit: str, final_commit: str) -> dict:
        """Run silent post-merge security check + unreviewed-work staleness scan."""
        sec = (
            run_post_merge_security_check(self.project_root, base_commit=base_commit, final_commit=final_commit)
            if self.config.runtime.git.post_ship_security_check_on_merge
            else {"alert": False, "silent": True, "findings": []}
        )
        unreviewed = scan_unreviewed_work(
            self.state_dir,
            reminder_hours=self.config.runtime.git.post_ship_unreviewed_reminder_hours,
        )
        return {"security": sec, "unreviewed_work": unreviewed}

    def _ship_locked(
        self,
        target_ref: str,
        *,
        payload_base: dict,
        event_writer: EventWriter | None,
        causation_id: str | None,
        correlation_id: str | None,
    ) -> ShipResult:
        try:
            blockers = self._blockers(target_ref, payload_base)
        except RuntimeError as exc:
            blockers = [str(exc)]
        if blockers:
            return self._blocked(
                payload_base,
                blockers,
                event_writer=event_writer,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )

        target_branch, target_resolved_from = self._resolve_ship_target_branch(
            target_ref,
            payload_base=payload_base,
            event_writer=event_writer,
            causation_id=causation_id,
            correlation_id=correlation_id,
        )
        payload_base = {**payload_base, "target_resolved_from": target_resolved_from}
        original_head = self._git(self.project_root, "rev-parse", target_branch)
        source_commit = payload_base.get("expected_source_commit") or self._git(self.project_root, "rev-parse", target_ref)
        exact = payload_base.get("require_exact_head") is True
        if exact and not self._is_ancestor(original_head, source_commit):
            return self._blocked(payload_base, ["target is not an ancestor of the verified candidate"],
                                 event_writer=event_writer, causation_id=causation_id, correlation_id=correlation_id)
        receipt_id = str(payload_base.get("task_id") or payload_base.get("pdd_id") or "").strip()
        if receipt_id:
            try:
                receipt = load_delivery_receipt(self.state_dir, receipt_id)
            except ValueError as exc:
                return self._blocked(
                    {**payload_base, "target_branch": target_branch}, [str(exc)],
                    event_writer=event_writer, causation_id=causation_id, correlation_id=correlation_id,
                )
            if receipt is not None:
                ok_rcpt, rcpt_reasons = validate_receipt_for_landing(
                    receipt,
                    current_head_sha=source_commit,
                    require_tested_sha_match=self.config.runtime.git.receipt_require_tested_sha_match,
                    require_five_dim_merge_risk=self.config.runtime.git.receipt_require_five_dim_merge_risk,
                    event_writer=event_writer,
                )
                if not ok_rcpt:
                    return self._blocked(
                        {**payload_base, "target_branch": target_branch},
                        rcpt_reasons,
                        event_writer=event_writer,
                        causation_id=causation_id,
                        correlation_id=correlation_id,
                    )

        self._emit(
            event_writer,
            "ship.started",
            {
                **payload_base,
                "target_branch": target_branch,
                "original_head": original_head,
                "final_command_required": bool(self.config.runtime.git.ship_final_command.strip()),
                "isolated_landing": self.config.runtime.git.landing_use_isolated_worktree,
                "source_commit": source_commit,
            },
            causation_id=causation_id,
            correlation_id=correlation_id,
        )

        if self.config.runtime.git.landing_use_isolated_worktree:
            strategy = (
                self.config.runtime.git.ship_candidate_strategy
                if target_ref.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/")
                else self.config.runtime.git.ship_task_strategy
            )
            final_tag = self._final_tag(target_ref, payload_base)
            outcome = ship_in_isolated_worktree(
                self.project_root,
                self.state_dir,
                target_branch=target_branch,
                target_ref=source_commit if payload_base.get("expected_source_commit") else target_ref,
                strategy="ff-only" if exact else strategy,
                final_command=self.config.runtime.git.ship_final_command,
                final_tag=final_tag,
                high_risk_globs=self.config.runtime.git.conflict_high_risk_path_globs,
            )
            if outcome.status == "conflict":
                cls = outcome.conflict_classification or classify_conflict([])
                self._emit(
                    event_writer,
                    "ship.conflict.classified",
                    {
                        **payload_base,
                        "target_ref": target_ref,
                        "target_branch": target_branch,
                        "risk_level": cls.risk_level,
                        "conflict_files": cls.conflict_files,
                        "high_risk_reasons": cls.high_risk_reasons,
                    },
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
                conflict_payload = {
                    **payload_base,
                    "target_branch": target_branch,
                    "risk_level": cls.risk_level,
                    "conflict_files": cls.conflict_files,
                    "reason": "; ".join(outcome.blockers),
                }
                self._emit(
                    event_writer,
                    "ship.conflict",
                    conflict_payload,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
                return ShipResult(
                    status="conflict",
                    ok=False,
                    event_type="ship.conflict",
                    payload=conflict_payload,
                )
            if not outcome.ok:
                return self._blocked(
                    {**payload_base, "target_branch": target_branch},
                    outcome.blockers,
                    event_writer=event_writer,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
            payload = {
                **payload_base,
                "target_branch": target_branch,
                "original_head": outcome.original_head,
                "source_commit": source_commit,
                "final_commit": outcome.final_commit,
                "final_tag": final_tag,
                "isolated_worktree": True,
                "completed_at": _now(),
            }
            self._emit(
                event_writer,
                "ship.completed",
                payload,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )
            return ShipResult(
                status="completed",
                ok=True,
                event_type="ship.completed",
                payload=payload,
            )

        from zf.runtime.ship_worktree import snapshot_untracked_paths
        pre_untracked = snapshot_untracked_paths(self.project_root)
        try:
            self._checkout_target_branch(target_branch)
            if target_ref.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/"):
                if exact:
                    self._git(self.project_root, "merge", "--ff-only", source_commit)
                else:
                    self._merge_candidate(source_commit)
            else:
                self._cherry_pick_task(source_commit)
            gate_result = self._run_final_gate()
            if gate_result:
                self._reset_main(target_branch, original_head, pre_untracked)
                return self._blocked(
                    {**payload_base, "target_branch": target_branch},
                    [gate_result],
                    event_writer=event_writer,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
            dirty = self._dirty_files()
            if dirty:
                self._reset_main(target_branch, original_head, pre_untracked)
                return self._blocked(
                    {**payload_base, "target_branch": target_branch},
                    ["final gate left dirty files: " + ", ".join(dirty)],
                    event_writer=event_writer,
                    causation_id=causation_id,
                    correlation_id=correlation_id,
                )
            final_commit = self._git(self.project_root, "rev-parse", "HEAD")
            if exact and final_commit != source_commit:
                raise RuntimeError("delivery head differs from the verified candidate")
            final_tag = self._final_tag(target_ref, payload_base)
            if final_tag:
                self._git(self.project_root, "tag", final_tag, final_commit)
            payload = {
                **payload_base,
                "target_branch": target_branch,
                "original_head": original_head,
                "source_commit": source_commit,
                "final_commit": final_commit,
                "final_tag": final_tag,
                "completed_at": _now(),
            }
            self._emit(
                event_writer,
                "ship.completed",
                payload,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )
            return ShipResult(
                status="completed",
                ok=True,
                event_type="ship.completed",
                payload=payload,
            )
        except RuntimeError as exc:
            conflict_files = self._conflict_files()
            self._abort_in_progress()
            self._reset_main(target_branch, original_head, pre_untracked)
            payload = {
                **payload_base,
                "target_branch": target_branch,
                "original_head": original_head,
                "conflict_files": conflict_files,
                "error": str(exc),
                "completed_at": _now(),
            }
            self._emit(
                event_writer,
                "ship.conflict",
                payload,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )
            return ShipResult(
                status="conflict",
                ok=False,
                event_type="ship.conflict",
                payload=payload,
            )

    def _completed_delivery(
        self,
        target_ref: str,
        payload_base: dict,
    ) -> dict | None:
        """Return an existing successful delivery for the same immutable source.

        ``judge.passed`` delivery can be replayed by independent watcher
        processes.  The candidate/task ref must still resolve to the exact
        revision recorded by the first ship; a changed source remains a new
        delivery attempt and is deliberately not hidden by this guard.
        """
        if not target_ref or not self._ref_exists(target_ref):
            return None
        try:
            current_source = self._git(self.project_root, "rev-parse", target_ref)
        except RuntimeError:
            return None
        expected_pdd = str(payload_base.get("pdd_id") or "")
        expected_task = str(payload_base.get("task_id") or "")
        for event in reversed(self.event_log.read_all()):
            if event.type != "ship.completed":
                continue
            payload = event.payload if isinstance(event.payload, dict) else {}
            if str(payload.get("target_ref") or "") != target_ref:
                continue
            if expected_pdd and str(payload.get("pdd_id") or "") != expected_pdd:
                continue
            if expected_task and str(payload.get("task_id") or "") != expected_task:
                continue
            source_commit = str(payload.get("source_commit") or "")
            if source_commit:
                if source_commit == current_source:
                    return dict(payload)
                continue
            # Compatibility with deliveries written before source_commit was
            # added.  Candidate branches are merged, so the old candidate tip
            # must still be reachable from the recorded target branch.
            target_branch = str(payload.get("target_branch") or "")
            if (
                target_ref.startswith(
                    f"{self.config.runtime.git.candidate_branch_prefix}/"
                )
                and target_branch
                and self._is_ancestor(current_source, target_branch)
            ):
                return dict(payload)
        return None

    def _is_ancestor(self, ancestor: str, descendant: str) -> bool:
        result = subprocess.run(
            ["git", "merge-base", "--is-ancestor", ancestor, descendant],
            cwd=self.project_root,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode == 0

    def _blockers(self, target_ref: str, payload_base: dict) -> list[str]:
        blockers: list[str] = []
        if not self.config.runtime.git.landing_use_isolated_worktree:
            dirty = self._dirty_files()
            if dirty:
                blockers.append("working tree is dirty: " + ", ".join(dirty))
        if not self._ref_exists(target_ref):
            blockers.append(f"target ref {target_ref!r} not found")
            return blockers
        if target_ref.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/"):
            if not self._candidate_ready(target_ref, str(payload_base.get("pdd_id") or "")):
                blockers.append("candidate is not ready")
        elif target_ref.startswith(f"{self.config.runtime.git.task_ref_prefix}/"):
            task_id = str(payload_base.get("task_id") or target_ref.split("/", 1)[1])
            if not self._task_terminal(task_id):
                blockers.append("task terminal gate not satisfied")
        else:
            blockers.append(f"unsupported ship target: {target_ref}")
        final_tag = self._final_tag(target_ref, payload_base)
        if final_tag and self._ref_exists(f"refs/tags/{final_tag}"):
            blockers.append(f"final tag already exists: {final_tag}")
        return blockers

    def _candidate_ready(self, target_ref: str, pdd_id: str) -> bool:
        # A newer failure supersedes both ready events and successful integrations.
        for event in reversed(self.event_log.read_all()):
            payload = event.payload if isinstance(event.payload, dict) else {}
            matches_target = (
                payload.get("branch") == target_ref
                or payload.get("candidate_ref") == target_ref
                or payload.get("pdd_id") == pdd_id
            )
            if not matches_target:
                continue
            if event.type in ("candidate.conflict", "candidate.quality.failed"):
                return False
            if event.type in (
                "candidate.ready",
                "candidate.integration.completed",
            ):
                return True
        manifest = self.state_dir / "candidates" / pdd_id / "manifest.json"
        try:
            import json

            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict):
            return False
        status = data.get("status")
        if status == "ready":
            return True
        if status == "updated" and data.get("quality_status") == "passed":
            return True
        return False

    def _task_terminal(self, task_id: str) -> bool:
        gate = self._terminal_gate()
        return any(
            event.type == gate and event.task_id == task_id
            for event in self.event_log.read_all()
        )

    def _terminal_gate(self) -> str:
        publishes = {
            event_type
            for role in self.config.roles
            for event_type in role.publishes
        }
        for candidate in _TERMINAL_CANDIDATES:
            if candidate in publishes:
                return candidate
        return "review.approved"

    def _resolve_target_ref(
        self,
        *,
        target_ref: str,
        pdd_id: str,
        task_id: str,
    ) -> str:
        target_ref = target_ref.strip()
        pdd_id = pdd_id.strip()
        task_id = task_id.strip()
        if target_ref:
            return self._short_local_target_ref(target_ref)
        if pdd_id:
            self._validate_id(pdd_id)
            return f"{self.config.runtime.git.candidate_branch_prefix}/{pdd_id}"
        if task_id:
            self._validate_id(task_id)
            return f"{self.config.runtime.git.task_ref_prefix}/{task_id}"
        return ""

    def _short_local_target_ref(self, target_ref: str) -> str:
        prefix = "refs/heads/"
        if not target_ref.startswith(prefix):
            return target_ref
        short_ref = target_ref[len(prefix):]
        allowed_prefixes = (
            self.config.runtime.git.candidate_branch_prefix,
            self.config.runtime.git.task_ref_prefix,
        )
        if any(short_ref.startswith(f"{item}/") for item in allowed_prefixes):
            return short_ref
        return target_ref

    def _payload_base(self, target_ref: str, *, pdd_id: str, task_id: str) -> dict:
        if not target_ref:
            return {"target_ref": "", "pdd_id": pdd_id, "task_id": task_id}
        if target_ref.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/"):
            pdd_id = pdd_id or target_ref.split("/", 1)[1]
            self._validate_id(pdd_id)
        if target_ref.startswith(f"{self.config.runtime.git.task_ref_prefix}/"):
            task_id = task_id or target_ref.split("/", 1)[1]
            self._validate_id(task_id)
        return {
            "target_ref": target_ref,
            "pdd_id": pdd_id,
            "task_id": task_id,
        }

    def _merge_candidate(self, target_ref: str) -> None:
        if self.config.runtime.git.ship_candidate_strategy != "merge":
            raise RuntimeError(
                "unsupported candidate ship strategy: "
                f"{self.config.runtime.git.ship_candidate_strategy}"
            )
        self._git(
            self.project_root,
            "merge",
            "--no-ff",
            "-m", "feat: deliver verified product candidate",
            target_ref,
        )

    def _cherry_pick_task(self, target_ref: str) -> None:
        if self.config.runtime.git.ship_task_strategy != "cherry-pick":
            raise RuntimeError(
                "unsupported task ship strategy: "
                f"{self.config.runtime.git.ship_task_strategy}"
            )
        self._git(self.project_root, "cherry-pick", target_ref)

    def _checkout_target_branch(self, target_branch: str) -> None:
        self._git(self.project_root, "checkout", target_branch)

    def _reset_main(self, target_branch: str, original_head: str, pre_untracked: set[str] | None = None) -> None:
        from zf.runtime.ship_worktree import cleanup_new_untracked_paths
        try:
            self._git(self.project_root, "checkout", target_branch)
            self._git(self.project_root, "reset", "--hard", original_head)
            cleanup_new_untracked_paths(self.project_root, self.state_dir, pre_untracked)
        except RuntimeError:
            pass

    def _run_final_gate(self) -> str:
        from zf.runtime.ship_worktree import SHIP_FINAL_GATE_TIMEOUT_S
        command = self.config.runtime.git.ship_final_command.strip()
        if not command:
            return ""
        try:
            result = subprocess.run(
                command, cwd=self.project_root, shell=True,
                capture_output=True, text=True, check=False, timeout=SHIP_FINAL_GATE_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return f"final gate timed out after {SHIP_FINAL_GATE_TIMEOUT_S}s"
        if result.returncode == 0:
            return ""
        output = (result.stderr.strip() or result.stdout.strip())[:2000]
        return f"final gate failed ({result.returncode}): {output}"

    def _final_tag(self, target_ref: str, payload_base: dict) -> str:
        if target_ref.startswith(f"{self.config.runtime.git.candidate_branch_prefix}/"):
            pdd_id = str(payload_base.get("pdd_id") or "")
            return f"pdd/{pdd_id}-final" if pdd_id else ""
        if target_ref.startswith(f"{self.config.runtime.git.task_ref_prefix}/"):
            task_id = str(payload_base.get("task_id") or "")
            return f"task/{task_id}-final" if task_id else ""
        return ""

    def _dirty_files(self) -> list[str]:
        out = self._git(self.project_root, "status", "--porcelain")
        dirty: list[str] = []
        for line in out.splitlines():
            # B-NEW-13 (2026-05-17): untracked files (porcelain status "??")
            # never affect what `git merge candidate/<id>` produces — they
            # were never committed by anyone. Treating them as "dirty" forced
            # operators to manually clean long-lived local files
            # (autoresearch-seed.txt, .env.local, IDE state) before every
            # ship. cangjie r-next-8 + r-next-9 both ship.blocked on the
            # same untracked autoresearch-seed.txt. Skip "??" lines so only
            # tracked modifications (M/A/D/R/C) gate ship.
            status_code = line[:2]
            if status_code == "??":
                continue
            # _git() strips the whole porcelain output, so a leading unstaged
            # line (" M path") loses its blank X column and lands as "M path";
            # slice from col 2 (not the raw col-3 path offset) so the path
            # parses whole in both cases (else the first file loses its first
            # char: "README.md" -> "EADME.md").
            path = line[2:].strip()
            if " -> " in path:
                parts = [part.strip() for part in path.split(" -> ")]
            else:
                parts = [path]
            if all(part == ".zf" or part.startswith(".zf/") for part in parts):
                continue
            dirty.append(path)
        return dirty

    def _conflict_files(self) -> list[str]:
        try:
            out = self._git(
                self.project_root,
                "diff",
                "--name-only",
                "--diff-filter=U",
            )
        except RuntimeError:
            return []
        return [line for line in out.splitlines() if line.strip()]

    def _abort_in_progress(self) -> None:
        for args in (("merge", "--abort"), ("cherry-pick", "--abort")):
            subprocess.run(
                ["git", *args],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                check=False,
            )

    def _resolve_ship_target_branch(
        self,
        target_ref: str,
        *,
        payload_base: dict,
        event_writer: EventWriter | None,
        causation_id: str | None,
        correlation_id: str | None,
    ) -> tuple[str, str]:
        """Resolve the ship target branch, creating it when absent.

        ZF-E2E-PRDCTL-P0-2 (2026-07-12): the hardcoded default `main` failed
        `git rev-parse` in master-based repos and auto-ship died after
        judge.passed. Order: explicit config (create if missing) > scan
        main/master > create main.
        """
        configured = str(self.config.runtime.git.ship_target_branch or "").strip()
        if configured:
            if self._ref_exists(configured):
                return configured, "config"
            self._create_ship_target_branch(
                configured,
                target_ref,
                payload_base=payload_base,
                event_writer=event_writer,
                causation_id=causation_id,
                correlation_id=correlation_id,
            )
            return configured, "created"
        for candidate in ("main", "master"):
            if self._ref_exists(candidate):
                return candidate, "scan"
        self._create_ship_target_branch(
            "main",
            target_ref,
            payload_base=payload_base,
            event_writer=event_writer,
            causation_id=causation_id,
            correlation_id=correlation_id,
        )
        return "main", "created"

    def _create_ship_target_branch(
        self,
        branch: str,
        target_ref: str,
        *,
        payload_base: dict,
        event_writer: EventWriter | None,
        causation_id: str | None,
        correlation_id: str | None,
    ) -> None:
        base = target_ref if self._ref_exists(target_ref) else "HEAD"
        self._git(self.project_root, "branch", branch, base)
        self._emit(
            event_writer,
            "ship.target.created",
            {**payload_base, "target_branch": branch, "created_from": base},
            causation_id=causation_id,
            correlation_id=correlation_id,
        )

    def _ref_exists(self, ref: str) -> bool:
        if not ref:
            return False
        result = subprocess.run(
            ["git", "rev-parse", "--verify", ref],
            cwd=self.project_root,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.returncode == 0

    def _blocked(
        self,
        payload_base: dict,
        blockers: list[str],
        *,
        event_writer: EventWriter | None,
        causation_id: str | None,
        correlation_id: str | None,
    ) -> ShipResult:
        payload = {
            **payload_base,
            "blockers": blockers,
            "completed_at": _now(),
        }
        self._emit(
            event_writer,
            "ship.blocked",
            payload,
            causation_id=causation_id,
            correlation_id=correlation_id,
        )
        return ShipResult(
            status="blocked",
            ok=False,
            event_type="ship.blocked",
            payload=payload,
        )

    @staticmethod
    def _emit(
        event_writer: EventWriter | None,
        event_type: str,
        payload: dict,
        *,
        causation_id: str | None,
        correlation_id: str | None,
    ) -> None:
        if event_writer is None:
            return
        event_writer.append(ZfEvent(
            type=event_type,
            actor="zf-cli",
            payload=payload,
            causation_id=causation_id,
            correlation_id=correlation_id,
        ))

    @staticmethod
    def _validate_id(value: str) -> None:
        if not value or not _SAFE_ID_RE.match(value):
            raise RuntimeError(f"invalid ship id: {value!r}")

    @staticmethod
    def _git(cwd: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            env=git_env(),
        )
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {detail}")
        return result.stdout.strip()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
