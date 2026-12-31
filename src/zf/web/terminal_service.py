"""Project-scoped Web terminal lifecycle service."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import shutil
from threading import Lock
import time
from typing import Sequence
from uuid import uuid4

from zf.core.config.schema import RuntimeWebTerminalConfig
from zf.web.terminal_backend import (
    HerdrProjectRuntime,
    TERMINAL_PROVIDER_KINDS,
    TerminalAgent,
    TerminalBackend,
    TerminalBridgeSpec,
    TerminalCapability,
    TerminalRuntimeError,
    TerminalSessionRecord,
)
from zf.web.terminal_backend_herdr import HerdrTerminalBackend
from zf.web.terminal_registry import TerminalRegistry, TerminalRegistryError
from zf.web.terminal_usage import TerminalUsageBinding, TerminalUsageService
from zf.integrations.controller.terminal_execution import managed_terminal


_BinaryIdentity = tuple[str, int, int, int, int]
_SLOT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_title(raw: str, fallback: str) -> str:
    value = "".join(char for char in raw if char.isprintable()).strip()
    return (value or fallback)[:80]


def _validated_title(raw: str) -> str:
    value = _clean_title(raw, "")
    if not value:
        raise TerminalRuntimeError(
            "invalid_terminal_title",
            "terminal title must contain printable characters",
            status_code=422,
        )
    return value


class TerminalCapabilityCache:
    """Share one in-flight qualification per host binary and version policy."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._result: TerminalCapability | None = None
        self._identity: _BinaryIdentity | None = None
        self._expires = 0.0

    @staticmethod
    def _binary_identity(binary: str) -> _BinaryIdentity | None:
        path = shutil.which(binary)
        if not path:
            return None
        try:
            stat = Path(path).stat()
        except OSError:
            return None
        return (path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns)

    def get(self, binary: str, backend: TerminalBackend, *, refresh: bool) -> TerminalCapability:
        previous = self._result
        with self._lock:
            identity = self._binary_identity(binary)
            if (
                self._result is not None
                and self._identity == identity
                and time.monotonic() < self._expires
                and (not refresh or self._result is not previous)
            ):
                return self._result
            result = backend.probe()
            self._result = result
            self._identity = identity
            # No timer or retry loop. A later request can retry a transient failure.
            self._expires = time.monotonic() + (10 if result.available else 2)
            return result


