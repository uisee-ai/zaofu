"""Read-only provider/backend capability projection across Kanban, Terminal, and workflow."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from zf.core.config.backend_identity import canonical_backend_id
from zf.core.config.provider_registry import (
    get_provider_descriptor,
    provider_family,
    target_headless_backends,
    target_workflow_backends,
)
from zf.runtime.backend import BackendCapabilities, get_adapter


ADAPTER_BACKENDS = (*target_workflow_backends(), "mock", "python")
HEADLESS_BACKENDS = ("deterministic", *target_headless_backends())


def project_provider_capabilities(
    *,
    config: Any | None = None,
    operator_backends: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Project static provider capabilities plus runtime availability hints."""

    now = now or datetime.now(timezone.utc)
    operator_index = {
        str(item.get("id") or ""): item
        for item in operator_backends or []
        if isinstance(item, dict) and item.get("id")
    }
    role_index = _roles_by_backend(config)
    providers = [
        _with_runtime_hints(
            provider_capability_for_backend(backend),
            operator_index.get(backend),
            role_index.get(backend, []),
        )
        for backend in (*HEADLESS_BACKENDS, *ADAPTER_BACKENDS)
    ]
    providers.sort(key=lambda row: (
        _surface_order(str(row.get("surface") or "")),
        str(row.get("backend") or ""),
    ))
    return {
        "schema_version": "provider-capabilities.v1",
        "generated_at": now.isoformat(),
        "summary": {
            "providers": len(providers),
            "native_resume": sum(1 for row in providers if row.get("native_resume")),
            "streaming": sum(1 for row in providers if row.get("streaming")),
            "interrupt": sum(1 for row in providers if row.get("interrupt")),
            "cost": sum(1 for row in providers if row.get("cost")),
            "test_mode": sum(1 for row in providers if row.get("test_mode")),
        },
        "providers": providers,
    }


def provider_capability_for_backend(backend: str) -> dict[str, Any]:
    backend = canonical_backend_id(backend)
    if backend in ADAPTER_BACKENDS:
        try:
            caps = get_adapter(backend).capabilities
            return _adapter_capability(backend, caps)
        except ValueError:
            return _descriptor_workflow_capability(backend)
    if backend == "deterministic":
        return _static_capability(
            backend,
            label="deterministic",
            family="deterministic",
            surface="builtin",
            source="builtin",
            test_mode=True,
            available=True,
        )
    desc = get_provider_descriptor(backend)
    if desc is not None and backend == desc.headless_id:
        return _static_capability(
            backend,
            label=f"{desc.label} headless",
            family=desc.family,
            surface="headless",
            source="headless",
            native_resume=desc.supports_native_resume_kanban,
            streaming=True,
            stream_json=(desc.kanban_protocol in {"claude_agent_sdk", "codex_app_server", "acp", "stream_json_canary"}),
            cancel=True,
            interrupt=True,
            tools=(desc.kanban_protocol != "stream_json_canary"),
            cost=bool(desc.cost_provider),
            context_usage=desc.family in {"claude", "codex"},
            interactive_input="durable_next_turn",
            confidence="configured_provider",
            protocol=desc.kanban_protocol,
            target_matrix=desc.target_matrix,
            opaque_session_id=desc.opaque_session_id,
            supports_model_catalog=desc.supports_model_catalog,
            supports_model_selection=desc.supports_model_selection,
            supports_background_activity=desc.supports_background_activity,
        )
    return _static_capability(
        backend or "unknown",
        label=backend or "unknown",
        family=provider_family(backend),
        surface="unknown",
        source="unknown",
        confidence="unknown",
    )


def _descriptor_workflow_capability(backend: str) -> dict[str, Any]:
    desc = get_provider_descriptor(backend)
    if desc is None:
        return _static_capability(
            backend, label=backend, family="unknown", surface="terminal", source="descriptor",
        )
    return _static_capability(
        backend,
        label=desc.label,
        family=desc.family,
        surface="terminal",
        source="descriptor",
        native_resume=desc.supports_native_resume_workflow,
        tools=True,
        cost=bool(desc.cost_provider),
        context_usage=desc.supports_usage_reader_workflow,
        interactive_input="provider_managed",
        native_same_turn_input=True,
        confidence="declared_only",
        protocol="tui",
        target_matrix=desc.target_matrix,
        opaque_session_id=desc.opaque_session_id,
        supports_model_selection=desc.supports_model_selection,
    )


