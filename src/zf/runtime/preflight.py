"""Pre-flight dispatch-readiness checks (doc 78 W4).

Run BEFORE a real harness launch to catch the bug classes that silently brick
an entire long-horizon run — the kind that cost ~45min/round to discover live:

- **dispatch-prompt signature drift** (0f7d623): a dispatch site passed
  ``prompt_kind="fanout_child"`` that ``build_task_prompt`` did not accept →
  TypeError at every fanout dispatch → scan never produced a task_map and the
  whole run stalled at 0 dispatched. A pre-launch call reproduces the TypeError
  in milliseconds.
- **broken dispatch-chain imports**: an import error anywhere in the dispatch
  chain bricks every dispatch.
- **unknown role backend**: a typo'd backend fails only when the role is first
  spawned, mid-run.

Pure checks (config in → results out) so they stay unit-testable; the CLI
wrapper (`zf preflight`) is thin. This is a STATIC readiness preflight; a full
mock-backend pipeline e2e (dispatch→aggregate→transition) is a future extension.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

from zf.core.config.backend_identity import canonical_backend_id

# prompt_kinds actually passed by dispatch sites (orchestrator.py 2834/3329/4272
# + normal dispatch). The signature must accept all of them.
_DISPATCH_PROMPT_KINDS = ("task", "fanout_child", "fanout_synth")

_DISPATCH_CHAIN_MODULES = (
    "zf.runtime.injection",
    "zf.runtime.orchestrator",
    "zf.runtime.candidate_rework",
    "zf.runtime.writer_fanout_admission",
    "zf.runtime.rework_triage",
    "zf.runtime.wake_patterns",
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str = ""


def run_preflight_checks(
    config,
    *,
    check_provider_auth: bool = False,
    check_environment_readiness: bool = False,
) -> list[CheckResult]:
    """Run dispatch checks and, when requested, local provider/host readiness."""

    results = [
        _check_dispatch_prompt_signature(),
        _check_dispatch_chain_imports(),
        _check_role_backends(config),
        _check_provider_session_configs(config),
    ]
    if check_provider_auth:
        results.append(_check_provider_auth_readiness(config))
    if check_environment_readiness:
        results.extend(run_environment_advisory_checks(config))
    return results


def run_environment_advisory_checks(config) -> list[CheckResult]:
    """Fast, non-fatal host readiness probes (models, herdr, reader OS sandbox)."""
    return [
        _check_codex_model_readiness(config),
        _check_web_terminal_herdr(config),
        _check_reader_sandbox_capability(config),
    ]


def preflight_ok(results: list[CheckResult]) -> bool:
    return all(r.ok for r in results)


def _check_dispatch_prompt_signature() -> CheckResult:
    name = "dispatch_prompt_signature"
    try:
        from zf.runtime.injection import build_task_prompt
    except Exception as exc:  # import failure surfaces as its own line below
        return CheckResult(name, False, f"cannot import build_task_prompt: {exc}")
    probe = Path("/tmp/zf-preflight/role/briefings/probe.md")
    for kind in _DISPATCH_PROMPT_KINDS:
        try:
            out = build_task_prompt("preflight-role", probe, prompt_kind=kind)
        except TypeError as exc:
            return CheckResult(name, False, f"signature drift on prompt_kind={kind!r}: {exc}")
        except Exception as exc:
            return CheckResult(name, False, f"{type(exc).__name__} on prompt_kind={kind!r}: {exc}")
        if not isinstance(out, str) or not out.strip():
            return CheckResult(name, False, f"empty prompt for prompt_kind={kind!r}")
    return CheckResult(name, True, "build_task_prompt accepts " + "/".join(_DISPATCH_PROMPT_KINDS))


def _check_dispatch_chain_imports() -> CheckResult:
    name = "dispatch_chain_imports"
    import importlib

    broken: list[str] = []
    for module in _DISPATCH_CHAIN_MODULES:
        try:
            importlib.import_module(module)
        except Exception as exc:
            broken.append(f"{module}: {type(exc).__name__}: {exc}")
    if broken:
        return CheckResult(name, False, "; ".join(broken))
    return CheckResult(name, True, f"{len(_DISPATCH_CHAIN_MODULES)} dispatch modules import cleanly")


def _check_role_backends(config) -> CheckResult:
    name = "role_backends_known"
    try:
        from zf.runtime.backend import get_adapter
    except Exception as exc:
        return CheckResult(name, False, f"cannot import backend adapter registry: {exc}")
    bad: set[str] = set()
    roles = list(getattr(config, "roles", []) or [])
    for role in roles:
        candidates = [getattr(role, "backend", "") or "", *(getattr(role, "backends", []) or [])]
        for backend in candidates:
            backend = canonical_backend_id(backend)
            if not backend:
                continue
            try:
                get_adapter(backend)
            except Exception:
                bad.add(f"{getattr(role, 'name', '?')}:{backend}")
    if bad:
        return CheckResult(name, False, "unknown backend(s): " + ", ".join(sorted(bad)))
    return CheckResult(name, True, f"all backends resolvable across {len(roles)} roles")


def _check_provider_session_configs(config) -> CheckResult:
    name = "provider_session_configs"
    try:
        from zf.runtime.backend import (
            get_adapter,
            validate_provider_session_config,
        )
    except Exception as exc:
        return CheckResult(
            name,
            False,
            f"cannot import provider session validator: {exc}",
        )
    failures: list[str] = []
    roles = list(getattr(config, "roles", []) or [])
    for role in roles:
        try:
            validate_provider_session_config(role)
            if (
                getattr(getattr(role, "lifecycle", None), "mode", "eager")
                == "on_demand"
                and not get_adapter(role.backend).capabilities.native_resume
            ):
                raise ValueError(
                    f"role {role.name!r} backend={role.backend!r} cannot use "
                    "lifecycle.mode=on_demand without native session resume"
                )
        except ValueError as exc:
            failures.append(str(exc))
    if failures:
        return CheckResult(name, False, "; ".join(failures))
    configured = sum(
        1 for role in roles if getattr(role, "provider_session", None) is not None
    )
    return CheckResult(
        name,
        True,
        f"{configured} explicit provider session config(s) supported",
    )


def _check_provider_auth_readiness(config) -> CheckResult:
    """Probe local CLI authentication without starting a model turn."""

    name = "provider_auth_readiness"
    backends = sorted(_configured_provider_backends(config))
    real_backends = [
        backend for backend in backends
        if backend not in {"", "mock", "python", "deterministic"}
    ]
    if not real_backends:
        return CheckResult(name, True, "no real provider backend configured")

    failures: list[str] = []
    ready: list[str] = []
    for backend in real_backends:
        ok, detail = _probe_provider_auth(backend)
        if ok:
            ready.append(backend)
        else:
            failures.append(f"{backend}: {detail}")
    if failures:
        return CheckResult(name, False, "; ".join(failures))
    return CheckResult(name, True, "ready: " + ", ".join(ready))


def _configured_provider_backends(config) -> set[str]:
    backends: set[str] = set()

    def add(value: object) -> None:
        if value:
            backends.add(canonical_backend_id(value))

    for role in list(getattr(config, "roles", []) or []):
        values = [
            getattr(role, "backend", "") or "",
            *(getattr(role, "backends", []) or []),
        ]
        for value in values:
            add(value)

    runtime = getattr(config, "runtime", None)
    run_manager = getattr(runtime, "run_manager", None)
    add(getattr(run_manager, "backend", "") if run_manager is not None else "")
    reflect = getattr(run_manager, "reflect", None)
    add(getattr(reflect, "backend", "") if reflect is not None else "")
    source_repair = getattr(run_manager, "source_repair", None)
    add(getattr(source_repair, "backend", "") if source_repair is not None else "")

    resident = getattr(runtime, "autoresearch_resident", None)
    add(getattr(resident, "self_repair_backend", "") if resident is not None else "")
    autoresearch = getattr(config, "autoresearch", None)
    trigger_policy = getattr(autoresearch, "trigger_policy", None)
    add(
        getattr(trigger_policy, "self_repair_backend", "")
        if trigger_policy is not None else ""
    )
    return backends


def _probe_provider_auth(backend: str) -> tuple[bool, str]:
    from zf.core.config.provider_registry import get_provider_descriptor, resolve_cli_binary

    backend = canonical_backend_id(backend)
    desc = get_provider_descriptor(backend)
    probe_backend = desc.workflow_id if (desc is not None and desc.workflow_id) else backend
    commands = {
        "claude-code": (["claude", "auth", "status"], "`claude /login`"),
        "codex": (["codex", "login", "status"], "`codex login`"),
    }
    command_and_hint = commands.get(probe_backend)
    if command_and_hint is None:
        if desc is not None and desc.target_matrix:
            binary = resolve_cli_binary(desc)
            if not binary:
                bins = ", ".join(desc.cli_binaries) or probe_backend
                return False, f"command missing: {bins}"
            for key in desc.env_passthrough_keys:
                if key.endswith(("_API_KEY", "_AUTH_TOKEN")) and str(os.environ.get(key) or "").strip():
                    return True, f"API credential configured via {key}"
            try:
                ver = subprocess.run(
                    [binary, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"CLI probe failed for {binary}: {exc}"
            if ver.returncode == 0:
                return True, f"CLI ready ({Path(binary).name})"
            return False, f"{Path(binary).name} probe exited {ver.returncode}"
        return False, "no bounded auth probe is registered"
    command, login_hint = command_and_hint
    if shutil.which(command[0]) is None:
        return False, f"command missing: {command[0]!r}"
    from zf.integrations.controller.cpa_client import KEY_FILE, URL_VARIABLE, WRAPPER_BIN, read_key

    url_var = URL_VARIABLE.get(command[0], "")
    if (url_var and os.environ.get(url_var)
            and shutil.which(command[0]) == str(WRAPPER_BIN / command[0])):
        if os.environ.get('ZF_CPA_MODEL_GUARD') == '1':
            return True, 'Workspace CPA model guard configured'
        try:
            read_key(KEY_FILE)
        except (OSError, ValueError):
            return False, "Workspace CPA inference credential unavailable"
        return True, "Workspace CPA inference credential configured"
    if probe_backend == "claude-code" and any(
        str(os.environ.get(name) or "").strip()
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
    ):
        return True, "API credential configured via environment"
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"auth status timed out; authenticate with {login_hint}"
    except OSError as exc:
        return False, f"auth status failed: {exc}"

    output = "\n".join(
        part.strip() for part in (result.stdout, result.stderr) if part.strip()
    )
    if probe_backend == "claude-code":
        logged_in = False
        payload: dict[str, object] = {}
        if result.stdout.strip():
            try:
                parsed = json.loads(result.stdout)
            except (TypeError, ValueError):
                parsed = {}
            payload = parsed if isinstance(parsed, dict) else {}
            logged_in = bool(payload.get("loggedIn"))
        if result.returncode == 0 and logged_in:
            return True, "authenticated"
        if payload:
            auth_method = str(payload.get("authMethod") or "none")
            api_provider = str(payload.get("apiProvider") or "unknown")
            return False, (
                "not authenticated "
                f"(authMethod={auth_method}, apiProvider={api_provider}); "
                f"authenticate with {login_hint}"
            )
    elif result.returncode == 0 and "logged in" in output.lower():
        return True, "authenticated"

    # Codex app-server can use a configured model-provider credential command
    # (for example a local CPA client key) without an OAuth login session. The
    # channel adapter dispatches through that same app-server path, so treating
    # `codex login status` as the only readiness signal blocks a provider that
    # is demonstrably usable by the configured runtime. Keep the OAuth probe
    # first, then validate the configured credential command without exposing
    # its output.
    if probe_backend == "codex":
        configured_ok, configured_detail = _probe_codex_model_provider_auth()
        if configured_ok:
            return True, configured_detail
    detail = output.splitlines()[0] if output else "not authenticated"
    return False, f"{detail}; authenticate with {login_hint}"


def _probe_codex_model_provider_auth() -> tuple[bool, str]:
    """Validate a Codex model-provider auth command, if one is configured."""

    config_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    config_path = config_home / "config.toml"
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        return False, ""
    provider_name = str(raw.get("model_provider") or "").strip()
    providers = raw.get("model_providers")
    provider = providers.get(provider_name) if isinstance(providers, dict) else None
    auth = provider.get("auth") if isinstance(provider, dict) else None
    if not isinstance(auth, dict):
        return False, ""
    command = str(auth.get("command") or "").strip()
    args = auth.get("args")
    if not command or not isinstance(args, list):
        return False, ""
    argv = [command, *(str(item) for item in args)]
    if shutil.which(command) is None:
        return False, ""
    try:
        credential = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, ""
    if credential.returncode != 0 or not (
        str(credential.stdout or "").strip()
        or str(credential.stderr or "").strip()
    ):
        return False, ""
    label = provider_name or "configured"
    return True, f"configured model-provider credentials ({label})"


def probe_provider_auth(backend: str) -> tuple[bool, str]:
    """Public bounded auth probe for isolated runtime admission checks.

    Keep the private implementation name for existing tests and callers that
    patch it, while allowing other runtime modules to reuse the same no-turn
    authentication semantics instead of inventing a second probe.
    """

    return _probe_provider_auth(backend)


def _check_codex_model_readiness(config) -> CheckResult:
    """Inspect configured Codex models vs local auth mode (fast static/CLI probe)."""
    name = "codex_model_readiness"
    models: set[str] = set()
    for role in list(getattr(config, "roles", []) or []):
        if canonical_backend_id(getattr(role, "backend", "") or "") == "codex":
            m = str(getattr(role, "model", "") or "").strip()
            if m:
                models.add(m)
    channel = getattr(config, "channel", None)
    ch_model = str(getattr(channel, "codex_model", "") or "").strip() if channel is not None else ""
    if ch_model:
        models.add(ch_model)
    if not models:
        return CheckResult(name, True, "no explicit Codex models configured")
    if shutil.which("codex") is None:
        return CheckResult(name, False, f"codex binary missing on PATH (configured models: {', '.join(sorted(models))})")
    auth_mode = "unknown"
    try:
        proc = subprocess.run(
            ["codex", "login", "status"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = f"{proc.stdout}\n{proc.stderr}".lower()
        if "chatgpt" in out:
            auth_mode = "chatgpt"
        elif "api" in out or "key" in out:
            auth_mode = "api_key"
    except (OSError, subprocess.SubprocessError):
        pass
    restricted = sorted(m for m in models if m.startswith("gpt-6.2"))
    if auth_mode == "chatgpt" and restricted:
        return CheckResult(
            name,
            False,
            (
                f"ChatGPT Codex auth detected with configured model(s) {', '.join(restricted)}; "
                "verify account entitlement or override to an entitled model (e.g. gpt-6.1-sol)"
            ),
        )
    return CheckResult(name, True, f"auth={auth_mode}; configured={', '.join(sorted(models))}")


def _check_web_terminal_herdr(config) -> CheckResult:
    """Probe Herdr availability when runtime.web_terminal is enabled."""
    name = "web_terminal_herdr"
    wt_cfg = getattr(getattr(config, "runtime", None), "web_terminal", None)
    if wt_cfg is None or not bool(getattr(wt_cfg, "enabled", False)):
        return CheckResult(name, True, "web_terminal disabled")
    try:
        from zf.web.terminal_backend_herdr import HerdrTerminalBackend

        herdr_bin = (
            str(os.environ.get("ZF_HERDR_BIN") or "").strip()
            or str(getattr(wt_cfg, "herdr_binary", "herdr") or "herdr").strip()
        )
        min_ver = str(getattr(wt_cfg, "minimum_herdr_version", "0.8.0") or "0.8.0").strip()
        cap = HerdrTerminalBackend(binary=herdr_bin, minimum_version=min_ver).probe()
    except Exception as exc:
        return CheckResult(name, False, f"herdr probe error: {exc}")
    if cap.available:
        return CheckResult(name, True, f"herdr {cap.version or 'ready'} ({cap.binary})")
    return CheckResult(
        name,
        False,
        f"{cap.reason or 'herdr unavailable'}; install pinned herdr >= {min_ver} or set ZF_HERDR_BIN / runtime.web_terminal.herdr_binary",
    )


def _check_reader_sandbox_capability(config) -> CheckResult:
    """Probe host OS read-only sandbox support (bwrap) against configured reader_sandbox."""
    name = "reader_sandbox_capability"
    workdirs_cfg = getattr(getattr(config, "runtime", None), "workdirs", None)
    mode = str(getattr(workdirs_cfg, "reader_sandbox", "hook") or "hook").strip().lower()
    has_codex_reader = any(
        canonical_backend_id(getattr(role, "backend", "") or "") == "codex"
        and str(getattr(role, "role_kind", "") or "").strip().lower() == "reader"
        for role in list(getattr(config, "roles", []) or [])
    )
    if mode != "provider_readonly" or not has_codex_reader:
        return CheckResult(name, True, f"reader_sandbox={mode}")
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return CheckResult(
            name,
            False,
            "reader_sandbox=provider_readonly requested for Codex readers, but 'bwrap' is missing; use reader_sandbox=hook or container_ro",
        )
    try:
        probe = subprocess.run(
            [bwrap, "--ro-bind", "/", "/", "--", "/bin/true"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(name, False, f"bwrap probe failed ({exc}); use reader_sandbox=hook or container_ro")
    if probe.returncode != 0:
        err = (probe.stderr or probe.stdout or "").strip().splitlines()
        hint = err[0] if err else f"exit {probe.returncode}"
        return CheckResult(
            name,
            False,
            f"host kernel/container blocks bwrap ({hint}); Codex provider_readonly will fail closed — switch to reader_sandbox=hook or container_ro",
        )
    return CheckResult(name, True, f"reader_sandbox=provider_readonly verified via {bwrap}")
