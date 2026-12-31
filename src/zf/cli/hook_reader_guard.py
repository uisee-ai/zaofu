"""Pre-tool read-only guard and env-first actor attribution for reader roles.

Prevents read-only workflow roles (``reviewer``, ``qa``, ``verify``,
``candidate-verify``, ``judge``, etc.) from mutating project files even when
they run in zero-checkout ``project_root`` or reuse an idle writer worktree,
while permitting controlled ``zf emit`` / ``zf result submit`` commands,
Kernel-authorized result scratch/draft files, and declared plan-artifact
``operation_write_scopes``.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from zf.cli.hook_workdir_guard import (
    _command_uses_only_authorized_result_scratch,
    actor_from_workdir_cwd,
    explicit_actor_from_hook,
    bash_command_looks_mutating,
    is_authorized_result_scratch_target,
    runtime_write_guard_text,
    tool_input_digest,
    write_target_operations,
)
from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.result_submit import authorized_operation_workdir_write_scopes


_SCRATCH_UPDATE_OPS = frozenset({
    "update",
    "write",
    "edit",
    "multiedit",
    "notebookedit",
})
_PROTECTED_RUNTIME_FILES = frozenset({
    "events.jsonl",
    "kanban.json",
    "feature_list.json",
    "session.yaml",
    "role_sessions.yaml",
    "progress.md",
})
_PROTECTED_RUNTIME_DIRS = frozenset({
    "task_docs",
    "refs",
})
_WRITE_TOOL_NAMES = frozenset({
    "apply_patch",
    "edit",
    "multiedit",
    "notebookedit",
    "write",
})


def mentions_protected_runtime_state(
    text: str,
    *,
    state_dir: Path,
) -> list[str]:
    haystack = text.replace("\\/", "/")
    state_text = str(state_dir)
    state_name = state_dir.name
    matches: list[str] = []
    for dirname in sorted(_PROTECTED_RUNTIME_DIRS):
        needles = (
            f"{state_text}/{dirname}",
            f"{state_name}/{dirname}",
            f".zf/{dirname}",
        )
        if any(needle in haystack for needle in needles):
            matches.append(dirname)
    for filename in sorted(_PROTECTED_RUNTIME_FILES):
        needles = (
            f"{state_text}/{filename}",
            f"{state_name}/{filename}",
            f".zf/{filename}",
        )
        if any(needle in haystack for needle in needles):
            matches.append(filename)
    return matches


def evaluate_runtime_write_guard(
    *,
    state_dir: Path,
    event_type: str,
    actor: str,
    event_payload: dict,
    event_log: EventLog,
    event_writer: EventWriter,
    causation_id: str | None,
    should_check_actor: Callable[[str], bool],
    active_task_id_for_actor: Callable[[EventLog, str], str],
) -> int:
    """Block worker attempts to mutate kernel-managed runtime projections."""
    if not event_type.endswith(".pre_tool_use") or not should_check_actor(actor):
        return 0
    tool_name = str(event_payload.get("tool_name") or "").strip()
    tool_input = event_payload.get("tool_input")
    input_text = runtime_write_guard_text(
        tool_name, tool_input, cwd=str(event_payload.get("cwd") or "")
    )
    lower_tool = tool_name.lower()
    protected = mentions_protected_runtime_state(input_text, state_dir=state_dir)
    reason = ""
    if lower_tool in _WRITE_TOOL_NAMES and protected:
        reason = "write_tool_targets_runtime_state"
    elif lower_tool in {"bash", "shell"}:
        command = str(tool_input.get("command") or "") if isinstance(tool_input, dict) else input_text
        literal_targets = (
            write_target_operations(tool_name, tool_input)
            if isinstance(tool_input, dict)
            else []
        )
        if literal_targets:
            if protected:
                reason = "shell_write_targets_runtime_state"
        elif " zf task-doc ingest " in f" {command.strip()} ":
            reason = "worker_task_doc_ingest_forbidden"
        elif protected and bash_command_looks_mutating(command):
            reason = "shell_write_targets_runtime_state"
    if not reason:
        return 0

    task_id = active_task_id_for_actor(event_log, actor)
    try:
        event_writer.append(ZfEvent(
            type="worker.runtime_write.rejected",
            actor="zf-cli",
            task_id=task_id or None,
            payload={
                "reason": reason,
                "worker": actor,
                "origin_event": event_type,
                "tool_name": tool_name,
                "protected_targets": protected,
            },
            causation_id=causation_id,
        ))
    except Exception:
        pass
    print(
        "ZaoFu blocked this tool call: workers may read kernel-managed "
        "runtime projections, but must not write task_docs/refs/truth files. "
        "Emit an event or ask the operator/kernel to update the projection.",
        file=sys.stderr,
    )
    return 2


def resolve_non_codex_hook_actor(
    *,
    state_dir: Path,
    payload: dict,
    actor: str,
) -> str:
    """Prefer explicit managed worker env identity over workdir-cwd guessing.

    When a reader role reuses an idle writer's worktree
    (``.zf/workdirs/dev-codex/project``), guessing the actor from ``cwd`` alone
    would misattribute the hook to the writer and bypass reader write guards.
    """
    env_instance = str(
        os.environ.get("ZF_ROLE_INSTANCE")
        or os.environ.get("ZF_HOOK_TOKEN")
        or ""
    ).strip()
    if env_instance:
        return env_instance
    explicit_actor = explicit_actor_from_hook(payload)
    if explicit_actor:
        return explicit_actor
    cwd_actor = actor_from_workdir_cwd(state_dir, payload)
    if cwd_actor:
        return cwd_actor
    if actor == "unknown" or actor.startswith("unresolved:"):
        env_actor = str(
            os.environ.get("ZF_HOOK_ACTOR") or os.environ.get("ZF_ACTOR") or ""
        ).strip()
        if env_actor:
            return env_actor
    return actor


def _path_is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (OSError, ValueError):
        return False


_CONTAINER_RO_SHELL_WRITE_RE = re.compile(
    r"(?:"
    r"\bpython3?\s+.*?\b(?:open\s*\([^)]*['\"][wa+x]|write_text\s*\(|write_bytes\s*\(|shutil\.(?:copy|move|rmtree)|os\.(?:remove|unlink|rename|replace))"
    r"|\bnode\s+.*?\b(?:writeFile|appendFile|rmSync|unlinkSync|renameSync)"
    r"|\b(?:perl|ruby)\s+-[a-zA-Z]*i"
    r"|\bsed\s+-[a-zA-Z]*i"
    r"|\bgit\s+(?:commit|reset|clean|checkout|apply|cherry-pick|am|rebase|merge|mv|rm)\b"
    r"|\b(?:tee|truncate|install|dd)\b"
    r")",
    re.IGNORECASE | re.DOTALL,
)


def _shell_command_blocked_in_container_ro(command: str) -> bool:
    """Extra strict shell mutation detector for `reader_sandbox=container_ro`."""
    stripped = str(command or "").strip()
    if not stripped:
        return False
    if re.match(r"^(?:uv\s+run\s+)?zf\s+(?:emit|events|trace|artifact|result|state|sessions|resume)\b", stripped):
        if ">" not in stripped and "&&" not in stripped and ";" not in stripped:
            return False
    return bool(_CONTAINER_RO_SHELL_WRITE_RE.search(stripped))


def _configured_reader_sandbox_mode(config: ZfConfig | None) -> str:
    workdirs_cfg = getattr(getattr(config, "runtime", None), "workdirs", None)
    return str(getattr(workdirs_cfg, "reader_sandbox", "hook") or "hook").strip().lower()


def _configured_reader_role(
    *,
    config: ZfConfig | None,
    state_dir: Path,
    project_root: Path,
    actor: str,
) -> RoleConfig | None:
    if not actor:
        return None
    effective_config = config
    if effective_config is None or not any(
        role.instance_id == actor or role.name == actor
        for role in effective_config.roles
    ):
        for candidate_root in (state_dir.parent, project_root):
            cfg_file = Path(candidate_root) / "zf.yaml"
            if cfg_file.is_file():
                try:
                    from zf.core.config.loader import load_config

                    loaded = load_config(cfg_file)
                    if any(
                        role.instance_id == actor or role.name == actor
                        for role in loaded.roles
                    ):
                        effective_config = loaded
                        break
                except Exception:
                    continue
    if effective_config is None:
        return None
    workdirs_cfg = getattr(getattr(effective_config, "runtime", None), "workdirs", None)
    if str(getattr(workdirs_cfg, "reader_sandbox", "hook") or "hook").strip().lower() == "off":
        return None
    matched = next(
        (
            role
            for role in effective_config.roles
            if role.instance_id == actor or role.name == actor
        ),
        None,
    )
    if matched is None:
        return None
    from zf.runtime.workdirs import _resolve_role_kind

    if _resolve_role_kind(matched) != "reader":
        return None
    return matched


def _target_in_operation_scope(
    *,
    target: Path,
    cwd: Path,
    operation_scope: list[str],
) -> bool:
    if not operation_scope:
        return False
    from zf.runtime.task_refs import _path_allowed_by_scope

    try:
        rel = target.resolve(strict=False).relative_to(cwd.resolve(strict=False)).as_posix()
    except (OSError, ValueError):
        return False
    return _path_allowed_by_scope(rel, operation_scope)


def evaluate_reader_readonly_guard(
    *,
    config: ZfConfig | None,
    state_dir: Path,
    project_root: Path,
    event_type: str,
    actor: str,
    event_payload: dict,
    event_log: EventLog,
    event_writer: EventWriter,
    causation_id: str | None,
    should_check_actor: Callable[[str], bool],
    active_task_id_for_actor: Callable[[EventLog, str], str],
) -> int:
    """Block project/worktree source mutations attempted by read-only reader roles."""
    if not event_type.endswith(".pre_tool_use") or not should_check_actor(actor):
        return 0
    role = _configured_reader_role(
        config=config,
        state_dir=state_dir,
        project_root=project_root,
        actor=actor,
    )
    if role is None:
        return 0
    tool_input = event_payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 0
    tool_name = str(event_payload.get("tool_name") or "").strip()
    lower_tool = tool_name.lower()
    raw_cwd = str(event_payload.get("cwd") or "").strip()
    cwd = Path(raw_cwd) if raw_cwd else Path(project_root)

    operations = write_target_operations(tool_name, tool_input, cwd=str(cwd))
    command = (
        str(tool_input.get("command") or "")
        if lower_tool in {"bash", "shell"}
        else ""
    )
    sandbox_mode = _configured_reader_sandbox_mode(config)
    mutating_shell = bool(
        command
        and (
            bash_command_looks_mutating(command)
            or (sandbox_mode == "container_ro" and _shell_command_blocked_in_container_ro(command))
        )
    )
    if not operations and not mutating_shell:
        return 0

    task_id = active_task_id_for_actor(event_log, actor)
    operation_scope = authorized_operation_workdir_write_scopes(
        state_dir,
        event_log,
        role_instance=actor,
        task_id=task_id,
    )
    protected_roots = {
        Path(project_root).resolve(strict=False),
        state_dir.parent.resolve(strict=False),
        state_dir.resolve(strict=False),
        cwd.resolve(strict=False),
    }

    offending: list[str] = []
    for operation, raw_target in operations:
        if operation == "mkdir" and operation_scope:
            continue
        target = Path(raw_target).expanduser()
        target = target if target.is_absolute() else cwd / target
        if (
            operation in _SCRATCH_UPDATE_OPS
            and is_authorized_result_scratch_target(
                state_dir,
                event_log,
                actor=actor,
                target=target,
                cwd=cwd,
            )
        ):
            continue
        if _target_in_operation_scope(
            target=target,
            cwd=cwd,
            operation_scope=operation_scope,
        ):
            continue
        if any(_path_is_within(target, root) for root in protected_roots):
            offending.append(str(target))

    if lower_tool in {"bash", "shell"} and mutating_shell and not operations:
        if not operation_scope and not _command_uses_only_authorized_result_scratch(
            command=command,
            project_root=Path(project_root),
            state_dir=state_dir,
            event_log=event_log,
            actor=actor,
        ):
            offending.append(command.strip()[:160] or "<mutating_shell>")

    if not offending:
        return 0

    try:
        event_writer.append(ZfEvent(
            type="worker.scope_write.rejected",
            actor="zf-cli",
            task_id=task_id or None,
            payload={
                "reason": "reader_readonly_guard",
                "failure_class": "reader_write_violation",
                "worker": actor,
                "role": role.name,
                "role_kind": "reader",
                "origin_event": event_type,
                "tool_name": tool_name,
                "tool_input_digest": tool_input_digest(tool_input),
                "command_class": (
                    "mutating_shell"
                    if lower_tool in {"bash", "shell"}
                    else "provider_write"
                ),
                "offending_paths": sorted(set(offending))[:10],
            },
            causation_id=causation_id,
        ))
    except Exception:
        pass
    print(
        f"ZaoFu blocked this write: role '{actor}' ({role.name}) is a read-only "
        "reader role and must not modify project source files. Run read/test "
        "inspection commands and submit findings via the declared result scratch "
        "or `zf emit` / `zf result submit`.",
        file=sys.stderr,
    )
    return 2
