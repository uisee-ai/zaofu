"""Mechanical safety checks for executable Task Contract commands."""

from __future__ import annotations

import ast
import json
import re
import shlex
from pathlib import PurePosixPath


_INLINE_EVAL_RE = re.compile(
    r"(?<![\w./-])(?:node|python(?:3(?:\.\d+)*)?)\s+"
    r"(?:-e|-c|--eval(?:=|\s+))"
)


def escape_sensitive_inline_eval_errors(command: str) -> list[str]:
    """Reject inline programs whose backslashes cross interpreter layers.

    A raw ``\\`` after ``node -e``/``python -c`` is interpreted once by the
    shell and again by the embedded language. The command can remain valid
    shell syntax while changing the program. Script or test files preserve the
    command identity consumed by candidate verification.
    """

    match = _INLINE_EVAL_RE.search(command)
    if match is None or "\\\\" not in command[match.end():]:
        return []
    return [
        "must not embed escape-sensitive code in node -e/python -c; "
        "move the assertion into a repository test/script file or use a "
        "command without nested backslash escaping"
    ]


def _direct_args(command: str) -> list[str]:
    """Read a direct interpreter command without running the shell or importing a project."""
    try:
        args = shlex.split(command)
    except ValueError:
        return []
    if args[:1] == ["env"]:
        args = args[1:]
    while args and re.match(r"[a-zA-Z_]\w*=", args[0]):
        args.pop(0)
    return args[2:] if args[:2] == ["uv", "run"] else args


def evidence_script_errors(command: str) -> list[str]:
    """Host probes receive an empty output mount, not scripts from Plan prose."""
    if "ZF_EVIDENCE_DIR" not in command:
        return []
    args = _direct_args(command)
    if args and re.fullmatch(r"(?:.*/)?(?:python(?:3(?:\.\d+)?)?|node|bash|sh)", args[0]):
        args = args[1:]
        while args and re.fullmatch(r"-[BEIsu]+|--", args[0]):
            args.pop(0)
    if args and args[0].startswith(("$ZF_EVIDENCE_DIR/", "${ZF_EVIDENCE_DIR}/")):
        return ["cannot load a verification script from the fresh ZF_EVIDENCE_DIR output directory. "
                "Use a project test or script with a declared owner."]
    return []


def _python_args(command: str) -> list[str]:
    args = _direct_args(command)
    if not args or not re.fullmatch(r"(?:.*/)?python(?:3(?:\.\d+)?)?", args[0]):
        return []
    args = args[1:]
    while args and re.fullmatch("-[BEIsu]+", args[0]):
        args.pop(0)
    return args


def inline_python_errors(command: str) -> list[str]:
    """Check the literal program after shell quote removal, including literal exec wrappers."""
    args = _python_args(command)
    if not args or args[0] != "-c" or "$" in command or "`" in command:
        return []
    if len(args) < 2:
        return ["missing inline Python program after -c"]
    try:
        tree = ast.parse(args[1])
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in {"exec", "eval"} and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                ast.parse(node.args[0].value, mode=node.func.id)
    except (SyntaxError, ValueError, RecursionError) as exc:
        return [f"invalid inline Python after shell parsing ({exc}). Use a task-owned test file or fix quoting."]
    return []


def selected_test_errors(task: dict, command: str, tasks: list) -> list[str]:
    """A write-free assembly cannot invent a new named test on a sibling's behalf."""
    if not task.get("write_free") and task.get("root_owner_class") != "assembly":
        return []
    args = _python_args(command)
    if args[:3] != ["-m", "unittest", "discover"]:
        return []

    def option(short: str, long: str = "") -> str:
        for idx, arg in enumerate(args):
            if arg in {short, long} and idx + 1 < len(args):
                return args[idx + 1]
            if long and arg.startswith(long + "="):
                return arg.split("=", 1)[1]
            if arg.startswith(short) and arg != short:
                return arg[len(short):]
        return ""

    selector = option("-k")
    pattern = option("-p", "--pattern")
    if not re.fullmatch(r"test_\w+", selector) or not re.fullmatch(r"[\w./-]+\.py", pattern):
        return []
    path = str(PurePosixPath(option("-s", "--start-directory") or ".") / pattern)

    def covers(paths) -> bool:
        return any(isinstance(p, str) and (path == str(PurePosixPath(p))
                   or PurePosixPath(p) in PurePosixPath(path).parents) for p in paths or ())

    if covers(task.get("verification_read_paths")):
        return []
    for sibling in tasks:
        if not isinstance(sibling, dict) or sibling is task or sibling.get("write_free"):
            continue
        if covers(sibling.get("allowed_paths")) or covers(sibling.get("exclusive_files")):
            if re.search(rf"\b{re.escape(selector)}\b", json.dumps(sibling, ensure_ascii=False)):
                return []
    return [f"no producer for {path} selecting {selector}. Bind the selector to the task writing "
            "that file, declare an existing verification_read_path, or run the owned file without -k."]


def empty_test_run(command: str, output: str) -> bool:
    """A successful process exit alone cannot establish that a suite ran."""
    args = _python_args(command)
    if args[:2] == ["-m", "unittest"]:
        return bool(re.search(r"(?m)^Ran 0 tests? in ", output))
    if args[:2] == ["-m", "pytest"] or re.match(r"^(?:uv run )?pytest(?:\s|$)", command):
        return bool(re.search(r"(?m)^(?:=+ )?no tests ran in ", output))
    return False
