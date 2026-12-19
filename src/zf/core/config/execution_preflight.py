"""Explicit dependencies for local delivery and isolated verification."""

from dataclasses import dataclass, field
import re

from zf.core.config.host_verification import HostVerificationConfig


@dataclass
class ExecutionPreflightConfig:
    development: list[str] = field(default_factory=list)
    integration: list[str] = field(default_factory=list)
    verification: list[str] = field(default_factory=list)
    container_commands: list[str] = field(default_factory=list)


def parse_execution_preflight(raw, host: HostVerificationConfig) -> ExecutionPreflightConfig:
    if raw is None:
        return ExecutionPreflightConfig()
    if not isinstance(raw, dict) or set(raw) - set(ExecutionPreflightConfig.__dataclass_fields__):
        raise ValueError("runtime.execution_preflight requires a known policy mapping")
    policy = ExecutionPreflightConfig(**raw)
    for phase in ("development", "integration", "verification"):
        names = getattr(policy, phase)
        if (not isinstance(names, list) or len(names) > 64
                or any(not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,95}", name)
                       for name in names)):
            raise ValueError(f"execution_preflight.{phase} requires up to 64 executable names")
    if not isinstance(policy.container_commands, list) or any(
        not isinstance(command, str) or command not in host.commands for command in policy.container_commands
    ):
        raise ValueError("execution_preflight.container_commands must be exact host_verification commands")
    if (policy.verification or policy.container_commands) and not host.enabled:
        raise ValueError("isolated execution preflight requires enabled host_verification")
    return policy
