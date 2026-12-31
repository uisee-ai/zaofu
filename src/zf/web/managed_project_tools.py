"""Bounded file operations for explicitly provisioned managed Main Agent Ask turns."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat
from threading import Lock
from typing import Any

MODE = "reviewed-files-v1"
GUIDANCE = (
    "Managed Ask: use project_list, project_read and project_write for project source, tests and docs. "
    "Use relative paths and existing directories. project_write takes the full UTF-8 file and asks "
    "the operator once for each change. Respect declines. Never use shell, apply_patch or native file "
    "tools. Tell the operator to run tests from Diff. Do not claim that tests ran."
)
_LIMIT = 32_768
_SUFFIXES = frozenset("""
.py .pyi .js .jsx .cjs .mjs .ts .tsx .vue .svelte .css .scss .html .go .rs .c .cc
.cpp .h .hpp .cs .java .kt .rb .php .swift .sql .md .rst .txt .json .yaml .yml .toml
""".split())
_RESERVED = frozenset("""
zf.yaml zf.yml agents.md claude.md gemini.md events.jsonl kanban.json feature_list.json
session.yaml memory node_modules __pycache__ venv skills channel_roles
""".split())
_TOOLS = {
    "project_list": ("List project source files and folders. Use '.' for the root.", ["path"]),
    "project_read": ("Read one project text file.", ["path"]),
    "project_write": ("Propose creating or replacing one project source, test or doc file. "
                      "Supply the entire file. Operator approval required.", ["path", "content"]),
}


def reviewed_mode() -> bool:
    return os.environ.get("ZF_MANAGED_MAIN_AGENT_TOOLS") == MODE


def eligible(context: dict, cwd: Path, root: Path) -> bool:
    if not reviewed_mode() or context.get("main_agent") is not True:
        return False
    from zf.integrations.controller.binding import managed_config

    managed = managed_config()
    return bool(managed and managed.hosting == "cloud" and managed.project_root
                and managed.project_root.resolve() in root.resolve().parents
                and cwd.resolve() == root.resolve())


def _validate(part: str) -> None:
    if (not part or part.startswith(".") or part != part.strip() or "\\" in part
            or not part.isprintable() or part.lower() in _RESERVED
            or any(word in part.lower() for word in ("secret", "credential", "password", "token", "private_key"))):
        raise ValueError


def _regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= _LIMIT


def _dir_id(fd: int) -> tuple[int, int]:
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


def _load(fd: int, name: str) -> tuple[tuple, str]:
    try:
        file = os.open(name, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return (), ""
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        if not _regular(info):
            raise ValueError
        data = stream.read(_LIMIT + 1)
        if len(data) > _LIMIT or b"\0" in data:
            raise ValueError
        return (info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mode, sha256(data).hexdigest()), data.decode()


def _replace(fd: int, name: str, expected: tuple, content: bytes) -> None:
    temp = ".review-" + secrets.token_hex(16)
    file = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(file, "wb") as out:
            out.write(content)
            if expected:
                os.fchmod(file, expected[3] & 0o777)
        if expected:
            if _load(fd, name)[0] != expected:
                raise ValueError
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


class ProjectTools:
    create_doc_parents = False

    def __init__(self, root: Path, state: Path, approve) -> None:
        self.root = root.resolve(strict=True)
        self.state = state.resolve()
        info = self.root.stat()
        self.identity = info.st_dev, info.st_ino
        self.approve = approve
        self.seen: set[str] = set()
        self.lock = Lock()

    @contextmanager
    def _folder(self, parts: list[str], *, missing: list[str] | None = None,
                create: tuple[int, tuple[int, int]] | None = None):
        flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            if _dir_id(fd) != self.identity:
                raise ValueError
            current = self.root
            for index, part in enumerate(parts):
                current /= part
                if current == self.state:
                    raise ValueError
                if create and index >= create[0]:
                    if index == create[0] and _dir_id(fd) != create[1]:
                        raise ValueError
                    # Fail if another writer supplied a directory during approval.
                    os.mkdir(part, mode=0o755, dir_fd=fd)
                try:
                    child = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    if missing is None:
                        raise
                    missing.extend(parts[index:])
                    break
                os.close(fd)
                fd = child
                for marker in (".git", "zf.yaml"):
                    try:
                        os.stat(marker, dir_fd=fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    raise ValueError
            yield fd
        finally:
            os.close(fd)

    def _list(self, fd: int, path: str) -> str:
        entries = []
        with os.scandir(fd) as listing:
            for item in listing:
                name = item.name
                try:
                    _validate(name)
                    if self.root / path / name == self.state:
                        continue
                    if item.is_dir(follow_symlinks=False):
                        entries.append(name + "/")
                    elif Path(name).suffix.lower() in _SUFFIXES and _regular(item.stat(follow_symlinks=False)):
                        entries.append(name)
                except (OSError, ValueError):
                    continue
                if len(entries) >= 200:
                    break
        return "\n".join(sorted(entries)) or "(empty)"

    def execute(self, name: str, args: dict) -> tuple[bool, str]:
        try:
            if (not isinstance(name, str) or name not in _TOOLS or not isinstance(args, dict)
                    or set(args) != set(_TOOLS[name][1]) or not all(isinstance(s, str) for s in args.values())):
                raise ValueError
            path = args["path"]
            if len(path) > 512:
                raise ValueError
            parts = [] if path == "." else path.split("/")
            for part in parts:
                _validate(part)
            if name == "project_list":
                with self._folder(parts) as fd:
                    return True, self._list(fd, path)
            if not parts or Path(parts[-1]).suffix.lower() not in _SUFFIXES or self.root / path == self.state:
                raise ValueError
            target = parts.pop()
            missing: list[str] = []
            create_docs = (name == "project_write" and self.create_doc_parents
                           and path.startswith("docs/") and target.endswith(".md"))
            if create_docs and self.state in (self.root / path).parents:
                raise ValueError
            with self._folder(parts, missing=missing if create_docs else None) as fd:
                identity = _dir_id(fd)
                before, text = ((), "") if missing else _load(fd, target)
            if name == "project_read":
                return (True, text) if before else (False, "File not found.")
            data = args["content"].encode()
            if len(data) > _LIMIT or b"\0" in data:
                raise ValueError
            if before and text == args["content"]:
                return True, "Unchanged."
            # Serialize approval cards within a turn. Reopen from the pinned root after the wait.
            with self.lock:
                response = self.approve({"tool": name, "input": {
                    "path": path, "before_sha256": before[-1] if before else "new",
                    "content": args["content"], "sha256": sha256(data).hexdigest(),
                }})
                if response.get("behavior") != "allow":
                    return False, "Operator declined or approval expired. Do not retry."
                create = (len(parts) - len(missing), identity) if missing else None
                with self._folder(parts, create=create) as fd:
                    if not create and identity != _dir_id(fd):
                        raise ValueError
                    _replace(fd, target, before, data)
            return True, "Written after operator approval."
        except (ValueError, OSError, RuntimeError):
            return False, "Operation rejected. Check the project path, file size, or changed target."

    @staticmethod
    def specs() -> list[dict]:
        return [
            {"type": "function", "name": name, "description": description, "deferLoading": False,
             "inputSchema": {"type": "object", "properties": {key: {"type": "string"} for key in keys},
                             "required": keys, "additionalProperties": False}}
            for name, (description, keys) in _TOOLS.items()
        ]

    def codex_call(self, params: Any, thread: str, turn: str) -> dict:
        ok, text = False, "Invalid tool call."
        if (thread and turn and isinstance(params, dict) and params.get("threadId") == thread
                and params.get("turnId") == turn and params.get("namespace") is None
                and isinstance(call := params.get("callId"), str) and call and call not in self.seen):
            self.seen.add(call)
            ok, text = self.execute(params.get("tool"), params.get("arguments"))
        return {"success": ok, "contentItems": [{"type": "inputText", "text": text}]}

    def claude_options(self, sdk: Any) -> dict:
        def tool(spec):
            @sdk.tool(spec["name"], spec["description"], spec["inputSchema"])
            async def invoke(args):
                ok, text = await asyncio.to_thread(self.execute, spec["name"], args)
                return {"is_error": not ok, "content": [{"type": "text", "text": text}]}
            return invoke

        server = sdk.create_sdk_mcp_server(name="project", tools=[tool(s) for s in self.specs()])
        return {"tools": [], "strict_mcp_config": True, "mcp_servers": {"project": server},
                "setting_sources": [], "allowed_tools": ["mcp__project__" + spec["name"] for spec in self.specs()]}
