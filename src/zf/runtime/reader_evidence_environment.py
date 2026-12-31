"""Bind private outputs and the approved browser to independent verification and opted-in preflights."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.runtime import browser_runner


def is_evidence_reader(role: RoleConfig) -> bool:
    """Use the compiled role protocol, independent of the lane name or language."""
    return role.role_kind == "reader" and bool(
        {"verify.child.completed", "flow.discovery.child.completed"}.intersection(role.publishes)
    )


def _impl_preflight(role: RoleConfig, config: ZfConfig | None) -> bool:
    policy = getattr(getattr(config, "runtime", None), "reader_browser", None)
    return bool(policy and policy.enabled and getattr(policy, "impl_preflight", False)
                and role.role_kind == "writer" and "impl" in role.stages)


def bind_reader_environment(
    role: RoleConfig, config: ZfConfig | None, project_root: Path, cwd: Path,
    env_prefix: list[str], argv: list[str],
) -> None:
    """Allocate outputs only on physical launch, never when planning or replaying."""
    preflight = _impl_preflight(role, config)
    if not preflight and not is_evidence_reader(role) and not browser_runner.browser_environment(role.instance_id):
        return
    parent = Path(tempfile.gettempdir()).resolve()
    if parent.is_relative_to(project_root.resolve()) or parent.is_relative_to(cwd):
        raise ValueError("Reader evidence requires a temporary directory outside the project and worktree")
    output = Path(tempfile.mkdtemp(prefix="zf-impl-" if preflight else "zf-reader-", dir=parent))
    try:
        output.chmod(0o700)
        browser_env = browser_runner.reader_browser_environment(role.instance_id, output, config)
        bound = dict(pair.split("=", 1) for pair in browser_env)
        bound["ZF_EVIDENCE_DIR"] = str(output)
        if runner := bound.get("AGENT_BROWSER_BIN"):
            directory = str(Path(runner).parent)
            if os.pathsep in directory:
                raise ValueError("Reader browser directory cannot contain a PATH separator")
            bound["PATH"] = os.pathsep.join((directory, os.environ.get("PATH") or os.defpath))
        env_prefix.extend(f"{key}={value}" for key, value in bound.items())
        if role.backend == "codex" and role.transport == "tmux":
            # Set the actual command shell as well as the provider process.
            # A login shell could otherwise put a host browser ahead of the pin.
            flags = ["-c", "allow_login_shell=false"] if runner else []
            for key, value in bound.items():
                flags.extend(["-c", f"shell_environment_policy.set.{key}={json.dumps(value, ensure_ascii=False)}"])
            argv[1:1] = flags
    except Exception:
        output.rmdir()
        raise


_BROWSER_CONTRACT = (
    "For browser tests use $AGENT_BROWSER_BIN (agent-browser on PATH) and inherit the environment. "
    "The isolated launcher supports a subset of native --help. Use --session NAME [--json] "
    "[--init-script FILE.js] open http://127.0.0.1:PORT/path, then eval or get text body with the "
    "same session. Use a fresh session per trial and close it in finally. For first-frame timing, "
    "install the observer via --init-script before navigation and use the page clock. "
    "Do not use CDP, connect, --no-auto-connect, --args, launch overrides or sandbox opt-outs."
)


_STARTUP_CONTRACT = (
    "For a managed service, exercise the Plan's exact start and health commands from a cold start "
    "before navigation, then clean up the owned process. An internal test launcher alone cannot prove readiness."
)


def browser_plan_guidance(config: ZfConfig | None) -> list[str]:
    policy = getattr(getattr(config, "runtime", None), "reader_browser", None)
    if not policy or not policy.enabled:
        return []
    lines = ["If planning browser checks, bind the helper to the approved runner. " + _BROWSER_CONTRACT]
    if getattr(policy, "impl_preflight", False):
        lines.append(
            "For a new browser helper, assign a separate impl_self_check smoke command exercising its "
            "actual browser path before handoff. Keep frozen candidate_verify checks mandatory, with "
            "independent inputs, outputs and measurements. Do not reuse smoke results for acceptance. " + _STARTUP_CONTRACT
        )
    return lines


def implementation_browser_guidance(role: RoleConfig, config: ZfConfig | None) -> list[str]:
    if not _impl_preflight(role, config):
        return []
    return [
        _BROWSER_CONTRACT,
        _STARTUP_CONTRACT,
        "Before handing off a browser helper, smoke-test its real navigation and observation path "
        "with this runner. Use your private $ZF_EVIDENCE_DIR for outputs. Fix incompatible options "
        "within scope. Do not substitute developer measurements for independent candidate evidence.",
    ]


def reader_environment_guidance(role: RoleConfig, config: ZfConfig | None) -> list[str]:
    if not is_evidence_reader(role):
        return []
    lines = [
        "Write verification outputs only to this attempt's fresh $ZF_EVIDENCE_DIR. "
        "Keep the frozen commands unchanged. Report a missing or unwritable directory as blocked.",
        "If a browser check cannot run safely, report the blocker. Never disable the sandbox or pass --no-sandbox.",
    ]
    policy = getattr(getattr(config, "runtime", None), "reader_browser", None)
    if (policy and policy.enabled) or browser_runner.browser_environment(role.instance_id):
        lines.append(_BROWSER_CONTRACT + " Do not switch browsers or change the host.")
    return lines
