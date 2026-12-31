"""Zero-token deterministic read-only host tools for compiled workflow programs.

Executes bounded read-only project inspections (`host.glob`, `host.git_diff_files`,
`host.read_check`) inside the kernel without invoking an LLM turn, and preserves a
first-class distinction between:
- `status="denied"` (`denied=True`, `failed=False`): policy, scope, or security
  boundary rejected the call. Settled cleanly and returned to the workflow program
  so compiled `if res["denied"]:` branches can skip or fall back gracefully.
- `status="failed"` (`denied=False`, `failed=True`): genuine runtime/tool failure
  (missing file, invalid git ref, I/O error). Fails closed (`RunProgramError`) by
  default unless the call explicitly requests `allow_failure=True`.
"""

from __future__ import annotations

from fnmatch import fnmatch
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Mapping

from zf.core.events.model import ZfEvent
from zf.core.security.redaction import redact_text
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program import (
    READONLY_HOST_TOOL_RESULT_SCHEMA,
    READONLY_HOST_TOOLS,
)
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.recovery_authorization import current_run_grant
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import (
    WorkflowOperationService,
    load_workflow_operation,
    stable_operation_id,
)


_MAX_RESULTS_CAP = 64
_MAX_MATCHES_CAP = 32
_MAX_READ_BYTES = 262_144
_MAX_LINE_SNIPPET_CHARS = 160
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9._/~^@][A-Za-z0-9._/~^@-]{0,127}$")
_SENSITIVE_NAMES = frozenset({
    ".env",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
})
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_SENSITIVE_DIRS = frozenset({".git", ".ssh", ".aws"})


