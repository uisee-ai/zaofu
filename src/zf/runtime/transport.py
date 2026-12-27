"""Transport abstraction for agent I/O.

BackendAdapter answers "what argv do I spawn?". TransportAdapter
answers "how do I move bytes to/from a spawned agent?".

Inbound task-completion events still flow exclusively through
.zf/events.jsonl (via `zf emit`). Transports may additionally surface
structured side-channel events (e.g. stream-json tool.use / tool.result)
through poll_events(); the EventLog remains the single source of truth.
"""

from __future__ import annotations

from zf.runtime.tmux_launch_environment import agent_env_prefix

from abc import ABC, abstractmethod
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from zf.core.config.schema import RoleConfig, ZfConfig
from zf.core.events.model import ZfEvent
from zf.runtime.provider_context import has_provider_context_exhausted
from zf.runtime.tmux import TmuxError, TmuxSession
from zf.integrations.controller.tmux import managed_dispatch
from zf.runtime.tmux_readiness import (
    TmuxReadinessMixin,
    build_tmux_readiness_error,
)


@dataclass
class AttachHandle:
    """argv to exec for `zf attach`. Empty argv means no live attach is supported."""

    argv: list[str] = field(default_factory=list)
    note: str = ""


@dataclass(frozen=True)
class WorkerLifecycleSnapshot:
    """Read-only runner/process observation for one worker slot."""

    role_name: str
    alive: bool
    pane_pid: str = ""
    current_command: str = ""
    current_path: str = ""
    process_probe: dict[str, object] = field(default_factory=dict)

    def to_payload(self) -> dict[str, object]:
        return {
            "role_name": self.role_name,
            "alive": self.alive,
            "pane_pid": self.pane_pid,
            "current_command": self.current_command,
            "current_path": self.current_path,
            "process_probe": self.process_probe,
        }


@dataclass(frozen=True)
class MailboxPointerWrite:
    """The selected adapter observed submitting this pointer to its named endpoint."""

    role_instance: str


@dataclass(frozen=True)
class DispatchContext:
    """Stable context for one task delivery through a transport/provider."""

    trace_id: str | None = None
    run_id: str | None = None
    task_id: str | None = None
    parent_task_id: str | None = None
    role_name: str | None = None
    instance_id: str | None = None
    backend: str | None = None
    briefing_path: Path | None = None
    dispatch_id: str | None = None
    operation_id: str | None = None
    attempt_id: str | None = None
    lease_id: str | None = None
    task_pipeline_stage: str | None = None
    operation_generation: int | None = None
    task_map_generation: str | None = None
    workspace_generation: int | None = None
    placement_epoch: int | None = None
    task_stage_session_binding: str | None = None
    worker_envelope_digest: str | None = None
    reader_recovery_dispatch: str = ""
    continuation: bool = False
    continuation_id: str | None = None
    # In-process binding for operator guidance addressed to an existing operation.
    worker_reply_request_hash: str | None = None
    # Kernel-selected delivery policy, local to the transport call.
    mailbox_notice: bool = False
    mailbox_pointer_write: MailboxPointerWrite | None = None

    def to_payload(self) -> dict[str, str]:
        payload: dict[str, str] = {}
        if self.trace_id:
            payload["trace_id"] = self.trace_id
        if self.run_id:
            payload["run_id"] = self.run_id
        if self.task_id:
            payload["task_id"] = self.task_id
        if self.parent_task_id:
            payload["parent_task_id"] = self.parent_task_id
        if self.role_name:
            payload["role"] = self.role_name
        if self.instance_id:
            payload["instance_id"] = self.instance_id
        if self.backend:
            payload["backend"] = self.backend
        if self.briefing_path:
            payload["briefing"] = str(self.briefing_path)
        if self.dispatch_id:
            payload["dispatch_id"] = self.dispatch_id
        if self.operation_id:
            payload["operation_id"] = self.operation_id
        if self.attempt_id:
            payload["attempt_id"] = self.attempt_id
        if self.lease_id:
            payload["lease_id"] = self.lease_id
        if self.task_pipeline_stage:
            payload["task_pipeline_stage"] = self.task_pipeline_stage
        if self.operation_generation is not None:
            payload["operation_generation"] = str(self.operation_generation)
        if self.task_map_generation:
            payload["task_map_generation"] = self.task_map_generation
        if self.workspace_generation is not None:
            payload["workspace_generation"] = str(self.workspace_generation)
        if self.placement_epoch is not None:
            payload["placement_epoch"] = str(self.placement_epoch)
        if self.task_stage_session_binding:
            payload["task_stage_session_binding"] = (
                self.task_stage_session_binding
            )
        if self.continuation_id:
            payload["continuation_id"] = self.continuation_id
        if self.worker_envelope_digest:
            payload["worker_envelope_digest"] = self.worker_envelope_digest
        return payload