class TerminalService:
    def __init__(
        self,
        *,
        project_id: str,
        project_root: Path,
        state_dir: Path,
        config: RuntimeWebTerminalConfig,
        allowed_providers: Sequence[str],
        backend: TerminalBackend | None = None,
        usage_service: TerminalUsageService | None = None,
        capability_cache: TerminalCapabilityCache | None = None,
        usage_binding_wait_seconds: float = 2.0,
        zf_config: object | None = None,
    ) -> None:
        self.project_id = project_id
        self.project_root = Path(project_root).resolve(strict=False)
        self.state_dir = Path(state_dir).resolve(strict=False)
        self.config = config
        self.zf_config = zf_config
        self.allowed_providers = tuple(allowed_providers)
        self.registry = TerminalRegistry(
            self.state_dir,
            project_id=project_id,
            project_root=self.project_root,
        )
        self.backend = backend or HerdrTerminalBackend(
            config.herdr_binary,
            minimum_version=config.minimum_herdr_version,
        )
        self.usage = usage_service or TerminalUsageService(state_dir=self.state_dir)
        self.usage_binding_wait_seconds = max(float(usage_binding_wait_seconds), 0.0)
        digest = hashlib.sha256(
            f"{project_id}\0{self.project_root}".encode("utf-8")
        ).hexdigest()[:16]
        self.herdr_session_name = f"zf-{digest}"
        self._capability_cache = capability_cache or TerminalCapabilityCache()

    def _require_enabled(self) -> None:
        if not self.config.enabled:
            raise TerminalRuntimeError(
                "web_terminal_disabled",
                "runtime.web_terminal.enabled is false",
                status_code=409,
            )

    def capability(self, *, refresh: bool = False) -> TerminalCapability:
        if not self.config.enabled:
            return TerminalCapability(
                available=False,
                binary=self.config.herdr_binary,
                reason="runtime.web_terminal.enabled is false",
            )
        return self._capability_cache.get(self.config.herdr_binary, self.backend, refresh=refresh)

    def _require_capability(self) -> TerminalCapability:
        self._require_enabled()
        capability = self.capability()
        if not capability.available:
            raise TerminalRuntimeError(
                "web_terminal_unavailable",
                capability.reason or "Herdr terminal bridge is unavailable",
                status_code=503,
            )
        return capability

    def _records(self, value: dict[str, object]) -> list[dict[str, object]]:
        sessions = value.get("sessions")
        if not isinstance(sessions, list):
            raise TerminalRegistryError("terminal registry sessions must be a list")
        if any(not isinstance(item, dict) for item in sessions):
            raise TerminalRegistryError("terminal registry session must be an object")
        return sessions  # type: ignore[return-value]

    def _runtime(self, value: dict[str, object]) -> dict[str, object]:
        runtime = value.get("runtime")
        if not isinstance(runtime, dict):
            raise TerminalRegistryError("terminal registry runtime must be an object")
        return runtime

    def _provider_availability_list(self) -> list[dict[str, object]]:
        from zf.core.config.provider_registry import get_provider_descriptor, resolve_cli_binary

        rows: list[dict[str, object]] = []
        for provider in self.allowed_providers:
            desc = get_provider_descriptor(provider)
            if desc is None:
                rows.append({
                    "id": provider,
                    "label": provider,
                    "available": False,
                    "reason": f"unknown provider {provider!r}",
                    "launch_mode": "unsupported",
                    "native_resume_supported": False,
                })
                continue
            binary = resolve_cli_binary(desc)
            rows.append({
                "id": provider,
                "label": desc.label,
                "available": bool(binary),
                "reason": "" if binary else f"CLI executable missing ({', '.join(desc.cli_binaries) or provider})",
                "launch_mode": (
                    "managed_pane_fallback"
                    if desc.herdr_managed_pane_fallback
                    else "agent_kind"
                ),
                "native_resume_supported": desc.supports_native_resume_terminal,
            })
        return rows

    def list_sessions(self) -> dict[str, object]:
        if not self.config.enabled:
            return {
                "schema_version": "terminal-sessions.v1",
                "enabled": False,
                "backend": self.config.backend,
                "allowed_providers": list(self.allowed_providers),
                "providers": self._provider_availability_list(),
                "allow_takeover": self.config.allow_takeover,
                "capability": self.capability().projection(),
                "sessions": [],
            }
        value = self.registry.read()
        records = [TerminalSessionRecord.from_mapping(item) for item in self._records(value)]
        records.sort(key=lambda item: (item.created_at, item.session_id))
        from zf.integrations.controller.cpa_client import model_clients
        live = self._live_agents(records)
        records = self._refresh_pending_usage_bindings(records, live)
        return {
            "schema_version": "terminal-sessions.v1",
            "enabled": self.config.enabled,
            "backend": self.config.backend,
            "allowed_providers": list(self.allowed_providers),
            "providers": self._provider_availability_list(),
            "model_clients": model_clients(),
            "allow_takeover": self.config.allow_takeover,
            "capability": self.capability().projection(),
            "sessions": [
                {
                    **self.project_session(record),
                    "agent_status": live[record.session_id].status
                    if record.session_id in live
                    else "",
                }
                for record in records
            ],
        }

    def _live_agents(
        self, records: list[TerminalSessionRecord]
    ) -> dict[str, TerminalAgent]:
        active = [record for record in records if record.state == "active"]
        if not active:
            return {}
        try:
            rows = self.backend.list_agents(
                HerdrProjectRuntime(self.herdr_session_name)
            )
        except TerminalRuntimeError:
            return {}
        by_identity = {
            (agent.terminal_id, agent.name, agent.provider): agent for agent in rows
        }
        live = {}
        for record in active:
            agent = by_identity.get(
                (record.terminal_id, record.agent_name, record.provider_kind)
            )
            if agent:
                live[record.session_id] = agent
        return live

    def _refresh_pending_usage_bindings(
        self,
        records: list[TerminalSessionRecord],
        live: dict[str, TerminalAgent],
    ) -> list[TerminalSessionRecord]:
        updates: dict[str, tuple[TerminalSessionRecord, TerminalUsageBinding, str]] = {}
        for index, record in enumerate(records):
            agent = live.get(record.session_id)
            # Keep the first native identity for this terminal generation, even if
            # its transcript arrives later or the hook subsequently reports /new.
            native_id = record.herdr_native_id or (agent.native_id if agent else "")
            if record.provider == "codex" and native_id:
                if record.usage_binding_status == "conflict" or (
                    record.herdr_native_id and record.provider_session_id == native_id
                ):
                    continue
                if (
                    record.provider_session_id
                    and record.provider_session_id != native_id
                ):
                    binding = TerminalUsageBinding(
                        "conflict",
                        reason="Herdr session identity differs from the previously bound Codex session",
                    )
                else:
                    try:
                        record_cwd = Path(record.project_root) if record.project_root else self.project_root
                        binding = self.usage.bind_codex_reference(native_id, record_cwd)
                    except (OSError, ValueError, RuntimeError):
                        continue
                    if record.provider_session_id and binding.status != "bound":
                        # A temporarily unavailable transcript must retain its existing binding.
                        continue
                if binding.status != "pending" or record.herdr_native_id != native_id:
                    updates[record.session_id] = (record, binding, native_id)
                continue
            if (
                record.provider != "codex"
                or record.provider_session_id
                or record.usage_binding_status != "pending"
                or record.usage_binding_started_at_ns <= 0
            ):
                continue
            ended_before_ns = min(
                (
                    candidate.usage_binding_started_at_ns
                    for candidate in records[index + 1 :]
                    if candidate.provider == record.provider
                    and candidate.usage_binding_started_at_ns
                    > record.usage_binding_started_at_ns
                ),
                default=0,
            )
            try:
                binding = self.usage.complete_pending_binding(
                    record,
                    ended_before_ns=ended_before_ns,
                )
            except Exception:
                continue
            if binding.status == "bound":
                updates[record.session_id] = (record, binding, "")
        if not updates:
            return records

        def persist(value: dict[str, object]) -> list[TerminalSessionRecord]:
            for item in self._records(value):
                update = updates.get(str(item.get("session_id") or ""))
                if update is None:
                    continue
                observed, binding, native_id = update
                if observed.provider_session_id != item.get(
                    "provider_session_id", ""
                ) or observed.herdr_native_id != item.get("herdr_native_id", ""):
                    continue
                item["herdr_native_id"] = native_id
                item["provider_session_id"] = binding.provider_session_id
                item["provider_session_path"] = binding.provider_session_path
                item["usage_binding_status"] = binding.status
                item["usage_binding_reason"] = binding.reason
                item["updated_at"] = _now()
            return [
                TerminalSessionRecord.from_mapping(item)
                for item in self._records(value)
            ]

        refreshed = self.registry.mutate(persist)
        refreshed.sort(key=lambda item: (item.created_at, item.session_id))
        return refreshed

    def project_session(self, record: TerminalSessionRecord) -> dict[str, object]:
        """Return a public session projection with best-effort live usage."""

        return record.projection(usage=self._usage_snapshot(record))

    def _usage_snapshot(self, record: TerminalSessionRecord) -> dict[str, object]:
        try:
            return self.usage.snapshot(record)
        except Exception:  # Usage telemetry must never break terminal control.
            return {
                "schema_version": "terminal-usage.v1",
                "status": "unavailable",
                "source": "provider_transcript",
                "provider": record.provider,
                "accounting_mode": "unknown",
                "model": "",
                "models": [],
                "fresh_input_tokens": None,
                "cached_input_tokens": None,
                "cache_creation_input_tokens": None,
                "input_tokens": None,
                "output_tokens": None,
                "reasoning_output_tokens": None,
                "total_tokens": None,
                "cost_usd": None,
                "cost_kind": "unavailable",
                "context_usage_ratio": None,
                "observed_at": "",
                "reason": "terminal usage projection failed",
            }

    def settle_usage(self, session_id: str) -> dict[str, object]:
        """Persist the latest provider counters without affecting workflow cost."""

        record = self.get_session(session_id)
        try:
            return self.usage.settle(record)
        except Exception:  # Usage telemetry must never break terminal control.
            return self._usage_snapshot(record)

    def get_session(self, session_id: str) -> TerminalSessionRecord:
        value = self.registry.read()
        for item in self._records(value):
            if item.get("session_id") == session_id:
                return TerminalSessionRecord.from_mapping(item)
        raise TerminalRuntimeError(
            "terminal_session_not_found",
            f"terminal session {session_id!r} not found",
            status_code=404,
        )

    @managed_terminal
    def create_session(
        self,
        *,
        provider: str,
        slot: str,
        title: str = "",
        linked_task_id: str = "",
        linked_binding_key: str = "",
        link_mode: str = "standalone",
        stage: str = "",
        resume_native: bool = False,
        resume_provider_session_id: str = "",
        checkout_id: str = "",
        model: str = "",
        model_grant: str = "",
        direct_cpa: bool = False,
    ) -> TerminalSessionRecord:
        self._require_capability()
        from zf.web.chat_checkout import CheckoutError, resolve_checkout

        try:
            chat_cwd = resolve_checkout(self.project_root, checkout_id)
        except CheckoutError as exc:
            raise TerminalRuntimeError("checkout_changed", str(exc)) from exc
        clean_link_mode = str(link_mode or "standalone").strip().lower() or "standalone"
        if clean_link_mode not in {"standalone", "takeover", "resume"}:
            raise TerminalRuntimeError(
                "invalid_terminal_link_mode",
                f"link_mode {clean_link_mode!r} must be standalone, takeover, or resume",
                status_code=422,
            )
        clean_linked_task = str(linked_task_id or "").strip()
        clean_linked_binding = str(linked_binding_key or "").strip()
        if provider not in self.allowed_providers:
            raise TerminalRuntimeError(
                "terminal_provider_not_allowed",
                f"provider {provider!r} is not allowed for this project",
                status_code=422,
            )
        provider_kind = TERMINAL_PROVIDER_KINDS.get(provider)
        if provider_kind is None:
            raise TerminalRuntimeError(
                "terminal_provider_unsupported",
                f"provider {provider!r} has no Herdr mapping",
                status_code=422,
            )
        slot = slot.strip()
        if not _SLOT_RE.fullmatch(slot):
            raise TerminalRuntimeError(
                "invalid_terminal_slot",
                "slot must match [A-Za-z0-9][A-Za-z0-9_.-]{0,63}",
                status_code=422,
            )
        resume_plan = None
        clean_resume_sid = str(resume_provider_session_id or "").strip()
        if clean_resume_sid and (resume_native or clean_link_mode in {"resume", "takeover"}):
            from zf.runtime.targeted_resume import _build_launch_argv
            from zf.web.task_worktree_cwd import TerminalNativeResumePlan

            argv = _build_launch_argv(
                provider=provider,
                mode="native",
                session_id=clean_resume_sid,
                permission_flags=[],
            )
            resume_args = tuple(argv[1:]) if len(argv) >= 2 else ()
            resume_plan = TerminalNativeResumePlan(
                cwd=chat_cwd,
                provider_args=resume_args,
                provider_session_id=clean_resume_sid,
                native_history_path="",
                binding_key=clean_linked_binding or f"main-bot:{provider}:{clean_resume_sid[:12]}",
                stage="main_bot",
            )
            if not clean_linked_binding:
                clean_linked_binding = resume_plan.binding_key
        elif clean_linked_task and (resume_native or clean_link_mode == "resume"):
            from zf.web.task_worktree_cwd import resolve_terminal_native_resume

            try:
                resume_plan = resolve_terminal_native_resume(
                    state_dir=self.state_dir,
                    project_root=self.project_root,
                    config=self.zf_config,
                    provider=provider,
                    linked_task_id=clean_linked_task,
                    stage=stage,
                    force_takeover=(clean_link_mode == "takeover"),
                )
            except ValueError as exc:
                raise TerminalRuntimeError(
                    "native_resume_unavailable",
                    str(exc),
                    status_code=409,
                ) from exc
            if resume_plan.binding_key:
                clean_linked_binding = resume_plan.binding_key
        if resume_plan is not None:
            from zf.web.native_session_mutex import (
                active_terminal_using_native_session,
                probe_kanban_agent_native_session_lock,
            )

            agent_conflict = probe_kanban_agent_native_session_lock(
                self.state_dir, resume_plan.provider_session_id,
            )
            if agent_conflict is not None:
                raise TerminalRuntimeError(
                    "native_session_in_use",
                    agent_conflict.detail,
                    status_code=409,
                )
            other_terminal = active_terminal_using_native_session(
                self.state_dir,
                resume_plan.provider_session_id,
                exclude_slot=slot,
            )
            if other_terminal is not None:
                raise TerminalRuntimeError(
                    "native_session_in_use",
                    (
                        f"native session {resume_plan.provider_session_id[:12]} is already "
                        f"attached to active Web Terminal {other_terminal.get('session_id')!r}"
                    ),
                    status_code=409,
                )

        def create(value: dict[str, object]) -> TerminalSessionRecord:
            sessions = self._records(value)
            same_slot = [item for item in sessions if item.get("slot") == slot]
            active = next((item for item in same_slot if item.get("state") == "active"), None)
            if active is not None:
                if active.get("provider") != provider:
                    raise TerminalRuntimeError(
                        "terminal_slot_conflict",
                        f"slot {slot!r} already runs {active.get('provider')!r}",
                    )
                if checkout_id and active.get("project_root") != str(chat_cwd):
                    raise TerminalRuntimeError(
                        "terminal_slot_conflict",
                        f"slot {slot!r} is already open in another worktree",
                    )
                return TerminalSessionRecord.from_mapping(active)
            active_count = sum(item.get("state") == "active" for item in sessions)
            if active_count >= self.config.max_sessions:
                raise TerminalRuntimeError(
                    "terminal_session_limit",
                    f"project terminal session limit is {self.config.max_sessions}",
                    status_code=429,
                )
            generation = max(
                (int(item.get("generation") or 0) for item in same_slot),
                default=0,
            ) + 1
            session_id = f"term-{uuid4().hex[:16]}"
            agent_name = f"zf{session_id.removeprefix('term-')[:14]}"
            target_cwd = resume_plan.cwd if resume_plan is not None else chat_cwd
            launch = self.usage.prepare_launch(provider, target_cwd)
            effective_args = (
                resume_plan.provider_args
                if resume_plan is not None
                else launch.provider_args
            )
            runtime = self.backend.ensure_project_runtime(self.herdr_session_name)
            runtime_state = self._runtime(value)
            registered_workspace = str(runtime_state.get("workspace_id") or "")
            if model and not (model_grant or direct_cpa):
                raise TerminalRuntimeError("model_policy_not_configured", "Model selection requires a managed Profile", status_code=422)
            if direct_cpa:
                effective_args = (*effective_args, "--model", model)
            elif model_grant:
                effective_args = (*effective_args, "--zf-cpa-grant", model_grant, "--model", model)
            try:
                resource = self.backend.create_terminal(
                    runtime=runtime,
                    workspace_id=registered_workspace,
                    project_root=target_cwd,
                    label=_clean_title(title, f"{provider} · {slot}"),
                    agent_name=agent_name,
                    provider_kind=provider_kind,
                    provider_args=effective_args,
                    start_timeout_seconds=self.config.provider_start_timeout_seconds,
                )
            except TerminalRuntimeError as exc:
                if registered_workspace and exc.code in {"herdr_command_failed", "workspace_not_found"}:
                    runtime_state["workspace_id"] = ""
                    resource = self.backend.create_terminal(
                        runtime=runtime,
                        workspace_id="",
                        project_root=target_cwd,
                        label=_clean_title(title, f"{provider} · {slot}"),
                        agent_name=agent_name,
                        provider_kind=provider_kind,
                        provider_args=effective_args,
                        start_timeout_seconds=self.config.provider_start_timeout_seconds,
                    )
                else:
                    raise
            try:
                if resume_plan is not None:
                    binding = (
                        self.usage.bind_codex_reference(resume_plan.provider_session_id, target_cwd)
                        if provider == "codex" and not resume_plan.native_history_path
                        else TerminalUsageBinding(
                            "bound",
                            resume_plan.provider_session_id,
                            resume_plan.native_history_path,
                        )
                    )
                elif resource.native_id and provider == "codex":
                    binding = self.usage.bind_codex_reference(
                        resource.native_id, target_cwd
                    )
                else:
                    binding = self.usage.complete_launch(
                        launch, wait_seconds=self.usage_binding_wait_seconds
                    )
            except Exception:
                binding = TerminalUsageBinding(
                    status="unavailable",
                    reason="provider session binding failed",
                )
            timestamp = _now()
            record = TerminalSessionRecord(
                session_id=session_id,
                slot=slot,
                title=_clean_title(title, f"{provider} · {slot}"),
                model=model,
                provider=provider,
                provider_kind=provider_kind,
                project_id=self.project_id,
                project_root=str(target_cwd),
                state="active",
                generation=generation,
                created_at=timestamp,
                updated_at=timestamp,
                herdr_session=runtime.session_name,
                workspace_id=resource.workspace_id,
                tab_id=resource.tab_id,
                pane_id=resource.pane_id,
                terminal_id=resource.terminal_id,
                herdr_native_id=resource.native_id or (resume_plan.provider_session_id if resume_plan is not None else ""),
                native_session_source=resource.native_session_source or ("task_resume" if resume_plan is not None else ""),
                launch_mode=resource.launch_mode,
                agent_name=resource.agent_name,
                provider_session_id=binding.provider_session_id,
                provider_session_path=binding.provider_session_path,
                usage_binding_status=binding.status,
                usage_binding_reason=binding.reason,
                usage_binding_started_at_ns=launch.binding_started_at_ns,
                linked_task_id=clean_linked_task,
                linked_binding_key=clean_linked_binding,
                link_mode=clean_link_mode,
            )
            sessions.append(asdict(record))
            runtime_state.update(
                {
                    "backend": "herdr",
                    "herdr_session": runtime.session_name,
                    "workspace_id": resource.workspace_id,
                    "server_pid": runtime.server_pid,
                }
            )
            return record

        return self.registry.mutate(create)

    def rename_session(self, session_id: str, title: str) -> TerminalSessionRecord:
        capability = self._require_capability()
        if not capability.tab_rename:
            raise TerminalRuntimeError(
                "terminal_rename_unavailable",
                "the configured Herdr does not support tab rename",
                status_code=409,
            )
        clean_title = _validated_title(title)

        def rename(value: dict[str, object]) -> TerminalSessionRecord:
            sessions = self._records(value)
            item = next((row for row in sessions if row.get("session_id") == session_id), None)
            if item is None:
                raise TerminalRuntimeError(
                    "terminal_session_not_found",
                    f"terminal session {session_id!r} not found",
                    status_code=404,
                )
            record = TerminalSessionRecord.from_mapping(item)
            if record.state != "active":
                raise TerminalRuntimeError(
                    "terminal_session_not_active",
                    f"terminal session {session_id!r} is not active",
                )
            if record.title == clean_title:
                return record
            self.backend.rename_terminal(
                runtime=HerdrProjectRuntime(session_name=record.herdr_session),
                tab_id=record.tab_id,
                title=clean_title,
            )
            item["title"] = clean_title
            item["updated_at"] = _now()
            return TerminalSessionRecord.from_mapping(item)

        return self.registry.mutate(rename)

    def stop_session(self, session_id: str) -> TerminalSessionRecord:
        self._require_capability()

        def stop(value: dict[str, object]) -> TerminalSessionRecord:
            sessions = self._records(value)
            item = next((row for row in sessions if row.get("session_id") == session_id), None)
            if item is None:
                raise TerminalRuntimeError(
                    "terminal_session_not_found",
                    f"terminal session {session_id!r} not found",
                    status_code=404,
                )
            record = TerminalSessionRecord.from_mapping(item)
            if record.state != "active":
                return record
            runtime = HerdrProjectRuntime(session_name=record.herdr_session)
            self.backend.stop_terminal(runtime=runtime, tab_id=record.tab_id)
            timestamp = _now()
            item["state"] = "stopped"
            item["stopped_at"] = timestamp
            item["updated_at"] = timestamp
            if not any(
                row is not item and row.get("state") == "active" for row in sessions
            ):
                self._runtime(value)["workspace_id"] = ""
            return TerminalSessionRecord.from_mapping(item)

        record = self.registry.mutate(stop)
        self.settle_usage(record.session_id)
        return record

    def record_action_receipt(self, action: str, session_id: str) -> dict[str, object]:
        """Persist a coarse audit receipt without storing terminal content."""

        if action not in {"create", "rename", "stop", "takeover"}:
            raise TerminalRuntimeError(
                "invalid_terminal_action_receipt", f"unsupported receipt action: {action}"
            )

        def record(value: dict[str, object]) -> dict[str, object]:
            if not any(
                item.get("session_id") == session_id for item in self._records(value)
            ):
                raise TerminalRuntimeError(
                    "terminal_session_not_found",
                    f"terminal session {session_id!r} not found",
                    status_code=404,
                )
            receipt = {
                "schema_version": "terminal-action-receipt.v1",
                "receipt_id": f"trc-{uuid4().hex[:16]}",
                "action": action,
                "project_id": self.project_id,
                "session_id": session_id,
                "at": _now(),
            }
            receipts = value.setdefault("receipts", [])
            if not isinstance(receipts, list):
                raise TerminalRegistryError("terminal registry receipts must be a list")
            receipts.append(receipt)
            del receipts[:-200]
            return receipt

        return self.registry.mutate(record)

    def reconcile(self) -> list[TerminalSessionRecord]:
        self._require_capability()

        def reconcile_value(value: dict[str, object]) -> list[TerminalSessionRecord]:
            records: list[TerminalSessionRecord] = []
            for item in self._records(value):
                record = TerminalSessionRecord.from_mapping(item)
                if record.state == "active" and not self.backend.terminal_exists(
                    runtime=HerdrProjectRuntime(session_name=record.herdr_session),
                    tab_id=record.tab_id,
                ):
                    timestamp = _now()
                    item["state"] = "missing"
                    item["updated_at"] = timestamp
                    diagnostics = list(item.get("diagnostics") or [])
                    diagnostics.append("Herdr tab was not found during reconciliation")
                    item["diagnostics"] = diagnostics[-8:]
                    record = TerminalSessionRecord.from_mapping(item)
                records.append(record)
            if not any(record.state == "active" for record in records):
                self._runtime(value)["workspace_id"] = ""
            return records

        records = self.registry.mutate(reconcile_value)
        for record in records:
            try:
                self.usage.settle(record)
            except Exception:
                continue
        return records

    def bridge_spec(
        self,
        session_id: str,
        *,
        mode: str,
        takeover: bool,
        cols: int,
        rows: int,
    ) -> TerminalBridgeSpec:
        capability = self._require_capability()
        if mode not in {"observe", "control"}:
            raise TerminalRuntimeError(
                "invalid_attachment_mode", f"invalid attachment mode: {mode}", status_code=422
            )
        if takeover and (mode != "control" or not self.config.allow_takeover):
            raise TerminalRuntimeError(
                "terminal_takeover_disabled",
                "controller takeover is disabled for this project",
                status_code=403,
            )
        if (
            not isinstance(cols, int)
            or isinstance(cols, bool)
            or not isinstance(rows, int)
            or isinstance(rows, bool)
            or not 1 <= cols <= self.config.max_cols
            or not 1 <= rows <= self.config.max_rows
        ):
            raise TerminalRuntimeError(
                "invalid_terminal_geometry",
                f"geometry exceeds {self.config.max_cols}x{self.config.max_rows}",
                status_code=422,
            )
        record = self.get_session(session_id)
        if record.state != "active":
            raise TerminalRuntimeError(
                "terminal_session_not_active",
                f"terminal session is {record.state}",
                status_code=409,
            )
        spec = self.backend.bridge_spec(
            runtime=HerdrProjectRuntime(session_name=record.herdr_session),
            target=record.terminal_id or record.pane_id,
            mode=mode,
            takeover=takeover,
            cols=cols,
            rows=rows,
        )
        return replace(spec, mouse=mode == "control" and capability.mouse)