def _result(
    *,
    status: str,
    summary: str,
    items: list[str] | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    rows = list(items or [])[:_MAX_RESULTS_CAP]
    return {
        "status": status,
        "denied": status == "denied",
        "failed": status == "failed",
        "items": rows,
        "count": len(rows),
        "truncated": bool(truncated),
        "summary": str(summary or ""),
    }


def _strip_dot_slash(raw: str) -> str:
    cleaned = str(raw or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _sensitive_rel_path(rel_posix: str, state_dir_name: str) -> str | None:
    cleaned = _strip_dot_slash(rel_posix)
    if not cleaned:
        return None
    parts = [p for p in cleaned.split("/") if p]
    blocked_dirs = set(_SENSITIVE_DIRS)
    state_top = _strip_dot_slash(state_dir_name).strip("/").split("/")[0] if state_dir_name else ".zf"
    if state_top:
        blocked_dirs.add(state_top)
    for part in parts:
        if part in blocked_dirs:
            return f"access to protected directory {part!r} is denied"
        if part in _SENSITIVE_NAMES or part.startswith(".env."):
            return f"access to sensitive file {part!r} is denied"
        if any(part.lower().endswith(suffix) for suffix in _SENSITIVE_SUFFIXES):
            return f"access to key/certificate file {part!r} is denied"
    return None


def _check_relative_spec(spec: str, *, label: str, state_dir_name: str) -> str | None:
    raw = str(spec or "").strip()
    if not raw:
        return f"{label} must be a non-empty relative path"
    if "\x00" in raw or "\n" in raw or "\r" in raw:
        return f"{label} contains control characters"
    if raw.startswith("/") or raw.startswith("\\") or raw.startswith("~"):
        return f"{label} must stay relative to project root"
    if re.match(r"^[A-Za-z]:", raw):
        return f"{label} must stay relative to project root"
    parts = raw.replace("\\", "/").split("/")
    if any(p == ".." for p in parts):
        return f"{label} path traversal ('..') is denied"
    return _sensitive_rel_path("/".join(parts), state_dir_name)


def _check_policy_gates(
    capability: str,
    rel_target: str,
    policy: Mapping[str, Any] | None,
) -> str | None:
    if not isinstance(policy, Mapping):
        return None
    if policy.get("enabled") is False:
        return "readonly host tools are disabled by policy"
    denied_tools = policy.get("denied_tools") or []
    if isinstance(denied_tools, (list, tuple, set)) and capability in denied_tools:
        return f"{capability} is denied by policy"
    allowed_tools = policy.get("allowed_tools")
    if isinstance(allowed_tools, (list, tuple, set)) and capability not in allowed_tools:
        return f"{capability} is not listed in policy allowed_tools"
    norm = _strip_dot_slash(rel_target)
    denied_prefixes = policy.get("denied_prefixes") or []
    if norm and isinstance(denied_prefixes, (list, tuple)):
        for pref in denied_prefixes:
            pref_clean = _strip_dot_slash(str(pref or ""))
            if pref_clean and (norm == pref_clean.rstrip("/") or norm.startswith(pref_clean) or fnmatch(norm, pref_clean)):
                return f"path {norm!r} matches denied policy prefix {pref_clean!r}"
    allowed_prefixes = policy.get("allowed_prefixes")
    if norm and isinstance(allowed_prefixes, (list, tuple)) and allowed_prefixes:
        matched = False
        for pref in allowed_prefixes:
            pref_clean = _strip_dot_slash(str(pref or ""))
            if pref_clean and (norm == pref_clean.rstrip("/") or norm.startswith(pref_clean) or fnmatch(norm, pref_clean)):
                matched = True
                break
        if not matched:
            return f"path {norm!r} is outside policy allowed_prefixes"
    return None


def _bounded_int(raw: Any, *, default: int, cap: int, label: str) -> int:
    if raw is None:
        return default
    if type(raw) is not int or raw < 1:
        raise RunProgramError(f"{label} must be a positive integer")
    return min(raw, cap)


def _run_glob(
    project_root: Path,
    spec: Mapping[str, Any],
    *,
    state_dir_name: str,
    policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    pattern = spec.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        raise RunProgramError("host.glob requires a non-empty string 'pattern'")
    max_results = _bounded_int(spec.get("max_results"), default=_MAX_RESULTS_CAP, cap=_MAX_RESULTS_CAP, label="max_results")
    denied_reason = _check_relative_spec(pattern, label="pattern", state_dir_name=state_dir_name)
    if denied_reason is None:
        denied_reason = _check_policy_gates("host.glob", pattern, policy)
    if denied_reason is not None:
        return _result(status="denied", summary=denied_reason)

    root = project_root.resolve()
    items: list[str] = []
    truncated = False
    try:
        candidates = sorted(root.glob(pattern))
    except (OSError, ValueError) as exc:
        return _result(status="failed", summary=f"glob failed: {exc}")

    for candidate in candidates:
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            continue
        if not resolved.is_file():
            continue
        rel = resolved.relative_to(root).as_posix()
        if _sensitive_rel_path(rel, state_dir_name) is not None:
            continue
        if _check_policy_gates("host.glob", rel, policy) is not None:
            continue
        if len(items) >= max_results:
            truncated = True
            break
        items.append(rel)
    return _result(
        status="ok",
        items=items,
        truncated=truncated,
        summary=f"matched {len(items)} file(s) for pattern {pattern!r}" + (" (truncated)" if truncated else ""),
    )


def _validate_git_ref(value: Any, label: str) -> tuple[str | None, str | None]:
    if not isinstance(value, str) or not value.strip():
        return None, f"{label} must be a non-empty git ref"
    cleaned = value.strip()
    if cleaned.startswith("-") or ".." in cleaned or "@{" in cleaned or not _GIT_REF_RE.fullmatch(cleaned):
        return None, f"{label} {cleaned!r} is denied by git ref safety policy"
    return cleaned, None


def _run_git_diff_files(
    project_root: Path,
    spec: Mapping[str, Any],
    *,
    state_dir_name: str,
    policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if "base_ref" not in spec:
        raise RunProgramError("host.git_diff_files requires 'base_ref'")
    base_ref, ref_denied = _validate_git_ref(spec.get("base_ref"), "base_ref")
    if ref_denied:
        return _result(status="denied", summary=ref_denied)
    head_raw = spec.get("head_ref", "HEAD")
    head_ref, head_denied = _validate_git_ref(head_raw, "head_ref")
    if head_denied:
        return _result(status="denied", summary=head_denied)
    max_results = _bounded_int(spec.get("max_results"), default=_MAX_RESULTS_CAP, cap=_MAX_RESULTS_CAP, label="max_results")
    path_prefix = str(spec.get("path_prefix") or "").strip()
    if path_prefix:
        prefix_denied = _check_relative_spec(path_prefix, label="path_prefix", state_dir_name=state_dir_name)
        if prefix_denied is not None:
            return _result(status="denied", summary=prefix_denied)
    policy_denied = _check_policy_gates("host.git_diff_files", path_prefix, policy)
    if policy_denied is not None:
        return _result(status="denied", summary=policy_denied)

    root = project_root.resolve()
    cmd = [
        "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        "-C",
        str(root),
        "diff",
        "--name-only",
        base_ref,
        head_ref,
    ]
    if path_prefix:
        cmd.extend(["--", path_prefix])
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _result(status="failed", summary=f"git diff execution failed: {exc}")
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[0][:180] if err else f"exit code {proc.returncode}"
        return _result(status="failed", summary=f"git diff failed: {detail}")

    items: list[str] = []
    truncated = False
    for raw_line in sorted({line.strip() for line in proc.stdout.splitlines() if line.strip()}):
        if _sensitive_rel_path(raw_line, state_dir_name) is not None:
            continue
        if _check_policy_gates("host.git_diff_files", raw_line, policy) is not None:
            continue
        if len(items) >= max_results:
            truncated = True
            break
        items.append(raw_line)
    return _result(
        status="ok",
        items=items,
        truncated=truncated,
        summary=f"found {len(items)} changed file(s) between {base_ref} and {head_ref}"
        + (" (truncated)" if truncated else ""),
    )


def _run_read_check(
    project_root: Path,
    spec: Mapping[str, Any],
    *,
    state_dir_name: str,
    policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    rel_path = spec.get("path")
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise RunProgramError("host.read_check requires a non-empty string 'path'")
    contains = spec.get("contains")
    if contains is not None and not isinstance(contains, str):
        raise RunProgramError("host.read_check 'contains' must be a string")
    max_matches = _bounded_int(spec.get("max_matches"), default=_MAX_MATCHES_CAP, cap=_MAX_MATCHES_CAP, label="max_matches")

    denied_reason = _check_relative_spec(rel_path, label="path", state_dir_name=state_dir_name)
    if denied_reason is None:
        denied_reason = _check_policy_gates("host.read_check", rel_path, policy)
    if denied_reason is not None:
        return _result(status="denied", summary=denied_reason)

    root = project_root.resolve()
    target = (root / rel_path).resolve()
    try:
        resolved_rel = target.relative_to(root).as_posix()
    except ValueError:
        return _result(status="denied", summary=f"resolved path for {rel_path!r} escapes project root")
    if _sensitive_rel_path(resolved_rel, state_dir_name) is not None:
        return _result(status="denied", summary=f"resolved path {resolved_rel!r} is protected")
    if not target.exists():
        return _result(status="failed", summary=f"file not found: {resolved_rel}")
    if not target.is_file():
        return _result(status="failed", summary=f"target is not a regular file: {resolved_rel}")
    try:
        size = target.stat().st_size
    except OSError as exc:
        return _result(status="failed", summary=f"cannot stat {resolved_rel}: {exc}")
    if size > _MAX_READ_BYTES:
        return _result(status="failed", summary=f"file exceeds {_MAX_READ_BYTES} byte read_check cap: {resolved_rel}")
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _result(status="failed", summary=f"cannot read UTF-8 text from {resolved_rel}: {exc}")

    if not contains:
        return _result(
            status="ok",
            items=[f"exists:{size}B"],
            summary=f"file {resolved_rel} is readable ({size} bytes)",
        )

    matches: list[str] = []
    truncated = False
    for line_no, line in enumerate(text.splitlines(), 1):
        if contains in line:
            if len(matches) >= max_matches:
                truncated = True
                break
            snippet = redact_text(line.strip())[:_MAX_LINE_SNIPPET_CHARS]
            matches.append(f"{line_no}: {snippet}")
    return _result(
        status="ok",
        items=matches,
        truncated=truncated,
        summary=f"found {len(matches)} match(es) in {resolved_rel}" + (" (truncated)" if truncated else ""),
    )


def execute_readonly_host_tool(
    capability: str,
    project_root: Path,
    arguments: Any,
    *,
    state_dir_name: str = ".zf",
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one bounded deterministic zero-token read-only host tool."""
    if capability not in READONLY_HOST_TOOLS:
        raise RunProgramError(f"unsupported read-only host tool: {capability!r}")
    spec = arguments[0] if isinstance(arguments, list) and len(arguments) == 1 else arguments
    if not isinstance(spec, Mapping):
        raise RunProgramError(f"{capability} requires one mapping of named arguments")
    if capability == "host.glob":
        return _run_glob(project_root, spec, state_dir_name=state_dir_name, policy=policy)
    if capability == "host.git_diff_files":
        return _run_git_diff_files(project_root, spec, state_dir_name=state_dir_name, policy=policy)
    return _run_read_check(project_root, spec, state_dir_name=state_dir_name, policy=policy)


def _authorize_readonly(runtime: Any, payload: Mapping[str, Any], run_id: str, events: list[ZfEvent]) -> None:
    from zf.runtime.workflow_program_dispatch import require_approved_program

    require_approved_program(runtime, payload, run_id, events)
    _, error = current_run_grant(runtime.config, events, run_id)
    from zf.runtime.run_continuation import blocking_decisions_for_action
    from zf.runtime.run_manager import _pending_human_decisions

    if error or blocking_decisions_for_action(_pending_human_decisions(events), {"workflow_run_id": run_id}, events=events):
        raise RunProgramError(error or "readonly host tool is waiting for the Run owner")


def fulfil_readonly_tool(
    runtime: Any,
    payload: Mapping[str, Any],
    *,
    run_id: str,
    step: Mapping[str, Any],
    call: Mapping[str, Any],
    arguments: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fulfil a compiled read-only host tool call with durable operation & receipt sidecars."""
    capability = str(call.get("capability") or "")
    if capability not in READONLY_HOST_TOOLS:
        raise RunProgramError(f"unsupported read-only host tool: {capability!r}")
    spec = arguments[0] if isinstance(arguments, list) and len(arguments) == 1 else arguments
    if not isinstance(spec, Mapping):
        raise RunProgramError(f"{capability} requires one argument object")
    allow_failure = bool(spec.get("allow_failure", False))
    policy = step.get("readonly_host_policy") if isinstance(step.get("readonly_host_policy"), Mapping) else {}
    state_dir_name = str(getattr(getattr(runtime.config, "project", None), "state_dir", ".zf") or ".zf")

    op = stable_operation_id(
        workflow_run_id=run_id,
        parent_stage_id=str(call["step"]),
        operation_type=capability,
        operation_key=str(call.get("invocation_key") or digest([step["compiled_sha256"], capability, dict(spec)])),
    )
    attempt = op + "-1"
    with locked_path(runtime.state_dir / "locks" / "readonly-host-tools"):
        events = runtime.event_log.read_all()
        _authorize_readonly(runtime, payload, run_id, events)
        identity: dict[str, Any] = {
            "workflow_run_id": run_id,
            "operation_id": op,
            "attempt_id": attempt,
            "compiled_sha256": step["compiled_sha256"],
            "stage_id": call["step"],
            "tool": capability,
        }
        if call.get("invocation_key"):
            identity["invocation_key"] = call["invocation_key"]
            identity["input_digest"] = call["input_digest"]
            identity["contract_digest"] = payload["generic_workflow_contract_digest"]
        service = WorkflowOperationService(
            state_dir=runtime.state_dir,
            event_log=runtime.event_log,
            event_writer=runtime.event_writer,
        )
        prepared = service.ensure_operation(
            workflow_run_id=run_id,
            operation_id=op,
            operation_type=capability,
            parent_stage_id=str(call["step"]),
            role_instance="workflow-host",
            active_attempt_id=attempt,
            request={**identity, "arguments": dict(spec), "readonly_policy_digest": digest(dict(policy))},
        )
        if prepared.status == "divergent":
            raise RunProgramError(f"{capability} arguments changed for the same member")
        binding = {"operation_id": op, "request_hash": prepared.request_hash, "workflow_run_id": run_id}
        recorded = next(
            (
                e.payload["receipt_ref"]
                for e in events
                if e.type == "runtime.action.attempt.completed"
                and e.origin == "kernel"
                and e.actor == "workflow-host"
                and e.payload.get("operation_id") == op
                and e.payload.get("request_hash") == prepared.request_hash
            ),
            None,
        )
        if recorded:
            descriptor = recorded
        else:
            op_status = load_workflow_operation(runtime.event_log, op)["status"]
            if op_status != "requested":
                raise RunProgramError(f"{capability} has an unresolved prior attempt; reconcile the original operation")
            service.mark_started(
                **binding,
                active_attempt_id=attempt,
                dispatch_id=attempt,
                role_instance="workflow-host",
            )
            fact = {**identity, "request_hash": prepared.request_hash, "action": "workflow-program-readonly-tool"}
            runtime.event_writer.append(
                ZfEvent(
                    type="runtime.action.attempt.started",
                    origin="kernel",
                    actor="workflow-host",
                    correlation_id=run_id,
                    payload=fact,
                )
            )
            raw_result = execute_readonly_host_tool(
                capability,
                Path(runtime.project_root),
                spec,
                state_dir_name=state_dir_name,
                policy=policy,
            )
            descriptor = write_immutable_json_sidecar(
                runtime.state_dir,
                {
                    "schema_version": "program-host-receipt.v1",
                    **identity,
                    "request_hash": prepared.request_hash,
                    "execution": {
                        "source_stable": True,
                        "evidence_status": "collected",
                        "output_truncated": False,
                        "outcome": raw_result["status"],
                        "tool": capability,
                        "zero_token": True,
                    },
                    "result": raw_result,
                },
                root="workflow/program/host-receipts",
                kind="program_host_receipt",
                schema_version="program-host-receipt.v1",
                created_by="workflow-host",
            )
            runtime.event_writer.append(
                ZfEvent(
                    type="runtime.action.attempt.completed",
                    origin="kernel",
                    actor="workflow-host",
                    correlation_id=run_id,
                    payload={**fact, "receipt_ref": descriptor},
                )
            )
        receipt = hydrate_sidecar_ref(runtime.state_dir, descriptor).payload
        if any(receipt.get(k) != v for k, v in {**identity, "request_hash": prepared.request_hash}.items()):
            raise RunProgramError("readonly host receipt is bound to another operation, attempt, or tool")
        raw_result = receipt.get("result")
        if not isinstance(raw_result, dict):
            raise RunProgramError("readonly host receipt is missing structured result")
        service.settle(**binding, admitted_call_result_ref=descriptor)
        if raw_result.get("status") == "failed" and not allow_failure:
            raise RunProgramError(f"{capability} failed: {raw_result.get('summary') or 'execution error'}")
        return {**raw_result, "receipt": descriptor["ref"]}, descriptor


__all__ = [
    "READONLY_HOST_TOOLS",
    "READONLY_HOST_TOOL_RESULT_SCHEMA",
    "execute_readonly_host_tool",
    "fulfil_readonly_tool",
]
