"""Reflect literal owner limits on the editable Main Agent approval card."""

import re
from typing import Any

from zf.runtime.light_flow_contract import TASK_CHECKS_ONLY
from zf.runtime.verification_commands import normalize_verification_commands

# Read only a complete, explicitly exclusive list in the initiating message.
# Other filenames (examples, sources, verification arguments) grant no paths.
_LIMIT = re.compile(
    r"(?:只|仅)(?:允许)?(?:新增|修改|改动|改|更改|变更|创建|写入)|(?:变更|修改|写入)(?:范围)?仅限(?:于)?"
    r"|\bonly\s+(?:edit|add|modify|change|create|touch|write to)\b"
    r"|\b(?:edit|add|modify|change|create|touch)\s+only\b", re.I,
)
_PATH = re.compile(r"(?:\./)?(?:[\w.@+-]+/)*[\w.@+-]+\.[a-zA-Z0-9_-]+")
_COMMAND_LIMIT = re.compile(
    r"\bcontract\.verification\s*(?:只写|只用|仅写|仅用|仅运行|only\b(?:\s+run\b)?)\s*[:：]?\s*", re.I,
)


def bind_owner_limits(contract: dict[str, Any], message: str) -> str:
    """Narrow an omitted scope, never expand a proposed allowance on conflict."""
    lists = []
    for match in _LIMIT.finditer(message):
        if re.search(r"(?:\bnot\s+|不要|不应|不能|并非|不是|禁止)\s*$", message[:match.start()], re.I):
            continue
        clause = re.split(r"[。；;，！？!\n]|\.(?=\s|$)", message[match.end():], 1)[0].strip(" :：")
        if not re.match(r"[`'\"\s]*[\w./@+-]+(?:/|\.[a-zA-Z0-9])", clause):
            continue
        paths = []
        for part in re.split(r"\s*(?:[,、]\s*(?:and\s+)?|与|和|及|\s+and\s+)\s*", clause, flags=re.I):
            if paths:
                part = re.sub(r"^(?:新增|修改|add|edit|modify)\s+", "", part.strip(), flags=re.I)
            path = part.strip().strip("`'\"").removeprefix("./")
            if not _PATH.fullmatch(path) or set(path.split("/")) & {".", "..", ".git"}:
                return "Specify the complete contract.scope as project-relative files before approval."
            paths.append(path)
        lists.append(list(dict.fromkeys(paths)))
    if lists:
        scope = contract.get("scope") or lists[0]
        if (not isinstance(scope, list) or not all(isinstance(path, str) for path in scope)
                or any(set(paths) != set(scope) for paths in lists)):
            return "The proposed contract.scope differs from the owner's file list. Confirm the exact files."
        contract["scope"] = scope

    if contract.get("work_item_kind") == "issue":
        # A literal scope hint is part of the reviewed evidence, never an IssueFlow setting.
        surfaces = set(re.findall(
            r"(?:^|[。；;，,\n]|\.\s+)\s*`?change_surface\s*=\s*(auto|library|backend_library|api|ui|fullstack)"
            r"`?(?=\s*(?:[。；;，,\n]|\.(?:\s|$)|$))", message,
        ))
        if surfaces:
            evidence = contract.get("evidence_contract", {})
            if not isinstance(evidence, dict):
                return "contract.evidence_contract must be an object."
            surface = next(iter(surfaces))
            if len(surfaces) > 1 or evidence.get("change_surface", surface) != surface:
                return "Confirm one change_surface matching the requested Issue."
            contract["evidence_contract"] = {**evidence, "change_surface": surface}

    limits = list(_COMMAND_LIMIT.finditer(message))
    if not limits and TASK_CHECKS_ONLY in (contract.get("constraints") or []):
        return "An exclusive verification command requires an explicit owner instruction."
    for limit in limits:
        command = str(contract.get("verification") or "").strip()
        tail = message[limit.end():].lstrip("`")
        if not command or not tail.startswith(command) or not re.match(
            r"^`?(?:[，。；\n]|\.(?:\s|$)|$)", tail[len(command):].strip(" \t")
        ):
            return "The proposed verification must match the owner's exact command."
        validation = contract.get("validation") or {}
        if not isinstance(validation, dict):
            return "contract.validation must be an object."
        try:
            checks = normalize_verification_commands(command, validation=validation)
        except (TypeError, ValueError) as error:
            return str(error)
        if [row["command"] for row in checks] != [command]:
            return "The proposed validation differs from the owner's exact command."
        constraints = contract.setdefault("constraints", [])
        if not isinstance(constraints, list):
            return "contract.constraints must be a list."
        if TASK_CHECKS_ONLY not in constraints:
            contract["constraints"] = [*constraints, TASK_CHECKS_ONLY]
    return ""
