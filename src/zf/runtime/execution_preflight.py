"""Readiness for explicitly selected execution environments. Never run project commands here."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Collection
from pathlib import Path
from typing import Any

from zf.runtime.verification_commands import verification_command_required_for_stage


def _blocker(phase: str, detail: str) -> dict[str, Any]:
    return {
        "severity": "STOP", "kind": f"execution_environment_{phase}",
        "title": f"Execution dependency unavailable ({phase})", "message": detail,
        "fix_it": "Provision the declared tools in the indicated environment and repeat preflight.",
        "safe_auto_fix": False,
    }


def environment_blockers(config, *, project_root: Path | None = None, check_tools: bool = False) -> list[dict[str, Any]]:
    """Preview checks paths, protected scripts and local images. Only submission runs probes."""
    runtime = config.runtime
    policy = runtime.execution_preflight
    blockers = []
    for phase in ("development", "integration"):
        missing = [name for name in getattr(policy, phase) if not shutil.which(name)]
        if missing:
            blockers.append(_blocker(phase, f"{phase} PATH is missing: " + ", ".join(missing)))
    host = runtime.host_verification
    if host.browser_commands:
        from zf.runtime.browser_checker import validate_browser_checker

        try:
            if project_root is None:
                raise ValueError("Browser checker preflight requires the selected project root")
            for command in host.browser_commands:
                validate_browser_checker(host, project_root, command)
            if check_tools and not blockers:
                from zf.runtime.browser_container import probe_browser_container
                probe_browser_container(host)
        except ValueError as exc:
            blockers.append({
                **_blocker("browser", str(exc)),
                "fix_it": "Review the pinned checker and image. Keep the Chromium sandbox enabled.",
            })
            return blockers
    if not (policy.verification or policy.container_commands):
        return blockers
    image = host.image
    if check_tools and policy.verification:
        # Never mount the checkout or run its scripts. Pass validated names as positional arguments.
        argv = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=32",
                "--memory=128m", "--cpus=1", "--user", f"{os.getuid()}:{os.getgid()}",
                "--entrypoint", "/bin/sh", image, "-c",
                'for name do command -v "$name" >/dev/null || exit 1; done', "zf-preflight",
                *policy.verification]
        detail = "check the pinned image and verification tools: " + ", ".join(policy.verification)
    else:
        argv = ["docker", "image", "inspect", "--format={{.Id}}", "--", image]
        detail = "the pinned verification image must already be available locally"
    try:
        probe = subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=15, check=False)
        if probe.returncode:
            blockers.append(_blocker("verification", detail))
    except (OSError, subprocess.TimeoutExpired):
        blockers.append(_blocker("verification", "Docker unavailable or timed out. " + detail))
    return blockers


def reader_container_coverage(
    commands: list[dict], *, container_commands: Collection[str], host_commands: Collection[str],
    verification_owner: str = "candidate_verify", task_id: str = "",
) -> tuple[list[dict], list[dict]]:
    """A container-only check requires receipts for this Reader's entire command set."""
    required = [cmd for cmd in commands if verification_command_required_for_stage(
        cmd, verification_owner=verification_owner, task_id=task_id,
    )]
    routed = [cmd for cmd in required if cmd.get("command") in container_commands]
    missing = [cmd for cmd in required if cmd.get("command") not in host_commands]
    return routed, missing


def reader_execution_route(config, contract: dict, payload: dict, *, candidate: bool) -> list[str]:
    """Select the existing quiescent host handoff only for a fully authorized frozen command set."""
    runtime = getattr(config, "runtime", None)
    policy = getattr(runtime, "execution_preflight", None)
    host = getattr(runtime, "host_verification", None)
    if not policy or not policy.container_commands or not host or not host.enabled:
        return []
    owner = "candidate_verify" if candidate else str(contract.get("verification_owner") or "task_verify")
    routed, missing = reader_container_coverage(
        contract.get("verification_commands") or [], container_commands=policy.container_commands,
        host_commands=host.commands, verification_owner=owner, task_id=str(payload.get("task_id") or ""),
    )
    if not routed or missing:
        return []
    lines = [
        "## Execution environment",
        f"Container-only checks: {', '.join(cmd['command_id'] for cmd in routed)}. "
        "Use the pinned host verification container. "
        "Do not launch these commands in the provider sandbox, start Docker, or change permissions.",
        "Consume all mandatory inputs and check the exact target. Independently evaluate any bound "
        "execution receipts, output and required media before deciding. Report real findings normally.",
    ]
    if payload.get("candidate_host_evidence_ref") or payload.get("task_handoff_ref"):
        lines.append("Read the current host evidence and handoff before determining which checks remain.")
    lines.append(
        "If a mandatory container-only check lacks bound evidence, the local execution cannot complete. "
        "State the missing command IDs and container requirement, use execution_status=failed, "
        "verdict=abstained, failure_class=verifier_execution_failure to hand off to Run Manager. "
        "This releases the worktree for controlled execution. Never infer a product verdict from the handoff."
    )
    return lines