def _adapter_capability(backend: str, caps: BackendCapabilities) -> dict[str, Any]:
    desc = get_provider_descriptor(backend)
    test_mode = backend in {"mock", "python"}
    family = "mock" if test_mode else (desc.family if desc is not None else provider_family(backend))
    label = (
        {"mock": "Mock", "python": "Python/mock"}.get(backend, backend)
        if test_mode
        else (desc.label if desc is not None else backend)
    )
    return {
        **_static_capability(
            backend,
            label=label,
            family=family,
            surface="mock" if test_mode else "terminal",
            source="adapter",
            native_resume=caps.native_resume,
            streaming=caps.stream_json,
            stream_json=caps.stream_json,
            tools=not test_mode,
            cost=bool(caps.context_usage_reader and not test_mode),
            context_usage=caps.context_usage_reader,
            interactive_input="none" if test_mode else "provider_managed",
            native_same_turn_input=not test_mode,
            test_mode=test_mode,
            confidence="adapter_static",
            protocol="mock" if test_mode else "tui",
            target_matrix=bool(desc and desc.target_matrix),
            opaque_session_id=bool(desc.opaque_session_id) if desc is not None else True,
            supports_model_selection=bool(desc.supports_model_selection) if desc is not None else False,
        ),
        "per_turn_hook": caps.per_turn_hook,
        "session_start_hook": caps.session_start_hook,
        "hook_review_required": caps.hook_review_required,
        "nested_agent_disable": caps.nested_agent_disable,
        "native_goal": caps.native_goal,
        "native_multi_agent": caps.native_multi_agent,
        "child_lineage": caps.child_lineage,
        "child_permission_isolation": caps.child_permission_isolation,
        "compound_resume": caps.compound_resume,
        "root_only_result_channel": caps.root_only_result_channel,
        "adapter_capabilities": asdict(caps),
    }


def _static_capability(
    backend: str,
    *,
    label: str,
    family: str,
    surface: str,
    source: str,
    native_resume: bool = False,
    streaming: bool = False,
    stream_json: bool = False,
    cancel: bool = False,
    interrupt: bool = False,
    tools: bool = False,
    cost: bool = False,
    context_usage: bool = False,
    interactive_input: str = "none",
    native_same_turn_input: bool = False,
    test_mode: bool = False,
    available: bool | None = None,
    confidence: str = "conservative",
    protocol: str = "",
    target_matrix: bool = False,
    opaque_session_id: bool = True,
    supports_model_catalog: bool = False,
    supports_model_selection: bool = False,
    supports_background_activity: bool = False,
) -> dict[str, Any]:
    return {
        "backend": backend,
        "provider": backend,
        "label": label,
        "family": family,
        "surface": surface,
        "source": source,
        "protocol": protocol,
        "target_matrix": target_matrix,
        "available": available,
        "availability": (
            "available" if available is True
            else "unavailable" if available is False
            else "not_checked"
        ),
        "availability_reason": "",
        "cli_version": "",
        "verification_status": "declared",
        "native_resume": native_resume,
        "resume": native_resume,
        "opaque_session_id": opaque_session_id,
        "streaming": streaming,
        "stream_json": stream_json,
        "cancel": cancel,
        "interrupt": interrupt,
        "tools": tools,
        "cost": cost,
        "context_usage": context_usage,
        "interactive_input": interactive_input,
        "native_same_turn_input": native_same_turn_input,
        "supports_model_catalog": supports_model_catalog,
        "supports_model_selection": supports_model_selection,
        "supports_background_activity": supports_background_activity,
        "context": "provider_usage" if context_usage else "unknown",
        "workdir": "project",
        "test_mode": test_mode,
        "confidence": confidence,
        "roles": [],
    }


def _with_runtime_hints(
    row: dict[str, Any],
    operator_backend: dict[str, Any] | None,
    roles: list[str],
) -> dict[str, Any]:
    out = dict(row)
    if operator_backend is not None:
        available = bool(operator_backend.get("available"))
        out["available"] = available
        out["availability"] = "available" if available else "missing_command"
        out["availability_reason"] = str(operator_backend.get("reason") or "")
        out["cli_version"] = str(operator_backend.get("cli_version") or "")
        out["verification_status"] = (
            "probed" if operator_backend.get("cli_version") else "declared"
        )
        out["default"] = bool(operator_backend.get("default"))
        out["source"] = str(operator_backend.get("source") or out.get("source") or "")
    out["roles"] = roles
    out["role_count"] = len(roles)
    return out


def _roles_by_backend(config: Any | None) -> dict[str, list[str]]:
    roles: dict[str, list[str]] = {}
    for role in getattr(config, "roles", []) or []:
        backend = canonical_backend_id(getattr(role, "backend", ""))
        if not backend:
            continue
        roles.setdefault(backend, []).append(str(getattr(role, "instance_id", "") or getattr(role, "name", "")))
    for values in roles.values():
        values.sort()
    return roles


def _surface_order(surface: str) -> int:
    return {
        "headless": 0,
        "terminal": 1,
        "builtin": 2,
        "mock": 3,
    }.get(surface, 9)


__all__ = [
    "ADAPTER_BACKENDS",
    "HEADLESS_BACKENDS",
    "project_provider_capabilities",
    "provider_capability_for_backend",
]
