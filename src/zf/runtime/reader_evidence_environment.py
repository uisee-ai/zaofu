"""Bind private verification outputs and any approved browser to a Reader process."""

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


def bind_reader_environment(
    role: RoleConfig, config: ZfConfig | None, project_root: Path, cwd: Path,
    env_prefix: list[str], argv: list[str],
) -> None:
    """Allocate outputs only on physical launch, never when planning or replaying."""
    if not is_evidence_reader(role) and not browser_runner.browser_environment(role.instance_id):
        return
    parent = Path(tempfile.gettempdir()).resolve()
    if parent.is_relative_to(project_root.resolve()) or parent.is_relative_to(cwd):
        raise ValueError("Reader evidence requires a temporary directory outside the project and worktree")
    output = Path(tempfile.mkdtemp(prefix="zf-reader-", dir=parent))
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
        lines.append(
            "Use only $AGENT_BROWSER_BIN for browser checks (agent-browser on PATH). "
            "Do not switch browsers, override launch flags or change the host."
        )
    return lines
