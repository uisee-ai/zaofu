"""Bridge a durable Main Agent approval to exactly one native tool operation."""

from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Callable

from zf.web.agent_runtime_db import digest_json


def antigravity_ask_argv(argv: list[str], home: Path, stack: ExitStack) -> list[str]:
    """Enable ACP permission requests even for edits inside the current workspace."""
    # ACP does not reliably apply the top-level CLI --settings override. Give this
    # process a private settings directory while sharing the native session store.
    conflicting = {
        "--dangerously-skip-permissions", "--cli-dir-name", "--gemini-dir", "--app-data-dir",
        "--settings", "--mode",
    }
    if any(arg.partition("=")[0].replace("_", "-") in conflicting for arg in argv):
        raise ValueError("Antigravity Ask cannot use conflicting permission or settings flags")
    root = home / ".gemini" / "antigravity-cli"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    source = root / "settings.json"
    try:
        settings = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        settings = {}
    if not isinstance(settings, dict):
        raise ValueError("Invalid Antigravity settings")
    permissions = settings.setdefault("permissions", {})
    if not isinstance(permissions, dict):
        raise ValueError("Invalid Antigravity permissions")
    ask = permissions.setdefault("ask", [])
    if not isinstance(ask, list) or not all(isinstance(rule, str) for rule in ask):
        raise ValueError("Invalid Antigravity ask rules")
    for rule in ("write_file(*)", "command(*)"):
        if rule not in ask:
            ask.append(rule)
    directory = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=root, prefix="zf-ask-")))
    path = directory / "settings.json"
    path.touch(mode=0o600, exist_ok=False)
    path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    return [*argv, "--cli_dir_name", directory.name]


class ProviderApprovals:
    def __init__(
        self, *, state_dir: Path, turn_id: str, attempt_id: str, backend: str,
        thread_id: str, project_id: str, checkout_id: str, cwd: Path,
        profile: str, timeout_s: float,
    ) -> None:
        self.state_dir = state_dir
        self.turn_id = turn_id
        self.attempt_id = attempt_id
        self.backend = backend
        self.session_id = ""
        self.timeout_s = min(timeout_s, 300.0)
        self.boundary = [str(state_dir.resolve()), project_id, thread_id, backend,
                         checkout_id, str(cwd.resolve()), profile]
        self.checkout_id = checkout_id
        self.workspace = cwd.name
        self.profile = profile
        self.project_tools = None

    def __call__(self, params: dict[str, Any]) -> dict[str, Any]:
        from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER

        call = params.get("toolCall")
        if isinstance(call, dict):
            title = call.get("title") or call.get("kind")
            # The transport identifier is unique even for repeated identical calls.
            data = {k: v for k, v in call.items() if k != "toolCallId"}
            exact_input = call.get("rawInput")
        else:
            title = params.get("tool") or params.get("title")
            data = params.get("input", params)
            exact_input = params.get("input")
        session = self.session_id
        if params.get("sessionId") and params["sessionId"] != session:
            return {"behavior": "deny", "message": "Provider session changed."}
        # Never cache a generic title in isolation.
        scope = ""
        if self.project_tools is None and session and exact_input and title and self.profile != "read_only":
            scope = digest_json([*self.boundary, session])
        response = TOOL_APPROVAL_BROKER.request_and_wait(
            state_dir=self.state_dir, turn_id=self.turn_id, attempt_id=self.attempt_id,
            session_scope=scope, tool_name=str(title or "tool"), tool_input=data,
            timeout_s=self.timeout_s, backend=self.backend, workspace=self.workspace,
        )
        if title == "project_edit" and self.project_tools is not None and response["decision"] == "deny":
            # Only a durable operator answer counts as a decline. Do not infer intent from free text.
            return {"behavior": "deny", "reason": response.get("reason") or "declined"}
        return {
            "behavior": response["decision"],
            "message": str(response.get("decline_words") or response.get("reason") or "Declined by operator"),
        }


