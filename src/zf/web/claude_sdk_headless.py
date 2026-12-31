"""Claude Agent SDK headless backend adapter with CLI stream-json compatibility fallback.

Implements ZF-SPEC-007 §1 / §3 / §4.5:
- Under `workspace_writer` / `dangerous_full`, runs with no-approval full access.
- Under restricted permission profiles (`read_only`, `operator`, `isolated_writer`),
  wires `can_use_tool` to the provided approval callback (or fail-closed allowlist).
- Preserves full compatibility with existing `ClaudeHeadlessBackend` CLI path when
  `claude_agent_sdk` is not installed or when an explicit CLI command override is set.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import importlib
import os
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from zf.integrations.controller.execution import managed_turn
from zf.web.agent_session_runtime import (
    agent_session_run_cancelled as is_agent_session_run_cancelled,
    run_key,
)
from zf.web.headless_agent import (
    ClaudeHeadlessBackend,
    HeadlessMessage,
    HeadlessTurnResult,
    MessageCallback,
    SessionCallback,
)

PermissionCallback = Callable[[dict[str, Any]], dict[str, Any]]

_FULL_ACCESS_PROFILES = frozenset({"workspace_writer", "dangerous_full"})
_READ_ONLY_TOOLS = frozenset({"Read", "Glob", "Grep", "LS", "WebFetch", "WebSearch"})


def _load_claude_agent_sdk() -> Any | None:
    for mod_name in ("claude_agent_sdk", "claude_code_sdk"):
        try:
            return importlib.import_module(mod_name)
        except ImportError:
            continue
    return None


def sdk_available() -> bool:
    return _load_claude_agent_sdk() is not None


def claude_channel_model_catalog(project_root: Path) -> dict[str, Any]:
    """Read Claude Code's advertised aliases and exact IDs without starting a query."""
    sdk = _load_claude_agent_sdk()
    if sdk is None:
        raise RuntimeError("Claude SDK unavailable")

    async def read_models() -> dict[str, Any]:
        options = sdk.ClaudeAgentOptions(
            cwd=str(project_root), cli_path=shutil.which("claude"), tools=[], setting_sources=[],
            extra_args={"strict-mcp-config": None, "no-session-persistence": None},
        )
        async with asyncio.timeout(10), sdk.ClaudeSDKClient(options=options) as client:
            info = await client.get_server_info()
        rows = []
        for option in (info or {}).get("models", []):
            alias = option.get("value")
            if alias:
                rows.append({"model": alias, "default": alias == "default"})
            name = option.get("displayName")
            if isinstance(name, str) and name.startswith("claude-") and " " not in name:
                rows.append({"model": name})
        return {"models": rows}

    return asyncio.run(read_models())


