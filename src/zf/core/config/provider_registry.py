"""Canonical ProviderDescriptor registry shared across Kanban, Web Terminal, and workflow.

ZF-SPEC-007 single source of truth for the five target Coding CLI providers
(Claude Code, Codex, DeepSeek Harness, Qoder, Antigravity CLI) plus preserved
legacy/non-target entries (OpenCode, Pi, Kimi canary, deterministic, mock).
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import shlex
import shutil
import subprocess
from typing import Iterable


@dataclass(frozen=True)
class ProviderDescriptor:
    workflow_id: str
    headless_id: str
    family: str
    label: str
    target_matrix: bool = False
    aliases: tuple[str, ...] = ()
    cli_binaries: tuple[str, ...] = ()
    kanban_protocol: str = "none"
    acp_args: tuple[str, ...] = ()
    herdr_kinds: tuple[str, ...] = ()
    herdr_managed_pane_fallback: bool = False
    tui_launch_args: tuple[str, ...] = ()
    process_markers: tuple[str, ...] = ()
    env_passthrough_keys: tuple[str, ...] = ()
    skill_discovery_dirs: tuple[str, ...] = ()
    token_accounting: str = "combined_includes_cache"
    cost_provider: str = ""
    supports_hooks: bool = False
    hook_namespace: str = ""
    opaque_session_id: bool = True
    preseed_session_id: bool = False
    supports_model_catalog: bool = False
    supports_model_selection: bool = False
    supports_native_resume_kanban: bool = False
    supports_native_resume_terminal: bool = False
    supports_native_resume_workflow: bool = False
    supports_usage_reader_terminal: bool = False
    supports_usage_reader_workflow: bool = False
    supports_background_activity: bool = False
    unknown_submit_error_may_execute: bool = False
    headless_cmd_env: str = ""


PROVIDERS: tuple[ProviderDescriptor, ...] = (
    ProviderDescriptor(
        workflow_id="claude-code",
        headless_id="claude-headless",
        family="claude",
        label="Claude Code",
        target_matrix=True,
        aliases=(
            "claude",
            "claude-code",
            "claude-headless",
            "claude-code-headless",
            "claude_headless",
            "claude-sdk",
        ),
        cli_binaries=("claude",),
        kanban_protocol="claude_agent_sdk",
        herdr_kinds=("claude",),
        process_markers=("claude",),
        env_passthrough_keys=(
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_MODEL",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CONFIG_DIR",
            "ZF_CPA_CLAUDE_URL",
        ),
        skill_discovery_dirs=(".claude/skills",),
        token_accounting="fresh_plus_cache",
        cost_provider="anthropic",
        supports_hooks=True,
        hook_namespace="claude.hook",
        opaque_session_id=False,
        preseed_session_id=True,
        supports_model_catalog=False,
        supports_model_selection=True,
        supports_native_resume_kanban=True,
        supports_native_resume_terminal=True,
        supports_native_resume_workflow=True,
        supports_usage_reader_terminal=True,
        supports_usage_reader_workflow=True,
        headless_cmd_env="ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD",
    ),
    ProviderDescriptor(
        workflow_id="codex",
        headless_id="codex-headless",
        family="codex",
        label="Codex",
        target_matrix=True,
        aliases=(
            "codex",
            "codex-headless",
            "codex-app-server",
            "codex_headless",
            "codex-cli",
        ),
        cli_binaries=("codex",),
        kanban_protocol="codex_app_server",
        herdr_kinds=("codex",),
        process_markers=("codex",),
        env_passthrough_keys=(
            "OPENAI_API_KEY",
            "OPENAI_BASE_URL",
            "OPENAI_ORG_ID",
            "CODEX_HOME",
            "ZF_CPA_CODEX_URL",
        ),
        skill_discovery_dirs=(".agents/skills",),
        token_accounting="combined_includes_cache",
        cost_provider="openai",
        supports_hooks=True,
        hook_namespace="codex.hook",
        opaque_session_id=False,
        preseed_session_id=False,
        supports_model_catalog=True,
        supports_model_selection=True,
        supports_native_resume_kanban=True,
        supports_native_resume_terminal=True,
        supports_native_resume_workflow=True,
        supports_usage_reader_terminal=True,
        supports_usage_reader_workflow=True,
        headless_cmd_env="ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD",
    ),
    ProviderDescriptor(
        workflow_id="dsh",
        headless_id="dsh-headless",
        family="dsh",
        label="DeepSeek Harness",
        target_matrix=True,
        aliases=(
            "dsh",
            "dsh-headless",
            "dsh-acp",
            "dsh_headless",
            "deepseek",
            "deepseek-harness",
        ),
        cli_binaries=("dsh",),
        kanban_protocol="acp",
        acp_args=("acp",),
        herdr_kinds=("dsh",),
        herdr_managed_pane_fallback=True,
        tui_launch_args=("tui",),
        process_markers=("dsh", "deepseek-harness"),
        env_passthrough_keys=(
            "DEEPSEEK_API_KEY",
            "DEEPSEEK_BASE_URL",
            "DSH_HOME",
            "DSH_PROFILE",
            "DSH_CONFIG_DIR",
        ),
        skill_discovery_dirs=(".dsh/skills", ".agents/skills"),
        token_accounting="combined_includes_cache",
        cost_provider="deepseek",
        supports_hooks=True,
        hook_namespace="provider.hook",
        opaque_session_id=True,
        preseed_session_id=False,
        supports_model_catalog=False,
        supports_model_selection=True,
        supports_native_resume_kanban=True,
        supports_native_resume_terminal=False,
        supports_native_resume_workflow=True,
        supports_usage_reader_terminal=False,
        supports_usage_reader_workflow=False,
        unknown_submit_error_may_execute=True,
        headless_cmd_env="ZF_KANBAN_AGENT_DSH_HEADLESS_CMD",
    ),
    ProviderDescriptor(
        workflow_id="qoder",
        headless_id="qoder-headless",
        family="qoder",
        label="Qoder",
        target_matrix=True,
        aliases=(
            "qoder",
            "qodercli",
            "qoder-headless",
            "qoder-acp",
            "qoder_headless",
        ),
        cli_binaries=("qoder", "qodercli"),
        kanban_protocol="acp",
        acp_args=("--acp",),
        herdr_kinds=("qoder",),
        herdr_managed_pane_fallback=True,
        tui_launch_args=(),
        process_markers=("qoder", "qodercli"),
        env_passthrough_keys=(
            "QODER_API_KEY",
            "QODER_BASE_URL",
            "QODER_HOME",
            "QODER_CONFIG_DIR",
        ),
        skill_discovery_dirs=(".qoder/skills", ".agents/skills"),
        token_accounting="combined_includes_cache",
        cost_provider="qoder",
        supports_hooks=True,
        hook_namespace="provider.hook",
        opaque_session_id=True,
        preseed_session_id=False,
        supports_model_catalog=False,
        supports_model_selection=True,
        supports_native_resume_kanban=True,
        supports_native_resume_terminal=False,
        supports_native_resume_workflow=True,
        supports_usage_reader_terminal=False,
        supports_usage_reader_workflow=False,
        headless_cmd_env="ZF_KANBAN_AGENT_QODER_HEADLESS_CMD",
    ),
    ProviderDescriptor(
        workflow_id="antigravity",
        headless_id="antigravity-headless",
        family="antigravity",
        label="Antigravity CLI",
        target_matrix=True,
        aliases=(
            "antigravity",
            "antigravity-headless",
            "antigravity-acp",
            "antigravity_headless",
            "agy",
            "agy-acp",
            "agy-headless",
        ),
        cli_binaries=("agy",),
        kanban_protocol="acp",
        acp_args=("acp",),
        herdr_kinds=("agy", "antigravity"),
        herdr_managed_pane_fallback=True,
        tui_launch_args=(),
        process_markers=("agy", "antigravity"),
        env_passthrough_keys=(
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            "ANTIGRAVITY_HOME",
            "AGY_HOME",
        ),
        skill_discovery_dirs=(".agy/skills", ".agents/skills"),
        token_accounting="combined_includes_cache",
        cost_provider="google",
        supports_hooks=False,
        hook_namespace="provider.hook",
        opaque_session_id=True,
        preseed_session_id=False,
        supports_model_catalog=False,
        supports_model_selection=True,
        supports_native_resume_kanban=True,
        supports_native_resume_terminal=True,
        supports_native_resume_workflow=True,
        supports_usage_reader_terminal=False,
        supports_usage_reader_workflow=False,
        supports_background_activity=True,
        headless_cmd_env="ZF_KANBAN_AGENT_ANTIGRAVITY_HEADLESS_CMD",
    ),
    # Preserved non-target / legacy providers (readable & backward-compatible)
    ProviderDescriptor(
        workflow_id="opencode",
        headless_id="",
        family="opencode",
        label="OpenCode",
        target_matrix=False,
        aliases=("opencode",),
        cli_binaries=("opencode",),
        herdr_kinds=("opencode",),
        process_markers=("opencode",),
        token_accounting="combined_includes_cache",
        opaque_session_id=True,
    ),
    ProviderDescriptor(
        workflow_id="pi",
        headless_id="",
        family="pi",
        label="Pi",
        target_matrix=False,
        aliases=("pi",),
        cli_binaries=("pi",),
        herdr_kinds=("pi",),
        process_markers=("pi",),
        token_accounting="combined_includes_cache",
        opaque_session_id=True,
    ),
    ProviderDescriptor(
        workflow_id="",
        headless_id="kimi-headless-canary",
        family="kimi",
        label="Kimi Canary",
        target_matrix=False,
        aliases=("kimi-headless-canary",),
        cli_binaries=("kimi",),
        kanban_protocol="stream_json_canary",
        process_markers=("kimi",),
        token_accounting="combined_includes_cache",
        opaque_session_id=True,
        headless_cmd_env="ZF_KANBAN_AGENT_KIMI_HEADLESS_CMD",
    ),
    ProviderDescriptor(
        workflow_id="mock",
        headless_id="deterministic",
        family="mock",
        label="Mock / Deterministic",
        target_matrix=False,
        aliases=("mock", "python", "deterministic"),
        kanban_protocol="builtin",
        token_accounting="combined_includes_cache",
        opaque_session_id=True,
    ),
)


_BY_TOKEN: dict[str, ProviderDescriptor] = {}
for _desc in PROVIDERS:
    for _tok in (_desc.workflow_id, _desc.headless_id, _desc.family, *_desc.aliases):
        if _tok:
            _BY_TOKEN.setdefault(_tok.strip().lower(), _desc)

_VERSION_TOKEN_RE = re.compile(r"\bv?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?)\b")


def target_provider_descriptors() -> tuple[ProviderDescriptor, ...]:
    """Return the five ZF-SPEC-007 target Coding CLI provider descriptors."""
    return tuple(desc for desc in PROVIDERS if desc.target_matrix)


def get_provider_descriptor(value: object) -> ProviderDescriptor | None:
    token = str(value or "").strip().lower()
    if not token:
        return None
    return _BY_TOKEN.get(token)


def canonical_workflow_backend(value: object) -> str:
    token = str(value or "").strip().lower()
    if not token:
        return ""
    if token in {"python", "mock", "deterministic"}:
        return token
    desc = _BY_TOKEN.get(token)
    if desc is None:
        return token
    # Preserve explicit headless identifiers when callers pass them directly.
    if token == desc.headless_id or token.endswith(
        ("-headless", "_headless", "-app-server", "-acp")
    ):
        return desc.headless_id or token
    return desc.workflow_id or token


def canonical_headless_backend_id(value: object) -> str:
    token = str(value or "").strip().lower()
    if not token:
        return ""
    if token == "deterministic":
        return "deterministic"
    desc = _BY_TOKEN.get(token)
    if desc is None:
        return ""
    return desc.headless_id


def provider_family(value: object) -> str:
    token = str(value or "").strip().lower()
    if token == "deterministic":
        return "deterministic"
    if token in {"mock", "python"}:
        return "mock"
    desc = _BY_TOKEN.get(token)
    if desc is None:
        return token or "unknown"
    return desc.family


def target_workflow_backends() -> tuple[str, ...]:
    return tuple(d.workflow_id for d in PROVIDERS if d.target_matrix and d.workflow_id)


def target_headless_backends() -> tuple[str, ...]:
    return tuple(d.headless_id for d in PROVIDERS if d.target_matrix and d.headless_id)


def target_provider_families() -> tuple[str, ...]:
    return tuple(d.family for d in PROVIDERS if d.target_matrix)


def all_provider_env_passthrough_keys() -> tuple[str, ...]:
    keys: list[str] = []
    seen: set[str] = set()
    for desc in PROVIDERS:
        for key in desc.env_passthrough_keys:
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return tuple(keys)


def all_provider_process_markers() -> frozenset[str]:
    markers: set[str] = set()
    for desc in PROVIDERS:
        for marker in desc.process_markers:
            markers.add(marker.lower())
    return frozenset(markers)


def process_markers_for_backend(backend: object) -> tuple[str, ...]:
    desc = get_provider_descriptor(backend)
    if desc is None:
        token = str(backend or "").strip().lower()
        return (token,) if token else ()
    return desc.process_markers or (desc.workflow_id,)


def resolve_cli_binary(
    descriptor: ProviderDescriptor | str,
    *,
    env_override: str = "",
) -> str | None:
    desc = (
        get_provider_descriptor(descriptor)
        if isinstance(descriptor, str)
        else descriptor
    )
    if desc is None:
        return None
    override = env_override.strip() or (
        os.environ.get(desc.headless_cmd_env, "").strip()
        if desc.headless_cmd_env
        else ""
    )
    if override:
        parts = shlex.split(override)
        if parts:
            found = shutil.which(parts[0])
            if found:
                return found
            if os.path.isfile(parts[0]) and os.access(parts[0], os.X_OK):
                return parts[0]
            return None
    for binary in desc.cli_binaries:
        found = shutil.which(binary)
        if found:
            return found
    return None


def probe_cli_version(binary: str, *, timeout: float = 3.0) -> str:
    if not binary:
        return ""
    try:
        completed = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    output = f"{completed.stdout}\n{completed.stderr}".strip()
    match = _VERSION_TOKEN_RE.search(output)
    return match.group(1) if match else (output.splitlines()[0][:64] if output else "")


def normalize_terminal_provider_list(values: Iterable[object]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in values:
        desc = get_provider_descriptor(item)
        if desc is None or not desc.workflow_id or not desc.herdr_kinds:
            continue
        if desc.workflow_id not in seen:
            seen.add(desc.workflow_id)
            out.append(desc.workflow_id)
    return out


__all__ = [
    "PROVIDERS",
    "ProviderDescriptor",
    "all_provider_env_passthrough_keys",
    "all_provider_process_markers",
    "canonical_headless_backend_id",
    "canonical_workflow_backend",
    "get_provider_descriptor",
    "normalize_terminal_provider_list",
    "probe_cli_version",
    "provider_family",
    "process_markers_for_backend",
    "resolve_cli_binary",
    "target_headless_backends",
    "target_provider_descriptors",
    "target_provider_families",
    "target_workflow_backends",
]
