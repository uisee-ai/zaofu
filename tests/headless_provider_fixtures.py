"""Subprocess fixtures for tests of streaming, cancellation and durable WebChat turns."""

import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from zf.web import project_sandbox
from zf.web.project_command_tools import ProjectCommandTools


def install_fake_claude_cli(monkeypatch: pytest.MonkeyPatch, script: Path) -> list[int]:
    """Run only this fixture's captured Python source, preserving real pipes and process lifetime."""
    command = [sys.executable, str(script)]
    source = script.read_text(encoding="utf-8")
    root = script.parent.resolve()
    launches: list[int] = []

    def launch(args: list[str], cwd: Path, env: dict[str, str], tools: ProjectCommandTools) -> subprocess.Popen:
        if (args[:2] != command or not isinstance(tools, ProjectCommandTools)
                or tools.root.resolve() != root or Path(cwd).resolve() != root):
            raise OSError("Unexpected provider command or project in fake CLI fixture")
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", source, *args[2:]],
            cwd=root, env={}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        launches.append(process.pid)
        return process

    monkeypatch.setenv("ZF_KANBAN_AGENT_CLAUDE_HEADLESS_CMD", shlex.join(command))
    monkeypatch.setattr(project_sandbox, "launch_cli", launch)
    return launches