class TransportAdapter(ABC):
    @abstractmethod
    def init(self, *, exclude_roles: set[str] | None = None) -> None:
        """Create the underlying session / connection. Idempotent."""

    @abstractmethod
    def is_session_running(self) -> bool:
        """True if a live harness session exists for this transport."""

    @abstractmethod
    def spawn(
        self,
        role: RoleConfig,
        argv: list[str],
        *,
        cwd: Path | None = None,
    ) -> None:
        """Allocate the role's pane/process and launch the agent CLI."""

    @abstractmethod
    def is_alive(self, role_name: str) -> bool: ...

    @abstractmethod
    def wait_ready(self, role_name: str, pattern: str, timeout: float) -> bool:
        """Block until the agent is accepting input."""

    @abstractmethod
    def send_task(
        self,
        role_name: str,
        briefing_path: Path,
        prompt: str,
        *,
        context: DispatchContext | None = None,
    ) -> MailboxPointerWrite | None:
        """Deliver a task briefing; an optional mailbox receipt attests only the pointer write."""

    def compact_context(self, role_name: str, command: str) -> bool:
        """Request provider-native context compaction when supported."""
        return False

    @abstractmethod
    def capture_log(self, role_name: str, lines: int = 200) -> str:
        """Recent agent output for .zf/logs/{role}.log."""

    @abstractmethod
    def poll_events(self) -> list[ZfEvent]:
        """Drain transport-side structured events. TmuxTransport returns []."""

    @abstractmethod
    def attach_handle(self, role_name: str | None) -> AttachHandle: ...

    @abstractmethod
    def terminate(self, role_name: str) -> None: ...

    @abstractmethod
    def shutdown(self, *, exclude_roles: set[str] | None = None) -> None: ...


