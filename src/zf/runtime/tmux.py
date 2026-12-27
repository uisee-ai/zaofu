"""Tmux session management for ZaoFu agent harness."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from zf.runtime.tmux_socket import (
    DEFAULT_TMUX_CONFIG_FILE,
    OWNER_PID_FILENAME,
    is_tmux_target_gone,
    is_transient_tmux_os_error,
    write_owner_claim,
)

if TYPE_CHECKING:  # pragma: no cover
    from zf.runtime.tmux_layout import TmuxLayout


_SEND_KEYS_CHUNK_CHARS = 4096
_TRANSIENT_RETRY_DELAYS = (0.1, 0.25)
_TMUX_SPECIAL_KEY_NAMES = frozenset({
    "Enter", "Escape", "Tab", "BTab", "Space", "BSpace",
    "Up", "Down", "Left", "Right", "Home", "End", "PPage", "NPage",
})


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x1b\[\?[0-9;]*[A-Za-z]|\x1b\][^\x07]*\x07")

# O-1 (doc 78 ops): vars that bind a tmux client to a nested server/pane.
_NESTED_TMUX_VARS = ("TMUX", "TMUX_PANE")

# tmux only refreshes variables named by its global update-environment option
# when a client creates a session on an existing server. Keep this allowlist
# provider-scoped: values travel through the tmux client protocol and never
# enter command_log or pane command lines.
_PROVIDER_UPDATE_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "CLAUDE_CODE_MAX_CONTEXT_TOKENS",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "ENABLE_TOOL_SEARCH",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ZF_CPA_CODEX_URL",
    "ZF_CPA_CLAUDE_URL",
    "OPENAI_ORG_ID",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_BASE_URL",
    "DSH_HOME",
    "DSH_PROFILE",
    "DSH_CONFIG_DIR",
    "QODER_API_KEY",
    "QODER_BASE_URL",
    "QODER_HOME",
    "QODER_CONFIG_DIR",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "ANTIGRAVITY_HOME",
    "AGY_HOME",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
)


def tmux_env(base: "dict[str, str] | None" = None) -> dict[str, str]:
    """Return an environment with nested-tmux vars stripped.

    When the watcher/orchestrator runs inside a tmux pane (e.g. launched via a
    background runner that inherits TMUX/TMUX_PANE), tmux treats every `tmux`
    subprocess as a nested client bound to the caller's pane/server. new-session
    warns/refuses and `-t <session>` can resolve against the wrong server →
    "can't find session" and the harness freezes. Stripping TMUX/TMUX_PANE makes
    each command operate on the default server and target the harness's own
    named session deterministically. Always returns a fresh dict (callers may
    mutate it without affecting the source).
    """
    env = dict(os.environ if base is None else base)
    for var in _NESTED_TMUX_VARS:
        env.pop(var, None)
    private_root = env.get("TMUX_TMPDIR")
    if private_root is not None and (
        not private_root or not Path(private_root).is_dir()
        or not os.access(private_root, os.W_OK | os.X_OK)
    ):
        # tmux silently falls back to /tmp when this directory is missing.
        # A requested isolation boundary must fail before any server command.
        raise TmuxError("TMUX_TMPDIR must name an existing writable directory")
    return env


class TmuxError(Exception):
    pass


class TmuxTargetGoneError(TmuxError):
    """Raised when tmux stderr proves the server, session, or pane is gone."""


class TmuxTransientError(TmuxError):
    """Raised on transient host resource failures or command timeouts."""


@dataclass(frozen=True)
class PaneStatus:
    """Structured pane liveness and exit metadata (supports remain-on-exit)."""

    alive: bool
    dead: bool
    pane_pid: str = ""
    dead_status: int | None = None
    dead_signal: int | None = None
    current_command: str = ""


@dataclass(frozen=True)
class TmuxTerminationResult:
    """Outcome of a controlled tmux pane/window shutdown."""

    target: str
    pane_pid: str = ""
    term_sent: bool = False
    kill_sent: bool = False
    hard_killed: bool = False
    alive_after_term: bool = False
    alive_after_kill: bool = False


class TmuxSession:
    """Manage a tmux session for the harness.

    In dry_run mode, commands are recorded but not executed.

    ``layout`` (1206 Phase A) controls window/pane placement. Defaults
    to ``WindowPerRoleLayout`` which preserves the legacy one-window-
    per-role semantics; pass ``PaneGridLayout`` to collapse all roles
    into panes of a single window (Phase B activates that path).
    """

    def __init__(
        self,
        session_name: str = "zf",
        dry_run: bool = False,
        layout: "TmuxLayout | None" = None,
        *,
        socket_path: Path | str | None = None,
        config_file: str | None = None,
        remain_on_exit: bool = False,
    ) -> None:
        self.session_name = session_name
        self.dry_run = dry_run
        self.command_log: list[str] = []
        self.socket_path: Path | None = Path(socket_path) if socket_path else None
        self.config_file: str | None = (
            config_file
            if config_file is not None
            else (DEFAULT_TMUX_CONFIG_FILE if self.socket_path is not None else None)
        )
        self.remain_on_exit = bool(remain_on_exit)
        # Lazy import to avoid a circular import at module load time —
        # tmux_layout itself imports TmuxSession for type hints.
        if layout is None:
            from zf.runtime.tmux_layout import WindowPerRoleLayout
            layout = WindowPerRoleLayout()
        self.layout = layout

    # -- helpers --

    def tmux_prefix(self, *, include_config: bool = False) -> list[str]:
        """Return base tmux argv prefix, injecting `-S <socket>` in private mode."""
        if self.socket_path is None:
            return ["tmux"]
        prefix = ["tmux", "-S", str(self.socket_path)]
        if include_config and self.config_file:
            prefix.extend(["-f", self.config_file])
        return prefix

    def _run(self, args: list[str], *, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
        exec_args = (
            [*self.tmux_prefix(include_config=True), *args[1:]]
            if self.socket_path is not None and args and args[0] == "tmux"
            else list(args)
        )
        cmd_str = " ".join(exec_args)
        self.command_log.append(cmd_str)

        if self.dry_run:
            return subprocess.CompletedProcess(exec_args, 0, stdout="", stderr="")

        from zf.runtime.tmux_launch_environment import credential_pane_command, pane_credential_key

        env = tmux_env()
        script = None
        if args[1] in {"new-window", "split-window"} and (key := pane_credential_key.get()):
            script = credential_pane_command(args, key, env.get(key, ""))
            exec_args = [*self.tmux_prefix(), "source-file", "-"]
        if "new-session" in args:
            from zf.runtime.provider_credentials import credential_variable, operator_homes, selected_provider

            # A server's first session would otherwise retain the initial custom secret.
            for home in operator_homes():
                key = credential_variable(selected_provider(home)[1])
                if key and key not in _PROVIDER_UPDATE_ENV_KEYS:
                    env.pop(key, None)
        attempts = len(_TRANSIENT_RETRY_DELAYS) + 1
        for attempt in range(attempts):
            try:
                return subprocess.run(
                    exec_args,
                    capture_output=capture or script is not None,
                    **({"input": script} if script is not None else {}),
                    text=True,
                    timeout=10,
                    check=check,
                    env=env,
                )
            except subprocess.CalledProcessError as e:
                detail = e.stderr or ""
                if script is not None:
                    error = TmuxTargetGoneError if is_tmux_target_gone(detail) else TmuxError
                    raise error(f"tmux credential-bound pane creation failed: {cmd_str}") from None
                if is_tmux_target_gone(detail):
                    raise TmuxTargetGoneError(
                        f"tmux command failed: {cmd_str}\n{detail}"
                    ) from e
                raise TmuxError(f"tmux command failed: {cmd_str}\n{detail}") from e
            except subprocess.TimeoutExpired as e:
                raise TmuxTransientError(f"tmux command timed out: {cmd_str}") from e
            except OSError as e:
                if is_transient_tmux_os_error(e) and attempt < len(_TRANSIENT_RETRY_DELAYS):
                    time.sleep(_TRANSIENT_RETRY_DELAYS[attempt])
                    continue
                if is_transient_tmux_os_error(e):
                    raise TmuxTransientError(
                        f"tmux process start failed transiently: {cmd_str} ({e})"
                    ) from e
                raise TmuxError(f"tmux process start failed: {cmd_str} ({e})") from e
        raise TmuxTransientError(f"tmux command exhausted retries: {cmd_str}")

    def _target(self, window: str) -> str:
        # 1206 Phase B: route through layout so pane_grid sends commands
        # to ``session:window.pane_idx`` while window_per_role keeps the
        # historical ``session:window`` form.
        return self.layout.address(self, window)

    # -- session lifecycle --

    def create_session(self) -> None:
        if self.socket_path is not None and not self.dry_run:
            self.socket_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_owner_claim(self.socket_path.parent)
        server_ready = self._ensure_provider_update_environment()
        if self.remain_on_exit:
            self._run([
                "tmux",
                "set-option", "-gq", "remain-on-exit", "on", ";",
                "set-option", "-sq", "exit-empty", "off", ";",
                "new-session",
                "-d", "-s", self.session_name,
                "-x", "200", "-y", "50",
            ])
        else:
            self._run([
                "tmux", "new-session",
                "-d", "-s", self.session_name,
                "-x", "200", "-y", "50",
            ])
        if not server_ready:
            # With no prior server the first session inherits the full caller
            # environment. Register the allowlist now so later sessions on
            # that same server also refresh provider values from their client.
            self._ensure_provider_update_environment()

    def _ensure_provider_update_environment(self) -> bool:
        result = self._run(
            ["tmux", "show-options", "-gv", "update-environment"],
            check=False,
            capture=True,
        )
        if result.returncode != 0:
            return False
        current = [item for item in result.stdout.split() if item]
        known = {item.lstrip("-").split("=", 1)[0] for item in current}
        merged = [
            *current,
            *(key for key in _PROVIDER_UPDATE_ENV_KEYS if key not in known),
        ]
        if merged != current:
            self._run([
                "tmux",
                "set-option",
                "-g",
                "update-environment",
                " ".join(merged),
            ])
        return True

    def kill_session(self) -> None:
        if not self.dry_run:
            panes = self._run(
                ["tmux", "list-panes", "-s", "-t", f"={self.session_name}", "-F", "#{pane_pid}"],
                check=False,
                capture=True,
            )
            if panes.returncode == 0 and panes.stdout.strip():
                pane_pids = [
                    line.strip()
                    for line in panes.stdout.splitlines()
                    if line.strip().isdigit() and int(line.strip()) > 1
                ]
                if pane_pids:
                    self._terminate_pane_pids(pane_pids)
        self._run(["tmux", "kill-session", "-t", f"={self.session_name}"], check=False)
        if self.socket_path is not None and not self.dry_run:
            # With `exit-empty off` (remain-on-exit mode), killing the last
            # session would otherwise leave an idle private tmux server behind.
            remaining = self._run(
                ["tmux", "list-sessions", "-F", "#{session_name}"],
                check=False,
                capture=True,
            )
            if remaining.returncode != 0 or not remaining.stdout.strip():
                self.kill_server()

    def _signal_owned_processes(self, processes: list[object], sig: signal.Signals) -> bool:
        """Signal verified descendant/foreground processes by group (when leader) and pid."""
        sent = False
        signalled_groups: set[int] = set()
        for proc in processes:
            pid = int(getattr(proc, "pid", 0) or 0)
            group = int(getattr(proc, "group", 0) or 0)
            if pid <= 1:
                continue
            if group > 1 and group == pid and group not in signalled_groups:
                signalled_groups.add(group)
                sent = self._send_signal(group, sig, process_group=True) or sent
            sent = self._send_signal(pid, sig, process_group=False) or sent
        return sent

    def _terminate_pane_pids(
        self,
        pane_pids: list[str],
        *,
        grace_seconds: float = 1.5,
        poll_interval: float = 0.1,
    ) -> None:
        """Gracefully terminate foreground & descendant processes before destroying a session.

        Provider CLIs such as `agy` ignore SIGHUP from `tmux kill-session` and
        would otherwise survive reparented to PID 1.
        """
        from zf.runtime.tmux_foreground import (
            descendant_processes,
            foreground_process,
            process_alive,
        )

        tracked: dict[int, object] = {}
        for pane_pid in pane_pids:
            fg = foreground_process(pane_pid)
            if fg is not None:
                tracked[fg.pid] = fg
            for desc in descendant_processes(pane_pid):
                tracked.setdefault(desc.pid, desc)

        ordered = list(tracked.values())
        self._signal_owned_processes(ordered, signal.SIGTERM)
        for pane_pid in pane_pids:
            self._signal_pane_process_group(pane_pid, "TERM")

        if ordered and grace_seconds > 0:
            deadline = time.monotonic() + grace_seconds
            while time.monotonic() < deadline:
                if not any(process_alive(proc) for proc in ordered):
                    break
                time.sleep(max(poll_interval, 0.02))

        survivors = [proc for proc in ordered if process_alive(proc)]
        if survivors:
            self._signal_owned_processes(survivors, signal.SIGKILL)
            for pane_pid in pane_pids:
                self._signal_pane_process_group(pane_pid, "KILL")
            kill_deadline = time.monotonic() + 0.5
            while time.monotonic() < kill_deadline:
                if not any(process_alive(proc) for proc in survivors):
                    break
                time.sleep(0.05)

    def kill_server(self) -> None:
        """Stop this session's private tmux server and clean up its socket."""
        if self.socket_path is None:
            return
        self._run(["tmux", "kill-server"], check=False)
        if not self.dry_run:
            try:
                self.socket_path.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                (self.socket_path.parent / OWNER_PID_FILENAME).unlink(missing_ok=True)
            except OSError:
                pass

    def has_session(self) -> bool:
        if self.dry_run:
            return False
        result = self._run(
            ["tmux", "has-session", "-t", f"={self.session_name}"],
            check=False,
            capture=True,
        )
        return result.returncode == 0

    # -- window management --

    def create_window(self, name: str) -> None:
        self._run([
            "tmux", "new-window",
            "-t", self.session_name,
            "-n", name,
        ])

    def kill_window(self, name: str) -> None:
        # 1206 Phase B: under pane_grid, individual roles share one
        # window — tearing down the whole window would take everyone
        # down. Route to kill-pane when layout says the slot is a pane.
        target = self.layout.resolve(self, name)
        if target.pane is not None:
            self.layout.kill_slot(self, target, instance_id=name)
        else:
            self._run(
                ["tmux", "kill-window", "-t", target.address()],
                check=False,
            )

    def terminate_window(
        self,
        name: str,
        *,
        grace_seconds: float = 2.0,
        poll_interval: float = 0.1,
    ) -> TmuxTerminationResult:
        """Best-effort controlled shutdown for a role slot.

        The normal respawn/cancel path should give the foreground worker a
        chance to exit before the pane is destroyed. We signal the proven
        foreground group and pane group, escalate after the grace window, then
        issue the existing hard tmux teardown to keep layout bookkeeping
        consistent even if the process already exited.
        """
        if self.layout.role_absence_confirmed(self, name):
            return TmuxTerminationResult(target=f"{self.session_name}:{name}")
        target = self.layout.resolve(self, name)
        if not self.layout.target_owned_by(self, target, name):
            raise TmuxError(
                f"refusing to terminate {name!r}: tmux target "
                f"{target.address()!r} does not prove role ownership"
            )
        pane_pid = self._pane_pid_for_target(target)
        from zf.runtime.tmux_foreground import (
            descendant_processes,
            foreground_process,
            process_alive,
            same_process_group,
        )

        foreground = None if self.dry_run else foreground_process(pane_pid)
        descendants = [] if self.dry_run else descendant_processes(pane_pid)

        def foreground_alive() -> bool:
            return foreground is not None and same_process_group(foreground)

        def descendants_alive() -> list[object]:
            return [proc for proc in descendants if process_alive(proc)]

        foreground_term = foreground_alive() and self._send_signal(
            foreground.pid, signal.SIGTERM, process_group=True,
        )
        desc_term = self._signal_owned_processes(descendants_alive(), signal.SIGTERM)
        term_sent = self._signal_pane_process_group(pane_pid, "TERM")
        alive_after_term = not self._wait_until_target_gone(
            target,
            timeout_seconds=grace_seconds,
            poll_interval=poll_interval,
        )
        alive_after_term = alive_after_term or foreground_alive() or bool(descendants_alive())
        kill_sent = False
        alive_after_kill = alive_after_term
        if alive_after_term:
            foreground_kill = foreground_alive() and self._send_signal(
                foreground.pid, signal.SIGKILL, process_group=True,
            )
            desc_kill = self._signal_owned_processes(descendants_alive(), signal.SIGKILL)
            kill_sent = self._signal_pane_process_group(pane_pid, "KILL")
            kill_sent = kill_sent or foreground_kill or desc_kill
            alive_after_kill = not self._wait_until_target_gone(
                target,
                timeout_seconds=min(max(poll_interval, 0.0), 0.5),
                poll_interval=poll_interval,
            )
            alive_after_kill = alive_after_kill or foreground_alive() or bool(descendants_alive())

        self._hard_kill_target(target, instance_id=name)
        return TmuxTerminationResult(
            target=target.address(),
            pane_pid=pane_pid,
            term_sent=term_sent or foreground_term or desc_term,
            kill_sent=kill_sent,
            hard_killed=True,
            alive_after_term=alive_after_term,
            alive_after_kill=alive_after_kill,
        )

    def _hard_kill_target(self, target: object, *, instance_id: str) -> None:
        pane = getattr(target, "pane", None)
        if pane is not None:
            self.layout.kill_slot(  # type: ignore[arg-type]
                self,
                target,
                instance_id=instance_id,
            )
            return
        address = target.address()  # type: ignore[attr-defined]
        self._run(["tmux", "kill-window", "-t", address], check=False)

    def _signal_pane_process_group(self, pane_pid: str, signal_name: str) -> bool:
        pid = str(pane_pid or "").strip()
        if not pid.isdigit():
            return False
        try:
            pid_int = int(pid)
            if pid_int <= 1:
                return False
        except ValueError:
            return False
        try:
            sig = getattr(signal, f"SIG{signal_name.upper()}")
        except AttributeError:
            return False

        # Use the syscall directly instead of shelling out to /usr/bin/kill.
        # The old argv form `kill -TERM -<pid>` was one missing `--` away from
        # procps parsing `-1731963` as a `-1...` option bundle and broadcasting
        # kill(-1, SIGTERM) to every uid process.
        if self._send_signal(pid_int, sig, process_group=True):
            return True
        # Some systems do not put the foreground command in the pane shell's
        # process group. Fall back to the pane process itself before hard kill.
        return self._send_signal(pid_int, sig, process_group=False)

    def _send_signal(
        self,
        pid: int,
        sig: signal.Signals,
        *,
        process_group: bool,
    ) -> bool:
        target = "killpg" if process_group else "kill"
        self.command_log.append(f"os.{target}({pid}, {sig.name})")
        if self.dry_run:
            return True
        try:
            if process_group:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False

    def _wait_until_target_gone(
        self,
        target: object,
        *,
        timeout_seconds: float,
        poll_interval: float,
    ) -> bool:
        if self.dry_run:
            return False
        deadline = time.monotonic() + max(timeout_seconds, 0.0)
        while True:
            if self.remain_on_exit:
                if not self._pane_status_for_target(target).alive:
                    return True
            elif not self._pane_pid_for_target(target):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(max(min(poll_interval, 0.5), 0.01))

    # -- pane interaction --

    def send_keys(self, window: str, text: str, *, enter: bool = True,
                  submit_key: str = "Enter",
                  submit_delay_s: float = 0.5,
                  before_submit: Callable[[], None] | None = None,
                  literal: bool = False) -> None:
        """Send text to the tmux pane, optionally followed by a submit key.

        ``enter=True`` submits via a SEPARATE ``tmux send-keys`` call
        after the text. A single ``send-keys "text" Enter`` does NOT
        work against Claude Code's multi-line TUI — the trailing Enter
        becomes a newline within the draft, not a submit. Splitting
        into two calls gives the TUI a chance to finalize the paste
        before the Enter arrives (B2 fix, test-plan 2026-04-15-2342).

        ``submit_delay_s`` inserts a short sleep between the two calls.
        B-1203-06 R-1 (2026-04-21 mixed-e2e): Codex's ratatui input
        handler loses the Enter if it arrives back-to-back with the
        paste — 500 ms of breathing room is enough to let the input
        buffer settle. Claude handles 0 ms fine but also tolerates
        the extra wait, so we apply it uniformly.

        ``submit_key`` lets the caller override the keystroke used to
        commit the draft. Both Claude and Codex accept ``Enter``; the
        parameter is exposed for future TUIs that need a different
        submit key.
        """
        target = self._target(window)
        use_literal_chunks = (
            literal
            or len(text) > _SEND_KEYS_CHUNK_CHARS
            or text.strip() in _TMUX_SPECIAL_KEY_NAMES
        )
        if use_literal_chunks:
            for start in range(0, len(text), _SEND_KEYS_CHUNK_CHARS):
                chunk = text[start : start + _SEND_KEYS_CHUNK_CHARS]
                self._run(["tmux", "send-keys", "-l", "-t", target, "--", chunk])
        else:
            self._run(["tmux", "send-keys", "-t", target, text])
        if enter:
            if submit_delay_s > 0:
                import time as _time
                _time.sleep(submit_delay_s)
            if before_submit is not None:
                before_submit()
            self._run(["tmux", "send-keys", "-t", target, submit_key])

    def clear_input(self, window: str) -> None:
        """Clear an unsubmitted provider draft without submitting it."""
        target = self._target(window)
        self._run(["tmux", "send-keys", "-t", target, "C-u"])

    def send_paste(self, window: str, text: str, *,
                   before_submit: Callable[[], None] | None = None) -> None:
        """Deliver one bracketed paste and one submit, without retrying input."""
        from uuid import uuid4

        target = self._target(window)
        buffer = "zf-dispatch-" + uuid4().hex
        self._run(["tmux", "set-buffer", "-b", buffer, "--", text])
        try:
            # The end-paste marker lets a TUI flush its paste buffer instead
            # of inferring a burst of individual keystrokes from timing.
            self._run(["tmux", "paste-buffer", "-p", "-r", "-b", buffer, "-t", target])
            if not self.dry_run:
                time.sleep(0.5)
            if before_submit is not None:
                before_submit()
            self._run(["tmux", "send-keys", "-t", target, "Enter"])
        finally:
            self._run(["tmux", "delete-buffer", "-b", buffer], check=False)

    def capture_pane(self, window: str, *, lines: int = 3000) -> str:
        target = self._target(window)
        result = self._run(
            ["tmux", "capture-pane", "-t", target, "-p", "-S", str(-lines)],
            capture=True,
        )
        return result.stdout

    def pane_status(self, window: str) -> PaneStatus:
        """Query structured pane liveness and exit metadata (supports remain-on-exit)."""
        if self.dry_run:
            return PaneStatus(alive=True, dead=False)
        target = self.layout.resolve(self, window)
        if not self.layout.target_owned_by(self, target, window):
            return PaneStatus(alive=False, dead=False)
        return self._pane_status_for_target(target)

    def _pane_status_for_target(self, target: object) -> PaneStatus:
        if self.dry_run:
            return PaneStatus(alive=True, dead=False)
        address = target.address()  # type: ignore[attr-defined]
        result = self._run(
            [
                "tmux", "display-message",
                "-p", "-t", address,
                "#{pane_dead}|#{pane_pid}|#{pane_dead_status}|#{pane_dead_signal}|#{pane_current_command}",
            ],
            check=False,
            capture=True,
        )
        if result.returncode != 0 or result.stderr.strip():
            return PaneStatus(alive=False, dead=False)
        parts = result.stdout.strip().split("|", 4)
        if len(parts) < 2:
            return PaneStatus(alive=False, dead=False)
        dead = parts[0].strip() == "1"
        raw_pid = parts[1].strip()
        pane_pid = raw_pid if raw_pid.isdigit() else ""
        dead_status = int(parts[2]) if len(parts) > 2 and parts[2].strip().lstrip("-").isdigit() else None
        dead_signal = int(parts[3]) if len(parts) > 3 and parts[3].strip().isdigit() else None
        current_command = parts[4].strip() if len(parts) > 4 else ""
        return PaneStatus(
            alive=(not dead and bool(pane_pid)),
            dead=dead,
            pane_pid=pane_pid,
            dead_status=dead_status,
            dead_signal=dead_signal,
            current_command=current_command,
        )

    def pane_alive(self, window: str) -> bool:
        if self.dry_run:
            return True
        if self.remain_on_exit:
            return self.pane_status(window).alive
        return bool(self.pane_pid(window))

    def pane_pid(self, window: str) -> str:
        if self.dry_run:
            return ""
        target = self.layout.resolve(self, window)
        if not self.layout.target_owned_by(self, target, window):
            return ""
        return self._pane_pid_for_target(target)

    def _pane_pid_for_target(self, target: object) -> str:
        if self.dry_run:
            return ""
        address = target.address()  # type: ignore[attr-defined]
        result = self._run(
            [
                "tmux", "display-message",
                "-p", "-t", address,
                "#{pane_pid}",
            ],
            check=False,
            capture=True,
        )
        if result.returncode != 0 or result.stderr.strip():
            return ""
        pane_pid = result.stdout.strip()
        return pane_pid if pane_pid.isdigit() else ""

    def pane_current_command(self, window: str) -> str:
        if self.dry_run:
            return ""
        target = self._target(window)
        result = self._run(
            [
                "tmux", "display-message",
                "-p", "-t", target,
                "#{pane_current_command}",
            ],
            check=False,
            capture=True,
        )
        if result.returncode != 0:
            return ""
        return result.stdout.strip()

    def pane_process_probe(self, window: str, *, max_entries: int = 8) -> dict:
        """Return a bounded process-tree summary for one pane."""
        status = self.pane_status(window) if self.remain_on_exit else None
        pane_pid = status.pane_pid if status is not None else self.pane_pid(window)
        current_command = (
            status.current_command
            if status is not None and status.current_command
            else self.pane_current_command(window)
        )
        probe: dict = {
            "available": False,
            "pane_pid": pane_pid,
            "current_command": current_command,
            "processes": [],
        }
        if status is not None and status.dead:
            probe["pane_dead"] = True
            if status.dead_status is not None:
                probe["pane_dead_status"] = status.dead_status
            if status.dead_signal is not None:
                probe["pane_dead_signal"] = status.dead_signal
        if self.dry_run or not pane_pid.isdigit():
            return probe
        result = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,command="],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env=tmux_env(),
        )
        if result.returncode != 0:
            return probe
        rows: dict[str, tuple[str, str]] = {}
        children: dict[str, list[str]] = {}
        for raw in result.stdout.splitlines():
            parts = raw.strip().split(None, 2)
            if len(parts) < 2:
                continue
            pid, ppid = parts[0], parts[1]
            command = parts[2] if len(parts) > 2 else ""
            rows[pid] = (ppid, command)
            children.setdefault(ppid, []).append(pid)
        pending = list(children.get(pane_pid, []))
        descendants: list[dict[str, str]] = []
        seen: set[str] = set()
        while pending and len(descendants) < max_entries:
            pid = pending.pop(0)
            if pid in seen:
                continue
            seen.add(pid)
            ppid, command = rows.get(pid, ("", ""))
            descendants.append({"pid": pid, "ppid": ppid, "command": command})
            pending.extend(children.get(pid, []))
        probe["available"] = True
        probe["processes"] = descendants
        return probe

    def pane_foreground_command(self, window: str) -> str:
        """Fallback for hosts whose tmux command format still names the shell."""
        from zf.runtime.tmux_foreground import foreground_process

        process = foreground_process(self.pane_pid(window))
        return process.name if process is not None else ""

    def pane_current_path(self, window: str) -> str:
        if self.dry_run:
            return ""
        target = self._target(window)
        result = self._run(
            [
                "tmux", "display-message",
                "-p", "-t", target,
                "#{pane_current_path}",
            ],
            check=False,
            capture=True,
        )
        if result.returncode != 0:
            return ""
        path = result.stdout.strip()
        if path:
            return path
        # gVisor may leave this tmux format empty despite a valid /proc cwd.
        # Resolve only the owned pane, then recheck that binding after the read.
        from zf.runtime.tmux_foreground import process_cwd
        pid = self.pane_pid(window)
        path = process_cwd(pid)
        return path if pid and pid == self.pane_pid(window) else ''

    def wait_for_prompt(
        self,
        window: str,
        pattern: str,
        *,
        timeout: float = 30.0,
        poll_interval: float = 0.5,
    ) -> bool:
        if self.dry_run:
            return True

        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            output = self.capture_pane(window, lines=50)
            if re.search(pattern, output):
                return True
            time.sleep(poll_interval)
        return False

    # -- utilities --

    @staticmethod
    def strip_ansi(text: str) -> str:
        return _ANSI_RE.sub("", text)
