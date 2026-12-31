"""Herdr 0.8 public CLI/NDJSON adapter for Web terminal sessions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Protocol, Sequence

from zf.web.terminal_backend import (
    HerdrProjectRuntime,
    HerdrTerminalResource,
    TerminalAgent,
    TerminalBridgeSpec,
    TerminalCapability,
    TerminalRuntimeError,
)
from zf.web.terminal_environment import terminal_subprocess_env


class CommandRunner(Protocol):
    def run(self, argv: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess[str]: ...

    def spawn(self, argv: Sequence[str]) -> subprocess.Popen[bytes]: ...


class SubprocessCommandRunner:
    def run(self, argv: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv),
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            env=terminal_subprocess_env(),
        )

    def spawn(self, argv: Sequence[str]) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=terminal_subprocess_env(),
        )


def _version_tuple(raw: str) -> tuple[int, int, int] | None:
    match = re.search(
        r"(?:^|\s)v?(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9._-]+)?(?:\s|$)",
        raw.strip(),
    )
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


class HerdrTerminalBackend:
    def __init__(
        self,
        binary: str = "herdr",
        *,
        minimum_version: str = "0.8.0",
        runner: CommandRunner | None = None,
    ) -> None:
        self.binary = binary
        self.minimum_version = minimum_version
        self.runner = runner or SubprocessCommandRunner()

    def _global(self, *args: str) -> list[str]:
        return [self.binary, *args]

    def _session(self, session_name: str, *args: str) -> list[str]:
        return [self.binary, "--session", session_name, *args]

    def _run(self, argv: Sequence[str], *, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
        try:
            return self.runner.run(argv, timeout=timeout)
        except FileNotFoundError as exc:
            raise TerminalRuntimeError(
                "herdr_unavailable",
                f"Herdr binary is unavailable: {Path(self.binary).name}",
                status_code=503,
            ) from exc
        except OSError as exc:
            raise TerminalRuntimeError(
                "herdr_unavailable",
                f"Herdr command could not start: {Path(self.binary).name}",
                status_code=503,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise TerminalRuntimeError(
                "herdr_timeout",
                f"Herdr command timed out after {timeout:g}s",
                status_code=503,
            ) from exc

    def _run_json(
        self,
        argv: Sequence[str],
        *,
        timeout: float = 15.0,
        allowed_error_codes: frozenset[str] = frozenset(),
    ) -> dict[str, object]:
        completed = self._run(argv, timeout=timeout)
        candidates = (
            (completed.stdout,)
            if completed.returncode == 0
            else (completed.stdout, completed.stderr)
        )
        value: object = None
        parsed = False
        raw = ""
        for text in candidates:
            stripped = (text or "").strip()
            if not stripped:
                continue
            raw = raw or stripped
            try:
                value = json.loads(stripped)
                parsed = True
                break
            except json.JSONDecodeError:
                continue
        if not parsed:
            if completed.returncode != 0:
                raise TerminalRuntimeError(
                    "herdr_command_failed",
                    (completed.stderr or completed.stdout or "Herdr command failed").strip(),
                    status_code=503,
                )
            raise TerminalRuntimeError(
                "herdr_protocol_error",
                "Herdr command did not return JSON",
                status_code=502,
            )
        if not isinstance(value, dict):
            raise TerminalRuntimeError(
                "herdr_protocol_error", "Herdr response must be an object", status_code=502
            )
        error = value.get("error")
        error_code = str(error.get("code") or "") if isinstance(error, dict) else ""
        if error_code in allowed_error_codes:
            return value
        if completed.returncode != 0:
            raise TerminalRuntimeError(
                "herdr_command_failed",
                raw or "Herdr command failed",
                status_code=503,
            )
        if error:
            raise TerminalRuntimeError(
                "herdr_command_failed", json.dumps(error, ensure_ascii=False), status_code=503
            )
        return value

    @staticmethod
    def _nested_text(value: dict[str, object], *path: str) -> str:
        current: object = value
        for key in path:
            if not isinstance(current, dict):
                return ""
            current = current.get(key)
        return str(current or "")

    def probe(self) -> TerminalCapability:
        resolved = self.binary
        if not os.path.isabs(resolved):
            found = shutil.which(resolved)
            if found is None:
                return TerminalCapability(
                    available=False,
                    binary=self.binary,
                    reason=f"Herdr binary is unavailable: {Path(self.binary).name}",
                )
            resolved = found
        elif not Path(resolved).is_file() or not os.access(resolved, os.X_OK):
            return TerminalCapability(
                available=False,
                binary=resolved,
                reason="configured Herdr path is not an executable file",
            )
        try:
            version_result = self._run(self._global("--version"), timeout=5.0)
            version_text = (version_result.stdout or version_result.stderr).strip()
            actual = _version_tuple(version_text)
            required = _version_tuple(self.minimum_version)
            if version_result.returncode != 0 or actual is None or required is None:
                return TerminalCapability(
                    available=False,
                    binary=resolved,
                    version=version_text,
                    reason="unable to parse Herdr version",
                )
            if actual < required:
                return TerminalCapability(
                    available=False,
                    binary=resolved,
                    version=".".join(map(str, actual)),
                    reason=f"Herdr >= {self.minimum_version} is required",
                )
            # These independent read-only checks are needed before the first
            # terminal can open. Preserve each capability’s existing validation.
            probes = [
                self._global("api", "schema", "--json"),
                self._global("terminal", "session", "observe", "--help"),
                self._global("terminal", "session", "control", "--help"),
                self._global("tab", "rename", "--help"),
            ]
            with ThreadPoolExecutor(max_workers=len(probes)) as pool:
                schema, observe, control, tab_rename = pool.map(
                    lambda argv: self._run(argv, timeout=5.0), probes
                )
        except TerminalRuntimeError as exc:
            return TerminalCapability(
                available=False,
                binary=resolved,
                reason=str(exc),
            )
        try:
            schema_value = json.loads(schema.stdout)
        except json.JSONDecodeError:
            schema_value = None
        schema_available = schema.returncode == 0 and isinstance(schema_value, dict)
        observe_bridge = observe.returncode == 0
        control_bridge = control.returncode == 0
        tab_rename_available = tab_rename.returncode == 0
        available = schema_available and observe_bridge and control_bridge
        return TerminalCapability(
            available=available,
            binary=resolved,
            version=".".join(map(str, actual)),
            schema_available=schema_available,
            observe_bridge=observe_bridge,
            control_bridge=control_bridge,
            mouse=control_bridge and actual >= (0, 9, 2),
            tab_rename=tab_rename_available,
            reason="" if available else "Herdr terminal bridge capability probe failed",
        )

    def ensure_project_runtime(self, session_name: str) -> HerdrProjectRuntime:
        response = self._run_json(
            self._session(session_name, "workspace", "list"),
            timeout=3.0,
            allowed_error_codes=frozenset({"server_not_running"}),
        )
        if not response.get("error"):
            return HerdrProjectRuntime(session_name=session_name)
        try:
            process = self.runner.spawn(self._session(session_name, "server"))
        except OSError as exc:
            raise TerminalRuntimeError(
                "herdr_unavailable",
                f"Herdr binary is unavailable: {Path(self.binary).name}",
                status_code=503,
            ) from exc
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                status = self._run(
                    self._session(session_name, "workspace", "list"),
                    timeout=min(2.0, max(deadline - time.monotonic(), 0.01)),
                )
            except TerminalRuntimeError as exc:
                if exc.code != "herdr_timeout":
                    raise
                # A cold sandbox may accept the socket before the server answers.
                # Retry only within the existing startup deadline, without spawning again.
                status = None
            if status is not None and status.returncode == 0:
                return HerdrProjectRuntime(session_name=session_name, server_pid=process.pid)
            if process.poll() is not None:
                break
            time.sleep(0.05)
        raise TerminalRuntimeError(
            "herdr_server_start_failed",
            f"Herdr named session {session_name!r} did not become ready",
            status_code=503,
        )

    def create_terminal(
        self,
        *,
        runtime: HerdrProjectRuntime,
        workspace_id: str,
        project_root: Path,
        label: str,
        agent_name: str,
        provider_kind: str,
        provider_args: tuple[str, ...],
        start_timeout_seconds: int,
    ) -> HerdrTerminalResource:
        if workspace_id:
            response = self._run_json(
                self._session(
                    runtime.session_name,
                    "tab",
                    "create",
                    "--workspace",
                    workspace_id,
                    "--cwd",
                    str(project_root),
                    "--label",
                    label,
                    "--no-focus",
                )
            )
            tab_id = self._nested_text(response, "result", "tab", "tab_id")
            pane_id = self._nested_text(response, "result", "root_pane", "pane_id")
        else:
            response = self._run_json(
                self._session(
                    runtime.session_name,
                    "workspace",
                    "create",
                    "--cwd",
                    str(project_root),
                    "--label",
                    "ZaoFu Web Terminal",
                    "--no-focus",
                )
            )
            workspace_id = self._nested_text(
                response, "result", "workspace", "workspace_id"
            )
            tab_id = self._nested_text(response, "result", "tab", "tab_id")
            pane_id = self._nested_text(response, "result", "root_pane", "pane_id")
        if not workspace_id or not tab_id or not pane_id:
            raise TerminalRuntimeError(
                "herdr_protocol_error",
                "Herdr create response omitted workspace/tab/pane identity",
                status_code=502,
            )
        launch_mode = "agent_kind"
        try:
            start_argv = self._session(
                runtime.session_name,
                "agent",
                "start",
                agent_name,
                "--kind",
                provider_kind,
                "--pane",
                pane_id,
                "--timeout",
                str(start_timeout_seconds * 1000),
            )
            if provider_args:
                start_argv = (*start_argv, "--", *provider_args)
            agent = self._run_json(
                start_argv,
                timeout=start_timeout_seconds + 5,
                allowed_error_codes=frozenset({
                    "agent_not_ready",
                    "unsupported_agent_kind",
                    "unknown_agent_kind",
                    "invalid_kind",
                }),
            )
            error = agent.get("error")
            err_code = str(error.get("code") or "") if isinstance(error, dict) else ""
            if err_code in {"unsupported_agent_kind", "unknown_agent_kind", "invalid_kind"}:
                resource = self._launch_managed_pane_fallback(
                    runtime=runtime,
                    workspace_id=workspace_id,
                    tab_id=tab_id,
                    pane_id=pane_id,
                    agent_name=agent_name,
                    provider_kind=provider_kind,
                    provider_args=provider_args,
                )
                return resource
            if err_code == "agent_not_ready":
                # Herdr deliberately keeps a startup-blocked TUI alive and
                # named so a human controller can complete trust/onboarding.
                # Resolve the exact resource instead of treating that useful
                # interactive state as a provider crash.
                agent = self._run_json(
                    self._session(
                        runtime.session_name,
                        "agent",
                        "get",
                        agent_name,
                    )
                )
            terminal_id = self._nested_text(agent, "result", "agent", "terminal_id")
            if not terminal_id:
                raise TerminalRuntimeError(
                    "herdr_protocol_error",
                    "Herdr agent start response omitted terminal identity",
                    status_code=502,
                )
            resolved_pane_id = self._nested_text(agent, "result", "agent", "pane_id")
            resolved_name = self._nested_text(agent, "result", "agent", "name")
            if (resolved_pane_id and resolved_pane_id != pane_id) or (
                resolved_name and resolved_name != agent_name
            ):
                raise TerminalRuntimeError(
                    "herdr_protocol_error",
                    "Herdr blocked agent identity did not match the created terminal",
                    status_code=502,
                )
        except TerminalRuntimeError:
            # Topology was created before the provider readiness gate.  Close
            # only that exact tab so a failed binary/credential cannot leave an
            # unregistered shell resource behind.
            try:
                self._run(
                    self._session(runtime.session_name, "tab", "close", tab_id),
                    timeout=5.0,
                )
            except TerminalRuntimeError:
                pass
            raise
        result = agent.get("result")
        metadata = self._agent_metadata(
            result.get("agent") if isinstance(result, dict) else None
        )
        native_id = ""
        native_source = ""
        if metadata and metadata.name == agent_name and metadata.provider == provider_kind:
            native_id = metadata.native_id
            native_source = metadata.native_session_source
        return HerdrTerminalResource(
            workspace_id=workspace_id,
            tab_id=tab_id,
            pane_id=pane_id,
            terminal_id=terminal_id,
            agent_name=agent_name,
            native_id=native_id,
            native_session_source=native_source,
            launch_mode=launch_mode,
        )

    def _launch_managed_pane_fallback(
        self,
        *,
        runtime: HerdrProjectRuntime,
        workspace_id: str,
        tab_id: str,
        pane_id: str,
        agent_name: str,
        provider_kind: str,
        provider_args: tuple[str, ...],
    ) -> HerdrTerminalResource:
        """Controlled `exec` launch in Herdr 0.9.5 when native kind is unavailable.

        Never returns an empty interactive shell: verifies the binary exists locally,
        execs the fixed argv, and verifies foreground process identity via
        `pane process-info` before admitting the terminal.
        """
        import shlex
        from zf.core.config.provider_registry import get_provider_descriptor, resolve_cli_binary

        desc = get_provider_descriptor(provider_kind)
        if desc is None or not desc.herdr_managed_pane_fallback:
            raise TerminalRuntimeError(
                "herdr_kind_unsupported",
                f"Herdr does not support provider kind {provider_kind!r}",
                status_code=409,
            )
        binary = resolve_cli_binary(desc)
        if not binary:
            raise TerminalRuntimeError(
                "terminal_provider_unavailable",
                f"CLI executable for {desc.label} is not installed on this host",
                status_code=503,
            )
        argv = [binary, *desc.tui_launch_args, *provider_args]
        cmd_line = "exec " + " ".join(shlex.quote(arg) for arg in argv) + "\n"
        sent = self._run(
            self._session(runtime.session_name, "pane", "send-text", pane_id, cmd_line),
            timeout=5.0,
        )
        if sent.returncode != 0:
            raise TerminalRuntimeError(
                "herdr_managed_pane_launch_failed",
                (sent.stderr or sent.stdout or "failed to launch managed pane command").strip(),
                status_code=503,
            )
        proc = self._run_json(
            self._session(runtime.session_name, "pane", "process-info", pane_id),
            timeout=5.0,
        )
        result = proc.get("result") if isinstance(proc.get("result"), dict) else {}
        fg = result.get("foreground_processes") if isinstance(result, dict) else None
        fg_text = json.dumps(fg or result, ensure_ascii=False).lower()
        markers = tuple(m.lower() for m in (desc.process_markers or (Path(binary).name,)))
        if not any(marker in fg_text for marker in markers):
            raise TerminalRuntimeError(
                "herdr_managed_pane_unverified",
                f"Managed pane did not verify foreground {desc.label} process (refusing empty shell)",
                status_code=503,
            )
        return HerdrTerminalResource(
            workspace_id=workspace_id,
            tab_id=tab_id,
            pane_id=pane_id,
            terminal_id=pane_id,
            agent_name=agent_name,
            launch_mode="managed_pane_exec",
        )

    @staticmethod
    def _agent_metadata(row: object) -> TerminalAgent | None:
        if not isinstance(row, dict) or not row.get("terminal_id"):
            return None
        provider = str(row.get("agent") or "").lower()
        ref = row.get("agent_session")
        native_id = ""
        native_source = ""
        if isinstance(ref, dict) and ref.get("kind") in {"id", "conversation_id", "session_id"}:
            source = str(ref.get("source") or "").strip()
            ref_agent = str(ref.get("agent") or "").strip().lower()
            value = ref.get("value")
            if (
                isinstance(value, str)
                and value.strip()
                and source.startswith("herdr:")
                and (not ref_agent or ref_agent == provider)
            ):
                if provider == "codex":
                    if source == "herdr:codex" and re.fullmatch(
                        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value, re.I
                    ):
                        native_id = value
                        native_source = source
                else:
                    native_id = value.strip()
                    native_source = source
        status = row.get("agent_status")
        return TerminalAgent(
            str(row["terminal_id"]),
            str(row.get("name") or ""),
            provider,
            status if status in ("working", "blocked", "idle", "done") else "",
            native_id,
            native_source,
        )

    def list_agents(self, runtime: HerdrProjectRuntime) -> list[TerminalAgent]:
        response = self._run_json(
            self._session(runtime.session_name, "agent", "list"), timeout=3
        )
        result = response.get("result")
        rows = result.get("agents") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            raise TerminalRuntimeError(
                "herdr_protocol_error",
                "Herdr agent list omitted agents",
                status_code=502,
            )
        return [
            agent for row in rows if (agent := self._agent_metadata(row)) is not None
        ]

    def terminal_exists(self, *, runtime: HerdrProjectRuntime, tab_id: str) -> bool:
        response = self._run_json(
            self._session(runtime.session_name, "tab", "get", tab_id),
            allowed_error_codes=frozenset({"tab_not_found"}),
        )
        return not response.get("error")

    def stop_terminal(self, *, runtime: HerdrProjectRuntime, tab_id: str) -> None:
        completed = self._run(self._session(runtime.session_name, "tab", "close", tab_id))
        if completed.returncode != 0:
            raw_out = (completed.stdout or "").strip()
            raw_err = (completed.stderr or "").strip()
            for raw in (raw_out, raw_err):
                try:
                    decoded = json.loads(raw) if raw else None
                except json.JSONDecodeError:
                    decoded = None
                if isinstance(decoded, dict):
                    err = decoded.get("error")
                    if isinstance(err, dict) and str(err.get("code") or "") in {
                        "tab_not_found",
                        "server_not_running",
                    }:
                        return
            reason = (raw_err or raw_out or "Herdr tab close failed").strip()
            raise TerminalRuntimeError("herdr_stop_failed", reason, status_code=503)

    def rename_terminal(
        self,
        *,
        runtime: HerdrProjectRuntime,
        tab_id: str,
        title: str,
    ) -> None:
        completed = self._run(
            self._session(runtime.session_name, "tab", "rename", tab_id, title)
        )
        if completed.returncode != 0:
            reason = (completed.stderr or completed.stdout or "Herdr tab rename failed").strip()
            raise TerminalRuntimeError("herdr_rename_failed", reason, status_code=503)

    def bridge_spec(
        self,
        *,
        runtime: HerdrProjectRuntime,
        target: str,
        mode: str,
        takeover: bool,
        cols: int,
        rows: int,
    ) -> TerminalBridgeSpec:
        if mode not in {"observe", "control"}:
            raise TerminalRuntimeError("invalid_attachment_mode", f"invalid mode: {mode}")
        argv = self._session(
            runtime.session_name,
            "terminal",
            "session",
            mode,
            target,
        )
        if mode == "control" and takeover:
            argv.append("--takeover")
        argv.extend(("--cols", str(cols), "--rows", str(rows)))
        return TerminalBridgeSpec(argv=tuple(argv), mode=mode, cols=cols, rows=rows)