class TmuxTransport(TmuxReadinessMixin, TransportAdapter):
    """Run each role in its own tmux window. Wraps TmuxSession."""

    _SHELL_COMMANDS = frozenset({"", "bash", "sh", "zsh", "fish", "dash"})
    def __init__(
        self, tmux: TmuxSession, *, project_root: Path | None = None,
        state_dir: Path | None = None, worker_cgroups: dict[str, str] | None = None,
    ) -> None:
        self.tmux = tmux
        self._project_root = project_root
        self._state_dir = state_dir
        self._worker_cgroups = worker_cgroups or {}
        self._expected_cwds: dict[str, Path] = {}
        self._launch_records: dict[str, dict[str, object]] = {}
        self._readiness_failures: dict[str, dict[str, object]] = {}
        self._dry_run_stopped: set[str] = set()
        self._roles: dict[str, RoleConfig] = {}

    def register_role(self, role: RoleConfig) -> None:
        """Retain the runtime's launch contract, including generated resident roles."""
        self._roles[role.instance_id] = role

    def execution_role(self, role_name: str) -> RoleConfig | None:
        return self._roles.get(role_name)

    @property
    def session_name(self) -> str:
        return self.tmux.session_name

    @property
    def dry_run(self) -> bool:
        return self.tmux.dry_run

    def init(self, *, exclude_roles: set[str] | None = None) -> None:
        self._dry_run_stopped.clear()
        if not self.tmux.dry_run and self.tmux.has_session():
            self.tmux.kill_session()
        self.tmux.create_session()

    def is_session_running(self) -> bool:
        return self.tmux.has_session()

    def spawn(
        self,
        role: RoleConfig,
        argv: list[str],
        *,
        cwd: Path | None = None,
    ) -> None:
        # 1206 Phase B: delegate slot allocation to the active layout.
        from zf.integrations.controller.execution import check_project
        check_project(cwd or Path.cwd())
        self.register_role(role)
        prefix: list[str] = []
        if not self.tmux.dry_run and role.backend == "codex" and role.instance_id in self._worker_cgroups:
            from zf.runtime.artifact_worker_placement import worker_scope_prefix

            if self._project_root is None or self._state_dir is None:
                raise ValueError("worker cgroup placement requires a bound project and state directory")
            prefix = worker_scope_prefix(
                self._project_root, self._state_dir, role.instance_id,
                self._worker_cgroups[role.instance_id],
            )
        # WindowPerRoleLayout issues new-window (legacy behavior),
        # PaneGridLayout issues new-window for the first role and
        # split-window for every subsequent role.
        from zf.runtime.provider_credentials import tmux_codex_key
        from zf.runtime.tmux_launch_environment import pane_credential_key

        key = tmux_codex_key(argv) if role.backend == "codex" and not self.tmux.dry_run else ""
        token = pane_credential_key.set(key)
        try:
            self.tmux.layout.create_slot(self.tmux, role)
        finally:
            pane_credential_key.reset(token)
        if cwd is not None:
            expected = Path(cwd).resolve()
            self._expected_cwds[role.instance_id] = expected
            recorder = getattr(self.tmux.layout, "record_cwd", None)
            if recorder is not None:
                try:
                    recorder(self.tmux, role.instance_id, expected)
                except Exception:
                    pass
        if not self.tmux.dry_run:
            # shlex.join quotes argv elements that contain shell
            # metacharacters (parens, spaces, globs). Without this,
            # tokens like `Bash(zf kanban *)` break the shell command
            # line with "syntax error near unexpected token '('".
            from zf.core.config.provider_registry import target_workflow_backends
            from zf.runtime.provider_adapters_extra import prepare_provider_launch_argv

            launch_cwd = cwd if cwd is not None else (self._project_root or Path.cwd())
            provider_argv = prepare_provider_launch_argv(
                role.backend, argv, launch_cwd,
                project_root=self._project_root, state_dir=self._state_dir,
            )
            if cwd is not None and role.backend in set(target_workflow_backends()):
                from zf.runtime.environment_usage import guarded_provider_argv

                provider_argv = guarded_provider_argv(cwd, provider_argv)
            command = shlex.join([*prefix, *provider_argv])
            env_prefix = self._agent_env_prefix(cwd)
            if env_prefix:
                command = f"{env_prefix} {command}"
            if cwd is not None:
                command = f"cd {shlex.quote(str(cwd))} && {command}"
            self._wait_for_shell_handshake(role)
            self._launch_records[role.instance_id] = {
                "backend": role.backend,
                "command": command,
                "launch_attempts": 1,
            }
            try:
                self.tmux.send_keys(role.instance_id, command)
            except Exception as exc:
                diagnostics = self._record_readiness_failure(
                    role.instance_id,
                    failure_class="provider_launch_submit_failed",
                )
                raise build_tmux_readiness_error(
                    role.instance_id,
                    diagnostics,
                    cause=exc,
                ) from exc
        else:
            self._dry_run_stopped.discard(role.instance_id)

    _agent_env_prefix = staticmethod(agent_env_prefix)

    def pane_current_command(self, role_name: str) -> str:
        return self.tmux.pane_current_command(role_name)

    def pane_current_path(self, role_name: str) -> str:
        getter = getattr(self.tmux, "pane_current_path", None)
        if getter is None:
            return ""
        return str(getter(role_name))

    def lifecycle_snapshot(self, role_name: str) -> WorkerLifecycleSnapshot:
        pid_getter = getattr(self.tmux, "pane_pid", None)
        pane_pid = ""
        if pid_getter is not None:
            try:
                pane_pid = str(pid_getter(role_name) or "")
            except Exception:
                pane_pid = ""
        try:
            current_command = self.pane_current_command(role_name).strip()
        except Exception:
            current_command = ""
        try:
            current_path = self.pane_current_path(role_name).strip()
        except Exception:
            current_path = ""
        try:
            alive = self._agent_process_alive(role_name)
        except Exception:
            alive = False
        process_probe = self._pane_process_probe(role_name)
        return WorkerLifecycleSnapshot(
            role_name=role_name,
            alive=alive,
            pane_pid=pane_pid,
            current_command=current_command,
            current_path=current_path,
            process_probe=process_probe,
        )

    def _agent_process_alive(self, role_name: str) -> bool:
        alive, _reason = self._agent_process_liveness(role_name)
        return alive

    def _agent_process_liveness(self, role_name: str) -> tuple[bool, str]:
        if self.tmux.dry_run:
            stopped = role_name in self._dry_run_stopped
            return not stopped, "terminated" if stopped else ""
        if not self.tmux.pane_alive(role_name):
            return False, "pane_dead"
        command = self.pane_current_command(role_name).strip()
        leaf = command.rsplit("/", 1)[-1].strip().lower()
        from zf.core.config.provider_registry import all_provider_process_markers
        from zf.runtime.provider_adapters_extra import probe_has_known_agent

        if leaf in self._SHELL_COMMANDS:
            foreground = getattr(self.tmux, "pane_foreground_command", None)
            try:
                leaf = foreground(role_name) if callable(foreground) else ""
            except (OSError, ValueError):
                leaf = ""
            if leaf not in all_provider_process_markers():
                return False, "shell"
        if self._pane_has_provider_context_exhausted(role_name):
            return False, "provider_context_exhausted"
        if leaf in {"node", "python", "python3", "bun", "deno"}:
            probe = self._pane_process_probe(role_name)
            expected_backend = str(self._launch_records.get(role_name, {}).get("backend") or "")
            if probe_has_known_agent(probe, expected_backend) or self._probe_contains_codex(probe):
                return True, ""
            if bool(probe.get("available")) and probe.get("processes"):
                return False, "node_without_agent_wrapper"
        return True, ""

    def _pane_process_probe(self, role_name: str) -> dict[str, object]:
        probe = {
            "available": False,
            "pane_pid": "",
            "current_command": "",
            "processes": [],
            "agent_markers": [],
        }
        try:
            probe["pane_pid"] = str(getattr(self.tmux, "pane_pid")(role_name))
        except Exception:
            pass
        try:
            probe["current_command"] = self.pane_current_command(role_name).strip()
        except Exception:
            pass
        getter = getattr(self.tmux, "pane_process_probe", None)
        if callable(getter):
            try:
                raw = getter(role_name)
                if isinstance(raw, dict):
                    probe.update(raw)
            except Exception:
                pass
        markers = self._agent_markers(probe)
        probe["agent_markers"] = markers
        return probe

    @staticmethod
    def _agent_markers(probe: dict[str, object]) -> list[str]:
        from zf.runtime.provider_adapters_extra import extract_agent_markers_from_probe

        return extract_agent_markers_from_probe(probe)

    @classmethod
    def _probe_contains_codex(cls, probe: dict[str, object]) -> bool:
        markers = probe.get("agent_markers")
        if isinstance(markers, list) and "codex" in {str(item) for item in markers}:
            return True
        rows = probe.get("processes")
        if not isinstance(rows, list):
            return False
        return any(
            isinstance(row, dict)
            and _command_contains_executable(str(row.get("command") or ""), "codex")
            for row in rows
        )

    def _pane_has_provider_context_exhausted(self, role_name: str) -> bool:
        try:
            output = self.tmux.capture_pane(role_name, lines=120)
        except Exception:
            return False
        return has_provider_context_exhausted(output)

    def is_alive(self, role_name: str) -> bool:
        return self._agent_process_alive(role_name)

    def send_task(
        self,
        role_name: str,
        briefing_path: Path,
        prompt: str,
        *,
        context: DispatchContext | None = None,
    ) -> MailboxPointerWrite | None:
        alive, dead_reason = self._agent_process_liveness(role_name)
        if not alive:
            command = self.pane_current_command(role_name).strip()
            probe = self._pane_process_probe(role_name)
            err = TmuxError(
                f"refusing to send task to {role_name}: "
                f"pane is not running an agent process "
                f"(current_command={command or 'unknown'}, "
                f"reason={dead_reason or 'unknown'})"
            )
            setattr(err, "backend", context.backend if context else "")
            setattr(err, "current_command", command)
            setattr(err, "process_probe", probe)
            setattr(err, "dead_reason", dead_reason)
            raise err
        self._assert_expected_cwd(role_name)
        if context and context.mailbox_notice:
            self._send_admitted_task(role_name, briefing_path, prompt, context=context)
            return None if self.tmux.dry_run else MailboxPointerWrite(role_name)
        backend = context.backend if context else self.pane_current_command(role_name).strip()
        if backend == "codex":
            from zf.runtime.provider_interaction import (
                ProviderInteractionRequired, has_codex_model_switch_prompt,
            )

            capture = getattr(self.tmux, "capture_pane", None)
            if callable(capture) and has_codex_model_switch_prompt(capture(role_name, lines=0)):
                raise ProviderInteractionRequired(
                    f"refusing to send task to {role_name}: Codex model-switch prompt "
                    "requires operator interaction; no input was sent"
                )
        self._assert_dispatch_prompt_ready(role_name)
        return self._send_admitted_task(role_name, briefing_path, prompt, context=context)

    @managed_dispatch
    def _send_admitted_task(self, role_name: str, briefing_path: Path, prompt: str,
                            *, context: DispatchContext | None = None) -> None:
        backend = context.backend if context else self.pane_current_command(role_name).strip()
        submit_options = {}
        # Trust dialogs can appear between paste and Enter. A dry run
        # records commands only and has no live pane to inspect.
        if (context and context.mailbox_notice) or (backend == "codex" and not self.tmux.dry_run):
            self._assert_mailbox_notice_screen(role_name, input_started=False)
            submit_options["before_submit"] = lambda: self._assert_mailbox_notice_screen(
                role_name, input_started=True
            )
        clear_input = getattr(self.tmux, "clear_input", None)
        if callable(clear_input):
            clear_input(role_name)
        paste = getattr(self.tmux, "send_paste", None)
        from zf.runtime.provider_adapters_extra import tui_spec_for_backend

        if tui_spec_for_backend(backend).submit_mode == "paste" and callable(paste):
            paste(role_name, prompt, **submit_options)
            return
        self.tmux.send_keys(role_name, prompt, **submit_options)

    def compact_context(self, role_name: str, command: str) -> bool:
        if not command:
            return False
        if not self._agent_process_alive(role_name):
            return False
        self._assert_expected_cwd(role_name)
        return self._compact_admitted_context(role_name, command)

    @managed_dispatch
    def _compact_admitted_context(self, role_name: str, command: str) -> bool:
        self.tmux.send_keys(role_name, command)
        return True

    def _expected_cwd_for(self, role_name: str) -> Path | None:
        expected = self._expected_cwds.get(role_name)
        if expected is not None:
            return expected
        layout = getattr(self.tmux, "layout", None)
        getter = getattr(layout, "expected_cwd", None)
        if getter is None:
            return None
        try:
            raw = str(getter(role_name) or "")
        except Exception:
            return None
        if not raw:
            return None
        try:
            expected = Path(raw).resolve()
        except Exception:
            expected = Path(raw)
        self._expected_cwds[role_name] = expected
        return expected

    def _assert_expected_cwd(self, role_name: str) -> None:
        if self.tmux.dry_run:
            return
        expected = self._expected_cwd_for(role_name)
        if expected is None:
            return
        actual_raw = self.pane_current_path(role_name).strip()
        if not actual_raw:
            raise TmuxError(
                f"refusing to send task to {role_name}: "
                f"unable to verify pane cwd, expected {expected}"
            )
        try:
            actual = Path(actual_raw).resolve()
        except Exception:
            actual = Path(actual_raw)
        if actual != expected:
            raise TmuxError(
                f"refusing to send task to {role_name}: pane cwd mismatch "
                f"(expected={expected}, actual={actual})"
            )

    def capture_log(self, role_name: str, lines: int = 200) -> str:
        return self.tmux.capture_pane(role_name, lines=lines)

    def poll_events(self) -> list[ZfEvent]:
        return []

    def attach_handle(self, role_name: str | None) -> AttachHandle:
        prefix = self.tmux.tmux_prefix()
        if role_name:
            target = self.tmux.layout.resolve(self.tmux, role_name)
            subcmd = "select-pane" if target.pane is not None else "select-window"
            kind = "pane" if target.pane is not None else "window"
            return AttachHandle(argv=[*prefix, subcmd, "-t", target.address()], note=f"select tmux {kind} {target.address()}")
        return AttachHandle(argv=[*prefix, "attach-session", "-t", self.tmux.session_name], note=f"attach tmux session {self.tmux.session_name}")

    def terminate(self, role_name: str) -> None:
        terminator = getattr(self.tmux, "terminate_window", None)
        if callable(terminator):
            terminator(role_name)
        else:
            self.tmux.kill_window(role_name)
        if self.tmux.dry_run:
            self._dry_run_stopped.add(role_name)

    def shutdown(self, *, exclude_roles: set[str] | None = None) -> None:
        self.tmux.kill_session()


