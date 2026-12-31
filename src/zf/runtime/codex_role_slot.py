"""State and cross-process writer ownership for one Codex app-server role."""

from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from zf.core.config.schema import RoleConfig
from zf.core.state.role_sessions import RoleSessionRegistry


class TakeoverLeaseError(RuntimeError):
    """Raised when a role cannot safely grant exclusive write access."""


@dataclass
class CodexRoleSlot:
    role: RoleConfig
    cwd: Path
    thread_id: str = ""
    active_turn_id: str = ""
    active_task_id: str | None = None
    active_correlation_id: str | None = None
    active_attempt_id: str = ""
    active_dispatch_id: str = ""
    active_operation_id: str = ""
    active_lease_id: str = ""
    active_run_id: str = ""
    role_env: dict[str, str] = field(default_factory=dict)
    last_usage_total_tokens: int = -1
    writer: ExitStack | None = None
    write_owner: str = "kernel"
    lease_generation: int = 0
    extra_skill_roots: tuple[Path, ...] = field(default_factory=tuple)
    alive: bool = False
    log_lines: deque[str] = field(default_factory=lambda: deque(maxlen=500))

    def release_writer(self) -> None:
        if self.writer is not None:
            self.writer.close()
            self.writer = None

    @contextmanager
    def claim_writer(self, registry: RoleSessionRegistry) -> Iterator[None]:
        """Keep the role lock through the turn, including a local handoff to a human."""
        instance_id = self.role.instance_id
        with ExitStack() as pending:
            if self.writer is None:
                try:
                    pending.enter_context(registry.writer_lock(instance_id))
                except TimeoutError as exc:
                    raise TakeoverLeaseError(f"role {instance_id!r} already has a writer") from exc
            self.require_kernel_writer(registry)
            yield
            if self.writer is None:
                self.writer = pending.pop_all()

    def require_kernel_writer(self, registry: RoleSessionRegistry) -> None:
        """Check both process-local and Web-issued leases before dispatch or steering."""
        instance_id = self.role.instance_id
        if self.write_owner != "kernel":
            raise TakeoverLeaseError(
                f"role {instance_id!r} is locked by {self.write_owner!r} "
                f"(lease_generation={self.lease_generation}); automatic dispatch refused"
            )
        try:
            with registry._locked():
                registry._load()
                lease = registry._meta.get(instance_id, {}).get("takeover_lease") or {}
                owner = lease.get("write_owner", "kernel")
        except Exception as exc:
            raise TakeoverLeaseError(f"cannot verify takeover for role {instance_id!r}") from exc
        if owner != "kernel":
            raise TakeoverLeaseError(
                f"role {instance_id!r} is locked in registry by {owner!r} "
                f"(lease_generation={lease.get('lease_generation')}); automatic dispatch refused"
            )