class CodexPatchReview:
    """Join a native patch to its approval request, retaining the project write policy."""

    def __init__(self, callback: Callable, cwd: Path, write_policy: dict[str, Any]) -> None:
        self.callback = callback
        self.cwd = cwd
        self.write_policy = write_policy
        self.pending: dict[tuple[str, str, str], list[dict]] = {}

    def observe(self, method: str, params: dict) -> None:
        item = params.get("item")
        if not isinstance(item, dict) or item.get("type") != "fileChange":
            return
        key = (params.get("threadId"), params.get("turnId"), item.get("id"))
        if not all(isinstance(v, str) and v for v in key):
            return
        if method == "item/started":
            self.pending[key] = item.get("changes") or []
        elif method == "item/completed":
            self.pending.pop(key, None)

    def approve(self, thread: str, method: str, params: Any) -> bool:
        from zf.web.headless_agent import _path_allowed_by_write_policy

        if method != "item/fileChange/requestApproval" or not isinstance(params, dict):
            return False
        key = (params.get("threadId"), params.get("turnId"), params.get("itemId"))
        if not all(isinstance(v, str) and v for v in key) or key[0] != thread:
            return False
        changes = self.pending.pop(key, None)
        if not changes or not isinstance(changes, list) or params.get("grantRoot"):
            return False
        targets = []
        directories: dict[str, None] = {}
        for change in changes:
            if not isinstance(change, dict) or not isinstance(change.get("kind"), dict):
                return False
            kind = change["kind"]
            if not isinstance(change.get("diff"), str) or kind.get("type") not in {"add", "delete", "update"}:
                return False
            paths = [change.get("path")]
            if kind.get("move_path") or kind.get("movePath"):
                paths.append(kind.get("move_path") or kind.get("movePath"))
            for path in paths:
                if not isinstance(path, str) or not path:
                    return False
                target = self.cwd / path
                try:
                    if not target.resolve().is_relative_to(self.cwd.resolve()) or target.is_symlink():
                        return False
                    if not _path_allowed_by_write_policy(path, cwd=self.cwd, write_policy=self.write_policy):
                        return False
                except (OSError, RuntimeError, ValueError):
                    return False
                if kind["type"] == "add":
                    try:
                        relative = target.relative_to(self.cwd)
                        if ".." in relative.parts:
                            return False
                        for parent in reversed(relative.parents):
                            folder = self.cwd / parent
                            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                                return False
                            if not folder.exists():
                                directories[parent.as_posix()] = None
                    except (ValueError, OSError):
                        return False
                targets.append(target)

        # The file or a parent symlink may change while the operator reads the card.
        try:
            before = [_target_identity(path) for path in targets]
            payload = {"changes": changes}
            if directories:
                payload["create_directories"] = list(directories)
            result = self.callback({"tool": "apply_patch", "input": payload})
            if result.get("behavior") != "allow" or before != [_target_identity(path) for path in targets]:
                return False
            # Only create ancestors listed in this single-use approval. Walk
            # by descriptor so a concurrent symlink cannot redirect mkdir.
            if directories:
                _create_approved_parents(self.cwd, directories)
            return before == [_target_identity(path) for path in targets]
        except (OSError, RuntimeError):
            return False


def _create_approved_parents(root: Path, directories: dict[str, None]) -> None:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        handles = {Path(): os.open(root, flags)}
        stack.callback(os.close, handles[Path()])
        for relative in directories:
            parent = Path()
            for part in Path(relative).parts:
                child = parent / part
                if child not in handles:
                    if child.as_posix() in directories:
                        os.mkdir(part, dir_fd=handles[parent])
                    handles[child] = os.open(part, flags, dir_fd=handles[parent])
                    stack.callback(os.close, handles[child])
                parent = child


def _target_identity(path: Path) -> tuple:
    resolved = path.resolve()
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return (resolved,)
    return resolved, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