class CompositeTransport(TransportAdapter):
    """Per-instance transport router.

    Each worker *instance* has its own transport entry, keyed by
    ``RoleConfig.instance_id``. For single-instance configs,
    instance_id defaults to name so legacy code paths that pass the
    role name continue to work unchanged.

    The router itself implements TransportAdapter so the orchestrator
    and CLI commands can hold one object without caring about routing.
    """

    def __init__(self, by_role: dict[str, TransportAdapter]) -> None:
        # Key is instance_id (G-INST-3). The parameter is named by_role
        # for backward compatibility with existing test fixtures that
        # construct a router directly.
        self._by_role = by_role

    def for_role(self, role_name: str) -> TransportAdapter:
        # Exact instance_id lookup.
        if role_name in self._by_role:
            return self._by_role[role_name]
        # Legacy fallback: if the caller passed a bare role.name (e.g.
        # "dev") and there is exactly one matching prefix instance_id,
        # return that. Avoids breaking old single-instance callers.
        matches = [k for k in self._by_role if k == role_name or k.startswith(f"{role_name}-")]
        if len(matches) == 1:
            return self._by_role[matches[0]]
        raise KeyError(f"No transport configured for role {role_name!r}")

    def register_role(
        self,
        role: RoleConfig,
        *,
        parent_instance_id: str | None = None,
    ) -> None:
        """Register a runtime-created role with an existing transport.

        Autoscaled workers inherit the transport adapter from their
        template/parent instance. Stream-json transports also need to
        learn the new RoleConfig so side-channel attribution stays correct.
        """
        if role.instance_id in self._by_role:
            return
        adapter: TransportAdapter | None = None
        if parent_instance_id:
            adapter = self._by_role.get(parent_instance_id)
        if adapter is None:
            for instance_id, candidate in self._by_role.items():
                if instance_id == role.name or instance_id.startswith(f"{role.name}-"):
                    adapter = candidate
                    break
        if adapter is None:
            distinct = self._distinct()
            adapter = distinct[0] if distinct else None
        if adapter is None:
            raise KeyError(f"No parent transport available for {role.instance_id!r}")
        registrar = getattr(adapter, "register_role", None)
        if callable(registrar):
            registrar(role)
        self._by_role[role.instance_id] = adapter

    def init(self, *, exclude_roles: set[str] | None = None) -> None:
        # init each underlying transport at most once even if multiple roles share one
        for transport, roles in self._transports_with_roles():
            if _all_roles_excluded(roles, exclude_roles):
                continue
            transport.init()

    def is_session_running(self) -> bool:
        return any(t.is_session_running() for t in self._distinct())

    def spawn(
        self,
        role: RoleConfig,
        argv: list[str],
        *,
        cwd: Path | None = None,
    ) -> None:
        self.for_role(role.instance_id).spawn(role, argv, cwd=cwd)

    def is_alive(self, role_name: str) -> bool:
        return self.for_role(role_name).is_alive(role_name)

    def wait_ready(self, role_name: str, pattern: str, timeout: float) -> bool:
        return self.for_role(role_name).wait_ready(role_name, pattern, timeout)

    def readiness_diagnostics(self, role_name: str) -> dict[str, object]:
        transport = self.for_role(role_name)
        getter = getattr(transport, "readiness_diagnostics", None)
        if not callable(getter):
            return {}
        try:
            result = getter(role_name)
        except Exception:
            return {}
        return result if isinstance(result, dict) else {}

    def lifecycle_snapshot(self, role_name: str) -> WorkerLifecycleSnapshot:
        transport = self.for_role(role_name)
        getter = getattr(transport, "lifecycle_snapshot", None)
        if callable(getter):
            return getter(role_name)
        return WorkerLifecycleSnapshot(
            role_name=role_name, alive=transport.is_alive(role_name)
        )

    def send_task(
        self,
        role_name: str,
        briefing_path: Path,
        prompt: str,
        *,
        context: DispatchContext | None = None,
    ) -> MailboxPointerWrite | None:
        return self.for_role(role_name).send_task(
            role_name, briefing_path, prompt, context=context,
        )

    def compact_context(self, role_name: str, command: str) -> bool:
        return self.for_role(role_name).compact_context(role_name, command)

    def pane_current_command(self, role_name: str) -> str:
        transport = self.for_role(role_name)
        getter = getattr(transport, "pane_current_command", None)
        if getter is None:
            return ""
        try:
            return str(getter(role_name))
        except Exception:
            return ""

    def pane_process_probe(self, role_name: str) -> dict[str, object]:
        transport = self.for_role(role_name)
        getter = getattr(transport, "_pane_process_probe", None)
        if getter is None:
            getter = getattr(transport, "pane_process_probe", None)
        if getter is None:
            return {}
        try:
            result = getter(role_name)
        except Exception:
            return {}
        return result if isinstance(result, dict) else {}

    def capture_log(self, role_name: str, lines: int = 200) -> str:
        return self.for_role(role_name).capture_log(role_name, lines=lines)

    def poll_events(self) -> list[ZfEvent]:
        out: list[ZfEvent] = []
        for t in self._distinct():
            out.extend(t.poll_events())
        return out

    def attach_handle(self, role_name: str | None) -> AttachHandle:
        if role_name is None:
            # No specific role: return the first transport's session-level handle
            for t in self._distinct():
                return t.attach_handle(None)
            return AttachHandle()
        return self.for_role(role_name).attach_handle(role_name)

    def terminate(self, role_name: str) -> None:
        self.for_role(role_name).terminate(role_name)

    def shutdown(self, *, exclude_roles: set[str] | None = None) -> None:
        for transport, roles in self._transports_with_roles():
            if _all_roles_excluded(roles, exclude_roles):
                continue
            transport.shutdown()

    def _distinct(self) -> list[TransportAdapter]:
        seen: set[int] = set()
        out: list[TransportAdapter] = []
        for t in self._by_role.values():
            if id(t) not in seen:
                seen.add(id(t))
                out.append(t)
        return out

    def _transports_with_roles(self) -> list[tuple[TransportAdapter, set[str]]]:
        seen: dict[int, tuple[TransportAdapter, set[str]]] = {}
        order: list[int] = []
        for role_name, transport in self._by_role.items():
            key = id(transport)
            if key not in seen:
                seen[key] = (transport, set())
                order.append(key)
            seen[key][1].add(role_name)
        return [seen[key] for key in order]