class ClaudeSdkHeadlessBackend:
    """Adapter presenting Claude Agent SDK via the canonical `HeadlessBackend` contract."""

    backend_id = "claude-headless"

    def __init__(
        self,
        *,
        cli_fallback: ClaudeHeadlessBackend | None = None,
        on_permission_request: PermissionCallback | None = None,
        sdk_module: Any | None = None,
    ) -> None:
        self._cli_fallback = cli_fallback or ClaudeHeadlessBackend()
        self._on_permission_request = on_permission_request
        self._sdk_module = sdk_module
        self._telemetry_env: dict[str, str] = {}

    def _should_use_sdk(self) -> bool:
        driver = os.environ.get("ZF_KANBAN_AGENT_CLAUDE_DRIVER", "auto").strip().lower()
        if driver == "cli":
            return False
        # Custom test/command overrides always target the CLI stream-json harness.
        if os.environ.get("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", "").strip():
            return False
        sdk = self._sdk_module or _load_claude_agent_sdk()
        if driver == "sdk":
            return sdk is not None
        return sdk is not None

    def available(self) -> bool:
        if self._should_use_sdk():
            return True
        return self._cli_fallback.available()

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
        strict_read_only: bool = False,
        **extra: Any,
    ) -> HeadlessTurnResult:
        if not self._should_use_sdk():
            from zf.web.project_command_tools import ProjectCommandTools

            tools = getattr(on_permission_request, "project_tools", None)
            custom = os.environ.get("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", "").strip()
            if tools is not None and not (custom and isinstance(tools, ProjectCommandTools)):
                return HeadlessTurnResult(
                    ok=False, status="failed", backend=self.backend_id, thread_id=thread_id,
                    provider_session_id="", reply="", messages=[], usage={}, resumed=False,
                    error="Isolated project tools require the Claude Agent SDK. Unsafe CLI fallback refused.",
                )
            self._cli_fallback._telemetry_env = dict(self._telemetry_env)
            res = self._cli_fallback.run_turn(
                prompt=prompt,
                cwd=cwd,
                system_prompt=system_prompt,
                thread_id=thread_id,
                provider_session_id=provider_session_id,
                on_session_id=on_session_id,
                on_message=on_message,
                timeout_s=timeout_s,
                execution_deadline=execution_deadline,
                image_inputs=image_inputs,
                thinking_level=thinking_level,
                model=model,
                run_id=run_id,
                run_thread_id=run_thread_id,
                project_id=project_id,
                conversation_id=conversation_id,
                permission_profile=permission_profile,
                strict_read_only=strict_read_only,
                **({"isolated_tools": tools} if tools is not None else {}),
            )
            tel = dict(res.telemetry or {})
            tel.setdefault("effective_driver", "cli_stream_json")
            tel.setdefault(
                "driver_fallback_reason",
                "claude_agent_sdk not installed" if not sdk_available() else "explicit cli driver",
            )
            return replace(res, telemetry=tel)

        sdk = self._sdk_module or _load_claude_agent_sdk()
        assert sdk is not None
        return self._admitted_sdk_turn(
            sdk=sdk, prompt=prompt, cwd=cwd, system_prompt=system_prompt,
            thread_id=thread_id, provider_session_id=provider_session_id,
            on_session_id=on_session_id, on_message=on_message, timeout_s=timeout_s,
            model=model, thinking_level=thinking_level, run_id=run_id, run_thread_id=run_thread_id,
            project_id=project_id, conversation_id=conversation_id, permission_profile=permission_profile,
            on_permission_request=on_permission_request or self._on_permission_request,
            strict_read_only=strict_read_only, execution_deadline=execution_deadline,
        )

    @managed_turn
    def _admitted_sdk_turn(self, *, execution_deadline: float | None, **kwargs: Any) -> HeadlessTurnResult:
        """Admit only the SDK branch. The CLI fallback has its own managed turn."""
        from zf.integrations.controller.model_catalog import configured_client
        from zf.runtime.provider_credentials import workspace_credential
        from zf.runtime.provider_usage import ProviderCallNotStarted

        workspace_cli = configured_client(kwargs["cwd"], "claude-code")
        if workspace_cli:
            credential = workspace_credential("claude")
            if not credential or not credential[0]:
                raise ProviderCallNotStarted("workspace_credential_unavailable")

        async def run() -> HeadlessTurnResult:
            timeout = None if execution_deadline is None else max(0, execution_deadline - time.monotonic())
            async with asyncio.timeout(timeout):
                return await self._run_sdk_turn(workspace_cli=workspace_cli, **kwargs)

        return asyncio.run(run())

    async def _run_sdk_turn(
        self,
        *,
        sdk: Any,
        workspace_cli: bool,
        prompt: str,
        cwd: Path,
        system_prompt: str,
        thread_id: str,
        provider_session_id: str,
        on_session_id: SessionCallback,
        on_message: MessageCallback | None,
        timeout_s: float,
        model: str,
        thinking_level: str,
        run_id: str,
        run_thread_id: str,
        project_id: str,
        conversation_id: str,
        permission_profile: str,
        on_permission_request: PermissionCallback | None,
        strict_read_only: bool,
    ) -> HeadlessTurnResult:
        key = run_key(
            run_id=run_id,
            thread_id=run_thread_id or thread_id,
            project_id=project_id,
            conversation_id=conversation_id,
        )
        messages: list[HeadlessMessage] = []
        reply_chunks: list[str] = []
        usage: dict[str, Any] = {}
        active_session_id = provider_session_id
        resumed = bool(provider_session_id)

        def emit_msg(msg: HeadlessMessage) -> None:
            messages.append(msg)
            if on_message is not None:
                on_message(msg)

        def allow(tool_input: dict[str, Any]) -> Any:
            cls = getattr(sdk, "PermissionResultAllow", None)
            return cls(updated_input=tool_input) if cls else {"behavior": "allow", "updatedInput": tool_input}

        def deny(message: str) -> Any:
            cls = getattr(sdk, "PermissionResultDeny", None)
            return cls(message=message) if cls else {"behavior": "deny", "message": message}

        tools = getattr(on_permission_request, "project_tools", None)

        async def can_use_tool(tool_name: str, tool_input: dict[str, Any], _ctx: Any = None) -> Any:
            if tools is not None:
                return allow(tool_input) if tool_name in option_kwargs["allowed_tools"] else deny("Managed files only.")
            if strict_read_only and tool_name not in {"Read", "Glob", "Grep"}:
                return deny("Read-only worker investigation.")
            if permission_profile in _FULL_ACCESS_PROFILES:
                return allow(tool_input)
            if permission_profile == "read_only" and tool_name in _READ_ONLY_TOOLS:
                return allow(tool_input)
            if on_permission_request is not None:
                decision = on_permission_request({
                    "provider": self.backend_id,
                    "session_id": active_session_id,
                    "tool": tool_name,
                    "input": tool_input,
                    "permission_profile": permission_profile,
                })
                if bool(decision.get("approved") or str(decision.get("behavior") or "") == "allow"):
                    return allow(decision.get("updatedInput", tool_input))
                return deny(str(decision.get("message") or "denied by operator"))
            return deny(f"tool {tool_name!r} denied under {permission_profile!r}")

        options_cls = getattr(sdk, "ClaudeAgentOptions", None) or getattr(sdk, "ClaudeCodeOptions", None)
        option_kwargs: dict[str, Any] = {
            "cwd": str(cwd.resolve()),
            "permission_mode": "bypassPermissions" if permission_profile in _FULL_ACCESS_PROFILES else "default",
            "can_use_tool": can_use_tool,
        }
        if tools is not None:
            option_kwargs.update(tools.claude_options(sdk), permission_mode="default")
        if workspace_cli:
            from zf.integrations.controller.cpa_client import ACTIVE_GRANT, GRANT_ENV, WRAPPER_BIN

            # The SDK otherwise prefers its bundled executable over the workspace wrapper.
            option_kwargs["cli_path"] = str(WRAPPER_BIN / "claude")
            if grant := ACTIVE_GRANT.get():
                option_kwargs["env"] = {GRANT_ENV: grant}
        if strict_read_only and tools is None:
            option_kwargs.update(permission_mode="plan", tools=["Read", "Glob", "Grep"])
        if system_prompt.strip():
            option_kwargs["system_prompt"] = {"type": "preset", "preset": "claude_code", "append": system_prompt.strip()}
        if thinking_level:
            option_kwargs["effort"] = thinking_level
        if provider_session_id:
            option_kwargs["resume"] = provider_session_id
        if model:
            option_kwargs["model"] = model
        submitted = False
        try:
            # Never retry with permission, prompt or model settings silently removed.
            options = options_cls(**option_kwargs) if options_cls is not None else option_kwargs
            submitted = True
            stream = sdk.query(prompt=prompt, options=options)
            effective_model = model
            async for item in stream:
                if is_agent_session_run_cancelled(key):
                    if hasattr(stream, "aclose"):
                        await stream.aclose()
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
                        telemetry={"protocol": "claude_agent_sdk", "effective_driver": "claude_agent_sdk", "input_delivery": "settled", "stop_confirmed": True},
                    )
                sid = _attr_or_key(item, "session_id")
                if sid and sid != active_session_id:
                    active_session_id = str(sid)
                    on_session_id(active_session_id)
                effective_model = effective_model or str(_attr_or_key(item, "model") or "").strip()
                _consume_sdk_item(item, active_session_id, reply_chunks, usage, emit_msg)
            return HeadlessTurnResult(
                ok=True,
                status="completed",
                effective_model=effective_model,
                backend=self.backend_id,
                thread_id=thread_id,
                provider_session_id=active_session_id,
                reply="".join(reply_chunks).strip(),
                messages=messages,
                usage=usage,
                resumed=resumed,
                telemetry={"protocol": "claude_agent_sdk", "effective_driver": "claude_agent_sdk", "input_delivery": "settled"},
            )
        except Exception as exc:
            return HeadlessTurnResult(
                ok=False,
                status="failed",
                backend=self.backend_id,
                thread_id=thread_id,
                provider_session_id=active_session_id,
                reply="".join(reply_chunks).strip(),
                messages=messages,
                usage=usage,
                resumed=resumed,
                error=str(exc),
                telemetry={"protocol": "claude_agent_sdk", "input_delivery": "unknown" if submitted else "not_sent"},
            )


