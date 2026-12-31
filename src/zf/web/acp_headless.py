"""Bidirectional ACP (Agent Client Protocol) JSON-RPC over stdio headless driver.

Supports ZF-SPEC-007 ACP providers: DeepSeek Harness (dsh), Qoder (qoder /
qodercli), and Antigravity CLI (agy). Uses Python standard library only.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable

from zf import __version__
from zf.core.config.provider_registry import (
    ProviderDescriptor,
    get_provider_descriptor,
    resolve_cli_binary,
)
from zf.integrations.controller.execution import managed_turn
from zf.web.agent_session_runtime import (
    agent_session_run_cancelled as is_agent_session_run_cancelled,
    register_agent_session_process,
    run_key,
)
from zf.web.headless_agent import (
    HeadlessMessage,
    HeadlessTurnResult,
    MessageCallback,
    SessionCallback,
    _backend_failure,
)
from zf.web.terminal_environment import terminal_subprocess_env


PermissionCallback = Callable[[dict[str, Any]], dict[str, Any]]

_FULL_ACCESS_PROFILES = frozenset({"workspace_writer", "dangerous_full"})
_WRITE_ALLOWED_PROFILES = frozenset({"workspace_writer", "isolated_writer", "dangerous_full"})
_ACP_PROTOCOL_VERSION = 1


@dataclass(frozen=True)
class AcpProbeResult:
    ok: bool
    provider: str
    binary: str
    protocol_version: Any = None
    agent_info: dict[str, Any] | None = None
    capabilities: dict[str, Any] | None = None
    error: str = ""


class AcpJsonRpcClient:
    """Thread-safe bidirectional JSON-RPC 2.0 client over stdio for ACP agents."""

    def __init__(
        self,
        argv: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        permission_profile: str,
        on_permission_request: PermissionCallback | None = None,
        on_notification: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.argv = list(argv)
        self.cwd = Path(cwd).resolve()
        self.permission_profile = permission_profile
        self.on_permission_request = on_permission_request
        self.permission_declined = False
        self.on_notification = on_notification
        self._next_id = 1
        self._id_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._closed = threading.Event()
        self._stderr_lines: list[str] = []
        self._process = subprocess.Popen(
            self.argv,
            cwd=str(self.cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    @property
    def process(self) -> subprocess.Popen[str]:
        return self._process

    @property
    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_lines[-20:]).strip()

    def _send(self, frame: dict[str, Any]) -> None:
        raw = json.dumps(frame, ensure_ascii=False) + "\n"
        with self._write_lock:
            if self._process.stdin is None or self._process.stdin.closed:
                raise RuntimeError("acp process stdin is closed")
            self._process.stdin.write(raw)
            self._process.stdin.flush()

    def request(self, method: str, params: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        with self._id_lock:
            req_id = self._next_id
            self._next_id += 1
            slot: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[req_id] = slot
        try:
            self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            try:
                reply = slot.get(timeout=max(0.1, timeout))
            except queue.Empty as exc:
                raise TimeoutError(f"acp {method} timed out after {timeout:.1f}s") from exc
        finally:
            self._pending.pop(req_id, None)
        if "__eof__" in reply:
            raise RuntimeError(f"acp process exited during {method}: {self.stderr_tail[:300]}")
        if "error" in reply and reply["error"] is not None:
            err = reply["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"acp {method} error: {msg}")
        result = reply.get("result")
        return result if isinstance(result, dict) else {"value": result}

    def notify(self, method: str, params: dict[str, Any]) -> None:
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})
        except OSError:
            pass

    def close(self, *, grace_s: float = 2.0) -> None:
        self._closed.set()
        try:
            if self._process.stdin and not self._process.stdin.closed:
                self._process.stdin.close()
        except OSError:
            pass
        if self._process.poll() is None:
            try:
                self._process.terminate()
                self._process.wait(timeout=grace_s)
            except Exception:
                try:
                    self._process.kill()
                    self._process.wait(timeout=1.0)
                except Exception:
                    pass

    def _read_stderr(self) -> None:
        stream = self._process.stderr
        if stream is None:
            return
        try:
            for line in stream:
                self._stderr_lines.append(line.rstrip())
                if len(self._stderr_lines) > 100:
                    del self._stderr_lines[:-50]
        except Exception:
            return

    def _read_stdout(self) -> None:
        stream = self._process.stdout
        if stream is None:
            return
        try:
            for raw in stream:
                text = raw.strip()
                if not text:
                    continue
                try:
                    frame = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(frame, dict):
                    continue
                if "method" in frame and "id" in frame and frame["id"] is not None:
                    self._dispatch_server_request(frame)
                elif "method" in frame:
                    params = frame.get("params")
                    if self.on_notification is not None:
                        self.on_notification(
                            str(frame.get("method") or ""),
                            params if isinstance(params, dict) else {},
                        )
                elif "id" in frame and frame["id"] in self._pending:
                    try:
                        self._pending[frame["id"]].put_nowait(frame)
                    except queue.Full:
                        pass
        finally:
            self._closed.set()
            for slot in list(self._pending.values()):
                try:
                    slot.put_nowait({"__eof__": True})
                except queue.Full:
                    pass

    def _dispatch_server_request(self, frame: dict[str, Any]) -> None:
        req_id = frame["id"]
        method = str(frame.get("method") or "")
        params = frame.get("params") if isinstance(frame.get("params"), dict) else {}
        try:
            if method == "session/request_permission":
                result = self._handle_permission_request(params)
            elif method == "fs/read_text_file":
                result = self._handle_fs_read(params)
            elif method == "fs/write_text_file":
                result = self._handle_fs_write(params)
            else:
                self._send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"unsupported ACP client method: {method}"},
                })
                return
            self._send({"jsonrpc": "2.0", "id": req_id, "result": result})
        except PermissionError as exc:
            self._send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32003, "message": str(exc)},
            })
        except Exception as exc:
            self._send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            })

    def _handle_permission_request(self, params: dict[str, Any]) -> dict[str, Any]:
        options = params.get("options") if isinstance(params.get("options"), list) else []
        allow = _once_option(options, "allow_once")
        deny = _once_option(options, "reject_once")
        selected = deny
        if allow and self.permission_profile in _FULL_ACCESS_PROFILES:
            selected = allow
        elif allow and self.on_permission_request is not None:
            decision = self.on_permission_request(params)
            if isinstance(decision, dict):
                outcome = decision.get("outcome", {})
                if decision.get("behavior") == "allow" and not outcome:
                    selected = allow
                elif "behavior" not in decision and outcome == {"outcome": "selected", "optionId": allow}:
                    selected = allow
        if not selected or selected != allow:
            self.permission_declined = True
        if not selected:
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": selected}}

    def _resolve_workspace_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            candidate = self.cwd / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(self.cwd):
            raise PermissionError(f"path {raw_path!r} escapes authorized workspace root")
        return resolved

    def _handle_fs_read(self, params: dict[str, Any]) -> dict[str, Any]:
        path = self._resolve_workspace_path(str(params.get("path") or ""))
        if not path.is_file():
            raise FileNotFoundError(str(path))
        content = path.read_text(encoding="utf-8", errors="replace")
        start_line = params.get("line")
        limit = params.get("limit")
        if isinstance(start_line, int) and start_line > 0:
            lines = content.splitlines(keepends=True)
            chunk = lines[start_line - 1 : (start_line - 1 + int(limit)) if isinstance(limit, int) and limit > 0 else None]
            content = "".join(chunk)
        return {"content": content}

    def _handle_fs_write(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.permission_profile not in _WRITE_ALLOWED_PROFILES:
            raise PermissionError(f"write denied under permission_profile={self.permission_profile!r}")
        path = self._resolve_workspace_path(str(params.get("path") or ""))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(params.get("content") or ""), encoding="utf-8")
        return {}


def _once_option(options: list[Any], kind: str) -> str:
    """A remembered grant is never a substitute for an unavailable one-shot option."""
    ids = [opt.get("optionId") or opt.get("id") for opt in options if isinstance(opt, dict)]
    for opt in options:
        if isinstance(opt, dict) and opt.get("kind") == kind:
            value = opt.get("optionId") or opt.get("id")
            if isinstance(value, str) and value.strip() and ids.count(value) == 1:
                return value
    return ""


def acp_client_capabilities_for_profile(permission_profile: str) -> dict[str, Any]:
    """Advertise only ACP host capabilities actually enforced for the active tier."""
    can_write = permission_profile in _WRITE_ALLOWED_PROFILES
    return {
        "fs": {
            "readTextFile": True,
            "writeTextFile": can_write,
        },
        "terminal": False,
    }


def probe_acp_provider(provider: str, *, timeout: float = 5.0) -> AcpProbeResult:
    """Run an isolated ACP initialize handshake without polluting user history."""
    desc = get_provider_descriptor(provider)
    if desc is None or desc.kanban_protocol != "acp":
        return AcpProbeResult(ok=False, provider=provider, binary="", error="not an ACP provider")
    binary = resolve_cli_binary(desc)
    if not binary:
        return AcpProbeResult(ok=False, provider=desc.headless_id, binary="", error="CLI binary not found")
    argv = [binary, *desc.acp_args]
    with tempfile.TemporaryDirectory(prefix=f"zf-acp-probe-{desc.family}-") as tmp:
        env = terminal_subprocess_env()
        # Isolate probe history (especially for DSH / Qoder / Antigravity).
        env["DSH_HOME"] = tmp
        env["QODER_HOME"] = tmp
        env["AGY_HOME"] = tmp
        env["ANTIGRAVITY_HOME"] = tmp
        client: AcpJsonRpcClient | None = None
        try:
            client = AcpJsonRpcClient(
                argv,
                cwd=Path(tmp),
                env=env,
                permission_profile="read_only",
            )
            init = client.request(
                "initialize",
                {
                    "protocolVersion": _ACP_PROTOCOL_VERSION,
                    "clientInfo": {"name": "zaofu", "version": __version__},
                    "clientCapabilities": acp_client_capabilities_for_profile("read_only"),
                },
                timeout=timeout,
            )
            return AcpProbeResult(
                ok=True,
                provider=desc.headless_id,
                binary=binary,
                protocol_version=init.get("protocolVersion"),
                agent_info=init.get("agentInfo") if isinstance(init.get("agentInfo"), dict) else {},
                capabilities=init.get("agentCapabilities") if isinstance(init.get("agentCapabilities"), dict) else {},
            )
        except Exception as exc:
            return AcpProbeResult(ok=False, provider=desc.headless_id, binary=binary, error=str(exc))
        finally:
            if client is not None:
                client.close()


class AcpHeadlessBackend:
    """HeadlessBackend implementation for ACP coding CLIs (DSH, Qoder, Antigravity)."""

    def __init__(
        self,
        provider: str,
        *,
        command: str = "",
        on_permission_request: PermissionCallback | None = None,
    ) -> None:
        desc = get_provider_descriptor(provider)
        if desc is None or not desc.headless_id:
            raise ValueError(f"Unsupported ACP provider: {provider!r}")
        self.descriptor: ProviderDescriptor = desc
        self.backend_id = desc.headless_id
        self._command_override = command.strip()
        self._on_permission_request = on_permission_request
        self._telemetry_env: dict[str, str] = {}

    def _build_argv(self, *, permission_profile: str = "") -> list[str]:
        override = self._command_override or (
            os.environ.get(self.descriptor.headless_cmd_env, "").strip()
            if self.descriptor.headless_cmd_env
            else ""
        )
        if override:
            parts = shlex.split(override)
            if parts:
                return parts
        binary = resolve_cli_binary(self.descriptor)
        if not binary:
            return []
        argv = [binary, *self.descriptor.acp_args]
        if (
            self.descriptor.workflow_id == "antigravity"
            and permission_profile in _FULL_ACCESS_PROFILES
            and "--dangerously-skip-permissions" not in argv
        ):
            argv.append("--dangerously-skip-permissions")
        return argv

    def available(self) -> bool:
        argv = self._build_argv()
        if not argv:
            return False
        return bool(shutil.which(argv[0]) or (os.path.isfile(argv[0]) and os.access(argv[0], os.X_OK)))

    @managed_turn
    def run_turn(
        self,
        *,
        prompt: str,
        cwd: Path,
        system_prompt: str,
        thread_id: str,
        provider_session_id: str,
        on_session_id: SessionCallback,
        on_message: MessageCallback | None,
        timeout_s: float,
        execution_deadline: float | None = None,
        image_inputs: list[dict[str, str]] | None = None,
        thinking_level: str = "",
        model: str = "",
        run_id: str = "",
        run_thread_id: str = "",
        project_id: str = "",
        conversation_id: str = "",
        permission_profile: str = "workspace_writer",
        on_permission_request: PermissionCallback | None = None,
        team_member: bool = False,
        on_fresh_prompt: Callable[[], str] | None = None,
        **_extra: Any,
    ) -> HeadlessTurnResult:
        argv = self._build_argv(permission_profile=permission_profile)
        if not argv:
            return _backend_failure(self.backend_id, thread_id, f"{self.backend_id} command is unavailable")

        key = run_key(
            run_id=run_id,
            thread_id=run_thread_id or thread_id,
            project_id=project_id,
            conversation_id=conversation_id,
        )
        if is_agent_session_run_cancelled(key):
            return HeadlessTurnResult(
                ok=False,
                status="cancelled",
                backend=self.backend_id,
                thread_id=thread_id,
                provider_session_id=provider_session_id,
                reply="",
                messages=[],
                usage={},
                error="cancelled before launch",
            )

        messages: list[HeadlessMessage] = []
        reply_chunks: list[str] = []
        usage: dict[str, Any] = {}
        active_session_id = provider_session_id
        origin_state = {"mode": "live"}
        prompt_submitted = False
        resumed = False
        fallback_reason = ""
        permission_cb = on_permission_request or self._on_permission_request

        def emit_msg(msg: HeadlessMessage) -> None:
            messages.append(msg)
            if on_message is not None:
                on_message(msg)

        def handle_notification(method: str, params: dict[str, Any]) -> None:
            if method != "session/update":
                return
            update = params.get("update") if isinstance(params.get("update"), dict) else params
            update_session = str(params.get("sessionId") or update.get("sessionId") or active_session_id or "")
            kind = str(update.get("sessionUpdate") or update.get("type") or "")
            origin = origin_state["mode"]
            raw_payload = {**update, "origin_kind": origin, "replay": origin == "replay"}

            if kind in {"agent_message_chunk", "agent_message"}:
                text = _extract_acp_text(update)
                if text:
                    if origin == "live":
                        reply_chunks.append(text)
                    emit_msg(HeadlessMessage(type="text", content=text, session_id=update_session, raw=raw_payload))
            elif kind in {"agent_thought_chunk", "thought"}:
                emit_msg(
                    HeadlessMessage(
                        type="thinking",
                        content="thinking",
                        session_id=update_session,
                        raw={**raw_payload, "redacted": True},
                    )
                )
            elif kind in {"tool_call", "tool_call_update"}:
                title = str(update.get("title") or update.get("tool") or update.get("toolCallId") or "tool")
                status = str(update.get("status") or "")
                output_text = _extract_acp_text(update)
                msg_type = "tool_result" if status in {"completed", "failed"} else "tool_use"
                emit_msg(
                    HeadlessMessage(
                        type=msg_type,
                        content=title if msg_type == "tool_use" else output_text,
                        session_id=update_session,
                        tool=title,
                        input=update.get("rawInput"),
                        output=output_text if msg_type == "tool_result" else "",
                        raw=raw_payload,
                    )
                )
            elif kind == "usage_update" and origin == "live":
                u = update.get("usage") if isinstance(update.get("usage"), dict) else update
                _merge_acp_usage(usage, u)

        env = terminal_subprocess_env()
        env.update(self._telemetry_env)
        client: AcpJsonRpcClient | None = None
        stop_watcher = threading.Event()
        cancel_sent = {"sent": False}

        def remaining_timeout(cap: float = timeout_s) -> float:
            if execution_deadline is not None:
                return max(0.5, min(cap, execution_deadline - time.monotonic()))
            return max(0.5, cap)

        resources = ExitStack()
        try:
            if self.descriptor.workflow_id == "antigravity" and (permission_profile == "project_writer" or team_member):
                from zf.web.provider_approvals import antigravity_ask_argv

                argv = antigravity_ask_argv(argv, Path(env.get("HOME") or Path.home()), resources)
            # Team edits must pass the native permission exchange. No direct ACP file writes.
            transport_profile = "project_writer" if team_member and permission_profile == "isolated_writer" else permission_profile
            if team_member and permission_profile == "read_only":
                permission_cb = None
            client = AcpJsonRpcClient(
                argv,
                cwd=cwd,
                env=env,
                permission_profile=transport_profile,
                on_permission_request=permission_cb,
                on_notification=handle_notification,
            )
            resources.callback(client.close)
            if register_agent_session_process(key, provider=self.backend_id, process=client.process):
                return HeadlessTurnResult(
                    ok=False,
                    status="cancelled",
                    backend=self.backend_id,
                    thread_id=thread_id,
                    provider_session_id=provider_session_id,
                    reply="",
                    messages=messages,
                    usage=usage,
                    error="cancelled",
                )

            init_result = client.request(
                "initialize",
                {
                    "protocolVersion": _ACP_PROTOCOL_VERSION,
                    "clientInfo": {"name": "zaofu", "version": __version__},
                    "clientCapabilities": acp_client_capabilities_for_profile(transport_profile),
                },
                timeout=min(30.0, remaining_timeout()),
            )
            agent_caps = init_result.get("agentCapabilities") if isinstance(init_result.get("agentCapabilities"), dict) else {}
            supports_load = bool(agent_caps.get("loadSession"))

            session_modes: set[str] = set()
            session_config_ids: set[str] = set()
            if provider_session_id and supports_load:
                origin_state["mode"] = "replay"
                try:
                    load_res = client.request(
                        "session/load",
                        {"sessionId": provider_session_id, "cwd": str(cwd.resolve()), "mcpServers": []},
                        timeout=min(30.0, remaining_timeout()),
                    )
                    active_session_id = str(load_res.get("sessionId") or provider_session_id)
                    session_modes = _available_acp_mode_ids(load_res)
                    session_config_ids = _available_acp_config_ids(load_res)
                    resumed = True
                except Exception as exc:
                    fallback_reason = f"acp session/load failed ({exc}); opened fresh session"
                    active_session_id = ""
                finally:
                    origin_state["mode"] = "live"
            elif provider_session_id and not supports_load:
                fallback_reason = "acp provider does not support session/load; opened fresh session"
                active_session_id = ""

            if not active_session_id:
                if provider_session_id and on_fresh_prompt:
                    prompt = on_fresh_prompt()
                new_res = client.request(
                    "session/new",
                    {"cwd": str(cwd.resolve()), "mcpServers": []},
                    timeout=min(30.0, remaining_timeout()),
                )
                active_session_id = str(
                    new_res.get("sessionId")
                    or new_res.get("conversationId")
                    or new_res.get("session_id")
                    or ""
                ).strip()
                session_modes = _available_acp_mode_ids(new_res)
                session_config_ids = _available_acp_config_ids(new_res)
            if active_session_id:
                on_session_id(active_session_id)

            if team_member and permission_profile == "read_only" and not resumed and "plan" not in session_modes:
                raise ValueError("Cannot confirm read-only review mode.")
            if active_session_id and permission_profile == "read_only" and (
                "plan" in session_modes or (resumed and self.descriptor.workflow_id == "antigravity")
            ):
                try:
                    client.request(
                        "session/set_mode",
                        {"sessionId": active_session_id, "modeId": "plan"},
                        timeout=min(10.0, remaining_timeout()),
                    )
                except Exception:
                    if team_member:
                        raise

            if not active_session_id:
                raise ValueError("ACP did not return a session ID")
            if model:
                client.request(
                    "session/set_model",
                    {"sessionId": active_session_id, "modelId": model},
                    timeout=min(10.0, remaining_timeout()),
                )

            effort = thinking_level.strip().lower()
            if effort and "thought_level" in session_config_ids:
                client.request(
                    "session/set_config_option",
                    {"sessionId": active_session_id, "configId": "thought_level", "value": effort},
                    timeout=min(10.0, remaining_timeout()),
                )
            elif effort and not (
                self.descriptor.workflow_id == "antigravity" and model.endswith(f"-{effort}")
            ):
                raise ValueError(f"ACP session does not support requested thought_level={effort}")

            # Watch for async cancellation and send protocol-level session/cancel first.
            def watch_cancel() -> None:
                while not stop_watcher.wait(0.1):
                    if is_agent_session_run_cancelled(key) and not cancel_sent["sent"]:
                        cancel_sent["sent"] = True
                        if active_session_id and client is not None:
                            client.notify("session/cancel", {"sessionId": active_session_id})
                        break

            watcher = threading.Thread(target=watch_cancel, daemon=True)
            watcher.start()

            prompt_blocks: list[dict[str, Any]] = []
            composed = f"{system_prompt.strip()}\n\n{prompt}" if system_prompt.strip() else prompt
            prompt_blocks.append({"type": "text", "text": composed})
            for img in image_inputs or []:
                b64 = str(img.get("data") or img.get("base64") or "").strip()
                mime = str(img.get("media_type") or "image/png").strip()
                if b64:
                    prompt_blocks.append({"type": "image", "mimeType": mime, "data": b64})
            prompt_submitted = True
            prompt_result = client.request(
                "session/prompt",
                {"sessionId": active_session_id, "prompt": prompt_blocks},
                timeout=remaining_timeout(),
            )
            if self.descriptor.supports_background_activity:
                origin_state["mode"] = "background"

            stop_reason = str(prompt_result.get("stopReason") or "end_turn")
            if isinstance(prompt_result.get("usage"), dict):
                _merge_acp_usage(usage, prompt_result["usage"])
            if stop_reason == "cancelled" or is_agent_session_run_cancelled(key):
                return HeadlessTurnResult(
                    ok=False,
                    status="cancelled",
                    backend=self.backend_id,
                    thread_id=thread_id,
                    provider_session_id=active_session_id,
                    reply="".join(reply_chunks).strip(),
                    messages=messages,
                    usage=usage,
                    resumed=resumed,
                    fallback_reason=fallback_reason,
                    completion_reason=stop_reason,
                    telemetry={"protocol": "acp", "input_delivery": "settled", "stop_confirmed": True},
                )
            if client.permission_declined and not "".join(reply_chunks).strip():
                return HeadlessTurnResult(
                    ok=False, status="failed", backend=self.backend_id, thread_id=thread_id,
                    provider_session_id=active_session_id, reply="", messages=messages, usage=usage,
                    resumed=resumed, fallback_reason=fallback_reason, completion_reason=stop_reason,
                    error="Tool permission declined. The provider returned no reply.",
                    telemetry={"protocol": "acp", "input_delivery": "settled"},
                )
            return HeadlessTurnResult(
                ok=True,
                status="completed",
                backend=self.backend_id,
                thread_id=thread_id,
                provider_session_id=active_session_id,
                reply="".join(reply_chunks).strip(),
                messages=messages,
                usage=usage,
                resumed=resumed,
                fallback_reason=fallback_reason,
                completion_reason=stop_reason,
                telemetry={"protocol": "acp", "input_delivery": "settled"},
            )
        except Exception as exc:
            cancelled = is_agent_session_run_cancelled(key)
            delivery = (
                "unknown"
                if prompt_submitted and (self.descriptor.unknown_submit_error_may_execute or isinstance(exc, TimeoutError))
                else "not_sent"
            )
            return HeadlessTurnResult(
                ok=False,
                status="cancelled" if cancelled else "failed",
                backend=self.backend_id,
                thread_id=thread_id,
                provider_session_id=active_session_id,
                reply="".join(reply_chunks).strip(),
                messages=messages,
                usage=usage,
                resumed=resumed,
                fallback_reason=fallback_reason,
                error=str(exc),
                telemetry={
                    "protocol": "acp",
                    "input_delivery": delivery,
                    "stop_confirmed": cancelled and cancel_sent["sent"],
                },
            )
        finally:
            stop_watcher.set()
            resources.close()


def _merge_acp_usage(target: dict[str, Any], raw: dict[str, Any]) -> None:
    """Merge ACP snake_case or camelCase usage counters into canonical keys."""
    mapping = (
        ("input_tokens", ("input_tokens", "inputTokens")),
        ("output_tokens", ("output_tokens", "outputTokens")),
        ("cached_input_tokens", ("cached_input_tokens", "cachedInputTokens", "cachedReadTokens", "cacheReadInputTokens")),
        ("cache_creation_input_tokens", ("cache_creation_input_tokens", "cacheCreationInputTokens", "cachedWriteTokens")),
        ("reasoning_tokens", ("reasoning_tokens", "reasoningTokens", "thoughtTokens")),
        ("total_tokens", ("total_tokens", "totalTokens")),
        ("context_used_tokens", ("context_used_tokens", "used")),
        ("context_window_tokens", ("context_window_tokens", "size")),
    )
    for canonical, aliases in mapping:
        for key in aliases:
            val = raw.get(key)
            if isinstance(val, int) and not isinstance(val, bool):
                target[canonical] = val
                break


def _available_acp_mode_ids(payload: dict[str, Any]) -> set[str]:
    modes = payload.get("modes")
    out: set[str] = set()
    if isinstance(modes, dict):
        for item in modes.get("availableModes") or []:
            if isinstance(item, dict) and item.get("id"):
                out.add(str(item["id"]))
    for opt in payload.get("configOptions") or []:
        if isinstance(opt, dict) and opt.get("id") == "mode":
            for choice in opt.get("options") or []:
                if isinstance(choice, dict) and choice.get("value"):
                    out.add(str(choice["value"]))
    return out


def _available_acp_config_ids(payload: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for opt in payload.get("configOptions") or []:
        if isinstance(opt, dict) and opt.get("id"):
            out.add(str(opt["id"]))
    return out


def _extract_acp_text(update: dict[str, Any]) -> str:
    content = update.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if isinstance(content.get("text"), str):
            return content["text"]
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                if isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif isinstance(item.get("content"), dict) and isinstance(item["content"].get("text"), str):
                    parts.append(item["content"]["text"])
        return "".join(parts)
    if isinstance(update.get("text"), str):
        return update["text"]
    return ""


__all__ = [
    "AcpHeadlessBackend",
    "AcpJsonRpcClient",
    "AcpProbeResult",
    "acp_client_capabilities_for_profile",
    "probe_acp_provider",
]
