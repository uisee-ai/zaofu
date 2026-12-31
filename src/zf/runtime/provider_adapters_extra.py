"""Additional Coding CLI workflow adapters and transport-agnostic ProviderTuiSpec.

Implements ZF-SPEC-007 §1 / §2 / §6 for DeepSeek Harness (dsh), Qoder (qoder /
qodercli), and Antigravity CLI (agy), plus a shared transport-agnostic
`ProviderTuiSpec` reusable across `TmuxTransport` and `ZF-SPEC-005` HerdrTransport.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

from zf.core.config.backend_identity import canonical_backend_id
from zf.core.config.provider_registry import (
    all_provider_process_markers,
    get_provider_descriptor,
    resolve_cli_binary,
)
from zf.core.config.schema import RoleConfig
from zf.runtime.backend import (
    BackendAdapter,
    BackendCapabilities,
    validate_provider_session_config,
)


@dataclass(frozen=True)
class ProviderTuiSpec:
    """Transport-agnostic interactive TUI contract shared by tmux and Herdr."""

    backend_id: str
    submit_mode: str = "paste"  # "paste" | "send_keys"
    clear_input_key: str = "C-u"
    process_markers: tuple[str, ...] = ()
    blocker_patterns: tuple[tuple[str, str], ...] = ()
    supports_hooks: bool = False
    hook_namespace: str = ""


_TUI_SPECS: dict[str, ProviderTuiSpec] = {
    "claude-code": ProviderTuiSpec(
        backend_id="claude-code",
        submit_mode="send_keys",
        process_markers=("claude",),
        supports_hooks=True,
        hook_namespace="claude.hook",
    ),
    "codex": ProviderTuiSpec(
        backend_id="codex",
        submit_mode="paste",
        process_markers=("codex",),
        supports_hooks=True,
        hook_namespace="codex.hook",
    ),
    "dsh": ProviderTuiSpec(
        backend_id="dsh",
        submit_mode="paste",
        process_markers=("dsh", "deepseek-harness"),
        blocker_patterns=(
            ("login_required", "deepseek api key"),
            ("login_required", "dsh login"),
            ("permission_confirmation", "approve tool call"),
        ),
        supports_hooks=True,
        hook_namespace="provider.hook",
    ),
    "qoder": ProviderTuiSpec(
        backend_id="qoder",
        submit_mode="paste",
        process_markers=("qoder", "qodercli"),
        blocker_patterns=(
            ("login_required", "qoder login"),
            ("login_required", "authenticate with qoder"),
            ("permission_confirmation", "allow this tool"),
            ("permission_confirmation", "waiting for approval"),
        ),
        supports_hooks=True,
        hook_namespace="provider.hook",
    ),
    "antigravity": ProviderTuiSpec(
        backend_id="antigravity",
        submit_mode="paste",
        process_markers=("agy", "antigravity"),
        blocker_patterns=(
            ("login_required", "agy login"),
            ("login_required", "sign in to antigravity"),
            ("trust_prompt", "do you trust the contents of this project"),
            ("trust_prompt", "yes, i trust this folder"),
            ("permission_confirmation", "approve action"),
        ),
        supports_hooks=False,
        hook_namespace="provider.hook",
    ),
}


def tui_spec_for_backend(backend: object) -> ProviderTuiSpec:
    canonical = canonical_backend_id(backend)
    spec = _TUI_SPECS.get(canonical)
    if spec is not None:
        return spec
    desc = get_provider_descriptor(canonical)
    return ProviderTuiSpec(
        backend_id=canonical or "unknown",
        submit_mode="paste" if canonical != "claude-code" else "send_keys",
        process_markers=desc.process_markers if desc is not None else ((canonical,) if canonical else ()),
        supports_hooks=bool(desc and desc.supports_hooks),
        hook_namespace=desc.hook_namespace if desc is not None else "",
    )


class DshAdapter(BackendAdapter):
    """Workflow TUI adapter for DeepSeek Harness (`dsh tui`)."""

    def build_command(
        self,
        role: RoleConfig,
        *,
        session_id: str | None = None,
        is_resume: bool = False,
        prompt: str | None = None,
    ) -> list[str]:
        validate_provider_session_config(role, capabilities=self.capabilities)
        binary = resolve_cli_binary("dsh") or "dsh"
        cmd = [Path(binary).name if binary == "dsh" else binary, "tui"]
        if role.model and role.model != "placeholder":
            cmd.extend(["--model", role.model])
        if is_resume and session_id:
            cmd.extend(["--resume", session_id])
        return cmd

    @property
    def ready_pattern(self) -> str:
        return r"[❯›>]"

    @property
    def post_ready_delay_s(self) -> float:
        return 0.5

    @property
    def clear_command(self) -> str | None:
        return "/clear"

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            per_turn_hook=True,
            session_start_hook=False,
            native_resume=True,
            context_usage_reader=False,
            stream_json=False,
            hook_review_required=False,
            nested_agent_disable="none",
        )


class QoderAdapter(BackendAdapter):
    """Workflow TUI adapter for Qoder (`qoder` / `qodercli`)."""

    def build_command(
        self,
        role: RoleConfig,
        *,
        session_id: str | None = None,
        is_resume: bool = False,
        prompt: str | None = None,
    ) -> list[str]:
        validate_provider_session_config(role, capabilities=self.capabilities)
        binary = resolve_cli_binary("qoder") or "qoder"
        cmd = [binary]
        if role.model and role.model != "placeholder":
            cmd.extend(["--model", role.model])
        if is_resume and session_id:
            cmd.extend(["--resume", session_id])
        return cmd

    @property
    def ready_pattern(self) -> str:
        return r"[❯›>]"

    @property
    def post_ready_delay_s(self) -> float:
        return 0.5

    @property
    def clear_command(self) -> str | None:
        return "/clear"

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            per_turn_hook=True,
            session_start_hook=False,
            native_resume=True,
            context_usage_reader=False,
            stream_json=False,
            hook_review_required=False,
            nested_agent_disable="none",
        )


class AntigravityAdapter(BackendAdapter):
    """Workflow TUI adapter for Antigravity CLI (`agy`).

    Aligns with `ClaudeCodeAdapter` for unattended ZaoFu workflow workers:
    trusted worker processes launch with `--dangerously-skip-permissions` while
    semantic decisions remain with OA/kernel controlled actions.
    """

    def build_command(
        self,
        role: RoleConfig,
        *,
        session_id: str | None = None,
        is_resume: bool = False,
        prompt: str | None = None,
    ) -> list[str]:
        validate_provider_session_config(role, capabilities=self.capabilities)
        binary = resolve_cli_binary("antigravity") or "agy"
        cmd = [binary, "--dangerously-skip-permissions"]
        for path in role.constraints.allowed_paths:
            cmd.extend(["--add-dir", path])
        if role.model and role.model != "placeholder":
            cmd.extend(["--model", role.model])
        if is_resume and session_id:
            cmd.extend(["--resume", session_id])
        provider_session = role.provider_session
        if provider_session is not None and provider_session.effort:
            cmd.extend(["--effort", provider_session.effort])
        agent = (
            provider_session.agent
            if provider_session is not None and provider_session.agent
            else role.agent
        )
        if agent:
            cmd.extend(["--agent", agent])
        return cmd

    @property
    def ready_pattern(self) -> str:
        return r"(?m)^\s*[❯›>]\s*$"

    @property
    def post_ready_delay_s(self) -> float:
        return 0.5

    @property
    def clear_command(self) -> str | None:
        return None

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            per_turn_hook=False,
            session_start_hook=False,
            native_resume=True,
            context_usage_reader=True,
            stream_json=False,
            hook_review_required=False,
            nested_agent_disable="none",
        )


def _command_has_marker(command: str, marker: str) -> bool:
    pattern = rf"(^|[\s/'\"=]){re.escape(marker)}($|[\s'\":])"
    return bool(re.search(pattern, command, re.IGNORECASE))


def extract_agent_markers_from_probe(probe: dict[str, Any]) -> list[str]:
    rows = probe.get("processes")
    if not isinstance(rows, list):
        return []
    known = sorted(all_provider_process_markers())
    found: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        command = str(row.get("command") or "")
        for marker in known:
            if _command_has_marker(command, marker):
                found.add(marker)
    return sorted(found)


def probe_has_known_agent(probe: dict[str, Any], backend: str = "") -> bool:
    markers = probe.get("agent_markers")
    marker_set = {str(item).lower() for item in markers} if isinstance(markers, list) else set()
    if not marker_set:
        marker_set = set(extract_agent_markers_from_probe(probe))
    if not marker_set:
        return False
    if backend:
        spec = tui_spec_for_backend(backend)
        if spec.process_markers:
            return bool(marker_set & {m.lower() for m in spec.process_markers})
    return True


def prepare_provider_launch_argv(
    backend: object,
    argv: list[str],
    cwd: Path | None,
    *,
    project_root: Path | None = None,
    state_dir: Path | None = None,
) -> list[str]:
    """Attach per-launch flags that depend on the resolved execution cwd.

    Expands ``${ZF_PROJECT_ROOT}`` / ``${ZF_STATE_DIR}`` placeholders before
    shell quoting (which would otherwise pass them as literal strings to
    ``--add-dir``). For Antigravity CLI (`agy`), also inject an ephemeral
    `--settings` payload authorizing `trustedWorkspaces: [cwd]` so unattended
    tmux workers skip the first-run folder trust modal without mutating the
    user's host settings.json.
    """
    canonical = canonical_backend_id(backend)
    resolved_root = str(Path(project_root).resolve()) if project_root is not None else (
        str(Path(cwd).resolve()) if cwd is not None else ""
    )
    resolved_state = str(Path(state_dir).resolve()) if state_dir is not None else ""
    out: list[str] = []
    for token in argv:
        item = str(token)
        if resolved_root and "${ZF_PROJECT_ROOT}" in item:
            item = item.replace("${ZF_PROJECT_ROOT}", resolved_root)
        if resolved_state and "${ZF_STATE_DIR}" in item:
            item = item.replace("${ZF_STATE_DIR}", resolved_state)
        out.append(item)
    if canonical == "antigravity" and cwd is not None and "--settings" not in out:
        settings_json = json.dumps(
            {"trustedWorkspaces": [str(Path(cwd).resolve())]},
            separators=(",", ":"),
        )
        out.extend(["--settings", settings_json])
    return out


EXTRA_ADAPTERS: dict[str, type[BackendAdapter]] = {
    "dsh": DshAdapter,
    "qoder": QoderAdapter,
    "antigravity": AntigravityAdapter,
}


__all__ = [
    "AntigravityAdapter",
    "DshAdapter",
    "EXTRA_ADAPTERS",
    "ProviderTuiSpec",
    "QoderAdapter",
    "extract_agent_markers_from_probe",
    "prepare_provider_launch_argv",
    "probe_has_known_agent",
    "tui_spec_for_backend",
]