def _attr_or_key(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _consume_sdk_item(
    item: Any,
    session_id: str,
    reply_chunks: list[str],
    usage: dict[str, Any],
    emit_msg: Callable[[HeadlessMessage], None],
) -> None:
    item_usage = _attr_or_key(item, "usage")
    if isinstance(item_usage, dict):
        usage.update(item_usage)
    content = _attr_or_key(item, "content")
    if isinstance(content, list):
        for block in content:
            btype = str(_attr_or_key(block, "type") or type(block).__name__).lower()
            text = _attr_or_key(block, "text")
            if isinstance(text, str) and text and ("text" in btype or btype == "str"):
                reply_chunks.append(text)
                emit_msg(HeadlessMessage(type="text", content=text, session_id=session_id, raw={"origin_kind": "live"}))
            elif "tooluse" in btype or btype == "tool_use":
                name = str(_attr_or_key(block, "name") or "tool")
                emit_msg(
                    HeadlessMessage(
                        type="tool_use",
                        content=name,
                        session_id=session_id,
                        tool=name,
                        input=_attr_or_key(block, "input"),
                        raw={"origin_kind": "live"},
                    )
                )
            elif "toolresult" in btype or btype == "tool_result":
                out = str(_attr_or_key(block, "content") or "")
                emit_msg(
                    HeadlessMessage(
                        type="tool_result",
                        content=out,
                        session_id=session_id,
                        output=out,
                        raw={"origin_kind": "live"},
                    )
                )
            elif "thinking" in btype:
                emit_msg(
                    HeadlessMessage(
                        type="thinking",
                        content="thinking",
                        session_id=session_id,
                        raw={"origin_kind": "live", "redacted": True},
                    )
                )
    result_text = _attr_or_key(item, "result")
    if isinstance(result_text, str) and result_text and not reply_chunks:
        reply_chunks.append(result_text)
        emit_msg(HeadlessMessage(type="text", content=result_text, session_id=session_id, raw={"origin_kind": "live"}))


__all__ = ["ClaudeSdkHeadlessBackend", "sdk_available"]
