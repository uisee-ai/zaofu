"""Single-use review of one literal source replacement in local Main Agent Ask."""

from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
from typing import TYPE_CHECKING

from zf.core.security.redaction import redact_obj, redact_text
from zf.web.agent_turn_contract import AgentTurnNotFound
from zf.web.chat_checkout import Checkout, _worktrees, resolve_checkout
from zf.web.managed_project_tools import _LIMIT, _dir_id, _load, _replace, _validate

if TYPE_CHECKING:
    from zf.web.project_command_tools import ProjectCommandTools

_SOURCE = frozenset(".py .js .jsx .mjs .cjs .ts .tsx .css .html .go .rs .java .c .cpp .h .vue .svelte".split())
_EXCLUDED = frozenset("dist build target vendor generated coverage out config scripts tools hooks migrations".split())


def _checkout(tools: ProjectCommandTools) -> Checkout:
    root = tools.project_root
    if root is not None:
        for tree in _worktrees(root):
            if (tree.path == str(tools.root) and tree.head and tree.head.strip("0")
                    and (tree.id == tools.approve.checkout_id if tools.approve.checkout_id else tools.root == root.resolve())
                    and resolve_checkout(root, tree.id, expected_head=tree.head) == tools.root):
                return tree
    raise ValueError


def _change(path: str, text: str, old: str, new: str) -> tuple[dict, bytes]:
    offset = text.find(old)
    if not old.strip() or offset < 0 or text.find(old, offset + 1) != -1 or old == new:
        raise ValueError
    result = text[:offset] + new + text[offset + len(old):]
    data = result.encode()
    if not result.strip() or len(data) > _LIMIT:
        raise ValueError
    for content in (text, result):
        normalized = content.replace("\r\n", "\n")
        if (not all(c.isprintable() or c in "\n\t\u3000" for c in normalized)
                or redact_text(content) != content):
            raise ValueError

    # Remove only identical full lines. Keep all whitespace, including the final newline.
    before, after = text.splitlines(True), result.splitlines(True)
    start = 0
    for left, right in zip(before, after):
        if left != right:
            break
        start += 1
    while min(len(before), len(after)) > start and before[-1] == after[-1]:
        before.pop()
        after.pop()
    if len(before) + len(after) - 2 * start > 80:
        raise ValueError
    removed, added = "".join(before[start:]), "".join(after[start:])
    if len((removed + added).encode()) > 8192:
        raise ValueError
    preview = {
        "path": path, "before_sha256": sha256(text.encode()).hexdigest(), "sha256": sha256(data).hexdigest(),
        "start_line": start + 1, "before": removed, "after": added,
    }
    if redact_obj(preview) != preview:
        raise ValueError
    return preview, data


def review_edit(tools: ProjectCommandTools, args: dict[str, str]) -> tuple[bool, str]:
    if (set(args) != {"path", "old_text", "new_text"} or not tools.reviewed_edits
            or tools.approve.project_tools is not tools or os.environ.get("ZF_PROJECT_SANDBOX")):
        raise ValueError
    path = args["path"]
    if len(path.encode()) > 512 or Path(path).suffix.lower() not in _SOURCE:
        raise ValueError
    parts = path.split("/")
    for part in parts:
        _validate(part)
        if part.lower() in _EXCLUDED:
            raise ValueError
    name = parts.pop()
    if (tools.root / path == tools.state or name.lower().startswith(("setup.", "conftest.", "build."))
            or any(s in name.lower() for s in (".config.", ".generated.", ".min."))):
        raise ValueError

    with tools.lock:
        if tools.edit_declined:
            return False, "Source edit declined or expired. Do not retry this turn."
        try:
            checkout = _checkout(tools)
            with tools._folder(parts) as fd:
                parent = _dir_id(fd)
                version, text = _load(fd, name)
            preview, data = _change(path, text, args["old_text"], args["new_text"])
        except (ValueError, OSError):
            return False, "Check the checkout and supply a unique, changed fragment in a small existing source file."
        try:
            answer = tools.approve({"tool": "project_edit", "input": preview})
        except AgentTurnNotFound:
            tools.edit_declined = True
            return False, "Approval is no longer available. Edit not applied. Do not retry."
        if answer.get("behavior") != "allow":
            tools.edit_declined = True
            if answer.get("reason") == "declined":
                return False, "Operator declined this source edit. No write was made. Do not retry."
            if answer.get("reason") == "approval timed out":
                return False, "Approval timed out. No write was made. Do not retry."
            return False, "Approval is no longer active. No write was made. Do not retry."
        try:
            if checkout != _checkout(tools):
                raise ValueError
            with tools._folder(parts) as fd:
                if parent != _dir_id(fd):
                    raise ValueError
                _replace(fd, name, version, data)
        except (ValueError, OSError):
            tools.edit_declined = True
            return False, "The checkout or file changed, or the write failed. Edit not applied. Stop and report."
        try:
            with tools._folder(parts) as fd:
                if _dir_id(fd) == parent and _load(fd, name)[1].encode() == data:
                    return True, f"Saved and read back {path} (SHA-256 {preview['sha256']}). Run relevant checks."
        except (ValueError, OSError):
            pass
        return False, "The write completed but readback failed. Inspect the file and report. Do not retry."