def _all_roles_excluded(
    roles: set[str],
    exclude_roles: set[str] | None,
) -> bool:
    if not roles or not exclude_roles:
        return False
    return roles <= set(exclude_roles)


def make_transport(config: ZfConfig, *, dry_run: bool = False) -> TransportAdapter:
    """Build a per-role CompositeTransport from config.

    Roles default to tmux. Any role with `transport: stream-json` in zf.yaml
    gets a StreamJsonTransport instance. All tmux roles share one TmuxSession.
    """
    from pathlib import Path as _Path
    from zf.core.state.role_sessions import RoleSessionRegistry
    from zf.runtime.operations_metrics import OperationsMetricsRegistry
    from zf.runtime.provider_telemetry import ProviderTelemetryRuntime
    from zf.runtime.transport_stream_json import StreamJsonTransport

    session_name = config.session.tmux_session
    state_dir = _Path.cwd() / config.project.state_dir
    project_root = str(_Path.cwd())
    # 1206: honor session.tmux_layout. One layout instance is shared
    # across every tmux-hosted role so pane indices stay consistent
    # (each TmuxTransport ends up with the same TmuxSession, so the
    # layout travels with it).
    from zf.runtime.tmux_layout import PaneGridLayout, WindowPerRoleLayout
    layout_name = config.session.tmux_layout
    if layout_name == "pane_grid":
        layout = PaneGridLayout(
            window_name="roles",
            binding_path=state_dir / "pane_bindings.json",
        )
    else:
        layout = WindowPerRoleLayout()
    from zf.runtime.tmux_socket import resolve_config_tmux_socket
    socket_path = resolve_config_tmux_socket(config, project_root=_Path(project_root), state_dir=state_dir)
    tmux_session = TmuxSession(session_name=session_name, dry_run=dry_run, layout=layout, socket_path=socket_path, remain_on_exit=(socket_path is not None))
    from zf.core.config.artifact_worker_cgroups import artifact_worker_cgroups

    tmux_transport = TmuxTransport(
        tmux_session, project_root=_Path(project_root), state_dir=state_dir,
        worker_cgroups=artifact_worker_cgroups(config),
    )

    roles = list(config.roles)
    try:
        from zf.runtime.run_manager_resident import build_resident_run_manager_role

        resident_role = build_resident_run_manager_role(config, project_root=_Path(project_root), state_dir=state_dir)
        if resident_role is not None and all(
            role.instance_id != resident_role.instance_id for role in roles
        ):
            roles.append(resident_role)
    except Exception:
        resident_role = None

    by_role: dict[str, TransportAdapter] = {}
    sj_transport: StreamJsonTransport | None = None
    codex_transport: TransportAdapter | None = None
    observability = getattr(config, "observability", None)
    telemetry = ProviderTelemetryRuntime(
        state_dir,
        getattr(observability, "provider_telemetry", None),
    )
    operations_metrics = OperationsMetricsRegistry(
        state_dir,
        enabled=bool(getattr(getattr(observability, "metrics", None), "enabled", False)),
    )
    runtime_logs_enabled = bool(
        getattr(getattr(observability, "runtime_logs", None), "enabled", True)
    )
    for role in roles:
        if role.transport == "stream-json":
            if sj_transport is None:
                registry = RoleSessionRegistry(state_dir / "role_sessions.yaml", project_root=project_root)
                sj_transport = StreamJsonTransport(
                    state_dir, registry, cwd=_Path(project_root),
                    timeout_s=config.orchestrator.transport_timeout_s,
                    max_turns=config.orchestrator.max_turns,
                    background_dispatch=True, telemetry=telemetry,
                    operations_metrics=operations_metrics,
                    runtime_logs_enabled=runtime_logs_enabled,
                    workflow_session_excerpts=getattr(observability, "workflow_session_excerpts", False),
                )
            sj_transport.register_role(role)
            by_role[role.instance_id] = sj_transport
        elif role.transport == "codex-app-server":
            if codex_transport is None:
                from zf.runtime.transport_codex_app_server import make_codex_app_server_transport
                codex_transport = make_codex_app_server_transport(config, state_dir=state_dir, project_root=_Path(project_root))
            codex_transport.register_role(role)
            by_role[role.instance_id] = codex_transport
        else:
            by_role[role.instance_id] = tmux_transport
    try:
        from zf.runtime.run_manager_resident import (
            build_resident_run_manager_role,
            resident_run_manager_session_mode,
            resident_run_manager_tmux_session,
        )

        resident_role = build_resident_run_manager_role(config, project_root=_Path(project_root), state_dir=state_dir)
    except ImportError:
        resident_role = None
    if resident_role is not None and all(
        role.instance_id != resident_role.instance_id for role in config.roles
    ):
        if resident_run_manager_session_mode(config) == "dedicated":
            resident_tmux = TmuxSession(session_name=resident_run_manager_tmux_session(config), dry_run=dry_run, layout=WindowPerRoleLayout(), socket_path=socket_path, remain_on_exit=(socket_path is not None))
            by_role[resident_role.instance_id] = TmuxTransport(resident_tmux, project_root=_Path(project_root), state_dir=state_dir)
        else:
            by_role[resident_role.instance_id] = tmux_transport
    return CompositeTransport(by_role)


