"""Extract repository path references from verification commands."""

from __future__ import annotations

import ast
import re
import shlex


_CODE_ARGUMENT_FLAGS = {
    "-c",
    "-e",
    "-ec",
    "-lc",
    "-lec",
    "--command",
    "--eval",
}
_SHELL_COMMAND_SEPARATORS = {"&&", "||", ";", "|", "&"}
_RUNTIME_PATH_VALUE_FLAGS = {"--state-dir"}
_DOCKER_VALUE_FLAGS = {
    "--env", "-e", "--mount", "--volume", "-v", "--workdir", "-w",
    "--user", "-u", "--network", "--entrypoint", "--name", "--publish", "-p",
    "--hostname", "--add-host", "--platform", "--tmpfs", "--pull",
}
_OCI_DIGEST_REF_RE = re.compile(
    r"^(?:[A-Za-z0-9._-]+(?::[0-9]+)?/)+"
    r"[A-Za-z0-9._-]+@sha256:[0-9a-fA-F]{64}$"
)


def _difflib_method(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "difflib":
        return node.attr
    return ""


def _without_diff_labels(command: str) -> str:
    """Mask literal difflib headers only in a complete, non-expanding Python heredoc."""
    if "difflib." not in command:
        return command
    header, _, source = command.partition("\n")
    match = re.fullmatch(r"""python3?[ \t]+-[ \t]+<<[ \t]*(['"])(\w+)\1[ \t]*""", header)
    if not match:
        return command
    body, _, end = source.rstrip("\n").rpartition("\n")
    if end != match[2] or end in body.splitlines() or "\r" in body:
        return command
    try:
        tree = ast.parse(body)
    except (SyntaxError, ValueError, RecursionError):
        return command
    imported = next((name for stmt in tree.body if isinstance(stmt, ast.Import)
                     for name in stmt.names if name.name == "difflib" and not name.asname), None)
    if not imported:
        return command

    # AST offsets are UTF-8 bytes. Leave other appearances of the very same
    # literal visible to the scope check, even on the same line.
    lines = [bytearray(line, "utf-8") for line in body.split("\n")]
    functions = {"unified_diff", "context_diff"}
    for node in ast.walk(tree):
        if node is imported:
            continue
        # A rebound module or function may take real filesystem operands.
        if (getattr(node, "name", None) in {"difflib", "*"}
                or (isinstance(node, ast.alias) and node.asname == "difflib")
                or (isinstance(node, ast.arg) and node.arg == "difflib")
                or (isinstance(node, ast.Name) and node.id == "difflib" and not isinstance(node.ctx, ast.Load))
                or (isinstance(node, ast.Attribute) and _difflib_method(node) and not isinstance(node.ctx, ast.Load))):
            return command
        if not isinstance(node, ast.Call) or node.lineno <= imported.lineno:
            continue
        method = _difflib_method(node.func)
        if method == "diff_bytes":
            if not node.args or _difflib_method(node.args[0]) not in functions:
                continue
        elif method not in functions:
            continue
        label_type = bytes if method == "diff_bytes" else str
        for keyword in node.keywords:
            value = keyword.value
            if (keyword.arg in {"fromfile", "tofile"} and isinstance(value, ast.Constant)
                    and isinstance(value.value, label_type) and value.lineno == value.end_lineno):
                line = lines[value.lineno - 1]
                start, stop = value.col_offset, value.end_col_offset
                line[start:stop] = b"x" * (stop - start)
    return "\n".join([header, *(line.decode() for line in lines), end])


def command_path_refs(command: str) -> list[str]:
    try:
        tokens = shlex.split(_without_diff_labels(command))
    except ValueError:
        return []
    refs: list[str] = []
    skip_code_argument = False
    skip_runtime_path_value = False
    docker_run = len(tokens) >= 2 and tokens[0] == "docker" and tokens[1] == "run"
    docker_image_seen = not docker_run
    skip_docker_value = False
    command_position = True
    git_diff = git_paths = False
    for index, token in enumerate(tokens):
        normalized = str(token).strip()
        if command_position:
            git_diff = tokens[index:index + 2] == ["git", "diff"]
            git_paths = False
        if git_diff and token == "--":
            git_paths = True
        elif git_paths and token.startswith(":(exclude)"):
            # Check the underlying repository path. Other Git magic and
            # ordinary executable arguments retain their original spelling.
            token = token.removeprefix(":(exclude)")
        if docker_run and index < 2:
            continue
        if docker_run and not docker_image_seen:
            if skip_docker_value:
                skip_docker_value = False
                continue
            if normalized in _DOCKER_VALUE_FLAGS:
                skip_docker_value = True
                continue
            if any(normalized.startswith(f"{flag}=") for flag in _DOCKER_VALUE_FLAGS):
                continue
            if normalized.startswith("-"):
                continue
            # The first non-option after docker run is the image name. Docker
            # runtime identifiers and mount destinations are not repository
            # paths; only the command after the image belongs to this gate.
            docker_image_seen = True
            command_position = True
            continue
        if normalized in _SHELL_COMMAND_SEPARATORS:
            command_position = True
            skip_code_argument = False
            skip_runtime_path_value = False
            continue
        if skip_code_argument:
            skip_code_argument = False
            command_position = False
            continue
        if skip_runtime_path_value:
            skip_runtime_path_value = False
            command_position = False
            continue
        lowered = normalized.lower()
        if lowered in _CODE_ARGUMENT_FLAGS:
            skip_code_argument = True
            command_position = False
            continue
        if lowered in _RUNTIME_PATH_VALUE_FLAGS:
            skip_runtime_path_value = True
            command_position = False
            continue
        # The executable selects the host tool, not a repository input. Keep
        # relative command paths in scope so project-owned scripts still need
        # an explicit task claim. Package-manager shims are generated
        # dependency tools, however, and are not task-owned source paths.
        if command_position and normalized.startswith("/"):
            command_position = False
            continue
        if command_position and normalized.startswith(
            ("./node_modules/.bin/", "node_modules/.bin/")
        ):
            command_position = False
            continue
        command_position = False
        for cleaned in _path_ref_candidates_from_shell_token(token):
            if "::" in cleaned:
                cleaned = cleaned.split("::", 1)[0]
            if _looks_like_path_ref(cleaned):
                refs.append(cleaned)
    return list(dict.fromkeys(refs))


def _path_ref_candidates_from_shell_token(token: str) -> list[str]:
    name, assignment, value = str(token).partition("=")
    if assignment and name == "PYTHONPATH":
        # POSIX Python search roots are separate inputs, not one colon-named
        # file. Bare roots still denote directories and must be scope checked.
        return [
            part if "/" in part or part.startswith("$") else f"./{part}"
            for part in value.split(":")
            if part
        ]
    cleaned = _clean_path_ref_token(token)
    if not cleaned or cleaned.startswith("-") or "://" in cleaned:
        return []
    if cleaned.startswith("$("):
        inner = cleaned[2:].strip()
        if inner.endswith(")"):
            inner = inner[:-1].strip()
        try:
            inner_tokens = shlex.split(inner)
        except ValueError:
            inner_tokens = inner.split()
        out: list[str] = []
        for inner_token in inner_tokens:
            out.extend(_path_ref_candidates_from_shell_token(inner_token))
        return out
    if any(ch.isspace() for ch in cleaned):
        return []
    if "=" in cleaned and not cleaned.startswith(("./", "../", "/")):
        cleaned = cleaned.rsplit("=", 1)[-1]
    cleaned = _clean_path_ref_token(cleaned)
    return [cleaned] if cleaned else []


def _clean_path_ref_token(token: str) -> str:
    cleaned = str(token or "").strip().strip("'\"")
    return cleaned.rstrip(".,;:)]}，。；：、）】》")


def _looks_like_path_ref(token: str) -> bool:
    if token in {".", ".."}:
        return False
    # Content-addressed OCI image names use slash-separated repository names,
    # but they are runtime identifiers rather than repository filesystem refs.
    if _OCI_DIGEST_REF_RE.fullmatch(token):
        return False
    if token.startswith(("./", "../", "/")):
        return True
    return "/" in token and not token.startswith("-")