def transport_error_diagnostics(exc: BaseException) -> dict[str, object]:
    """Return structured diagnostics attached by transport failures."""
    out: dict[str, object] = {}
    backend = str(getattr(exc, "backend", "") or "")
    if backend:
        out["backend"] = backend
    current_command = str(getattr(exc, "current_command", "") or "")
    if current_command:
        out["current_command"] = current_command
    dead_reason = str(getattr(exc, "dead_reason", "") or "")
    if dead_reason:
        out["dead_reason"] = dead_reason
    probe = getattr(exc, "process_probe", None)
    if isinstance(probe, dict) and probe:
        out["process_probe"] = probe
    failure_class = str(getattr(exc, "failure_class", "") or "")
    if failure_class:
        out["failure_class"] = failure_class
    for key in (
        "pane_alive",
        "input_not_sent",
        "interactive_prompt_marker",
        "last_screen_excerpt",
        "launch_attempts",
        "requested_timeout_seconds",
        "effective_timeout_seconds",
        "shell_submit_attempts",
    ):
        value = getattr(exc, key, None)
        if value is not None and (value != "" or key == "last_screen_excerpt"):
            out[key] = value
    return out


def transport_readiness_error(
    transport: object,
    role_name: str,
    *,
    backend: str = "",
) -> TmuxError:
    """Build one structured error from the transport's last ready probe."""

    getter = getattr(transport, "readiness_diagnostics", None)
    diagnostics: dict[str, object] = {}
    if callable(getter):
        try:
            raw = getter(role_name)
            if isinstance(raw, dict):
                diagnostics = dict(raw)
        except Exception:
            pass
    if backend and not diagnostics.get("backend"):
        diagnostics["backend"] = backend
    diagnostics.setdefault("failure_class", "provider_ready_unproven")
    return build_tmux_readiness_error(role_name, diagnostics)


def _command_contains_executable(command: str, executable: str) -> bool:
    try:
        tokens = shlex.split(command) if command else []
    except ValueError:
        tokens = command.split()
    if not tokens:
        return False
    needle = executable.lower()
    for token in tokens:
        leaf = token.rsplit("/", 1)[-1].lower()
        if leaf == needle:
            return True
    return False
