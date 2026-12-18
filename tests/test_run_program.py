"""The production preview compiles authored workflows without dispatch or project state."""

from __future__ import annotations

import json
from pathlib import Path
import hashlib
import os
import subprocess
import sys

import pytest

from zf.core.workflow.run_program import compile_run_program
from zf.core.workflow.run_program_schema import RunProgramError, validate_value


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "tests/fixtures/legacy/workflow-programs/cli-compatibility.py"
CONTRACT = EXAMPLE.with_suffix(".contract.json")
SOURCE = EXAMPLE.read_text()
CALL = 'await run.agent("agent.read", step="read", task="Inspect", output="manifest")'


def contract():
    return json.loads(CONTRACT.read_text())


def program(*lines):
    return "async def main(run, request):\n" + "\n".join("    " + line for line in lines) + "\n"


def test_frozen_compilation_and_real_cli_preview(tmp_path):
    frozen = compile_run_program(SOURCE, contract())
    assert frozen["max_operations"] == 20
    assert [s["step"] for s in frozen["steps"]] == ["inventory", "probe", "compare", "review", "report", "verify"]
    assert frozen["source_sha256"] == hashlib.sha256(EXAMPLE.read_bytes()).hexdigest()
    assert compile_run_program(SOURCE + "\n", contract())["compiled_sha256"] != frozen["compiled_sha256"]
    cli = subprocess.run(
        [sys.executable, "-c", "from zf.cli import main; raise SystemExit(main())",
         "flow", "program-preview", "--source", str(EXAMPLE), "--contract", str(CONTRACT)],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, capture_output=True, text=True,
    )
    assert cli.returncode == 0, cli.stderr
    assert json.loads(cli.stdout) == frozen
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("source", "reason"), [
    ("import os\n" + SOURCE, "single bounded"),
    (SOURCE.replace('"host.probe"', '"unregistered"'), "unknown or incompatible"),
    (SOURCE.replace('request["versions"]', 'request["typo"]'), "unknown field"),
    (SOURCE.replace('output="manifest"', 'output="absent"'), "unknown output"),
    (SOURCE.replace('step="review"', 'step="probe"'), "duplicate step"),
    (SOURCE.replace('item_key="change_id"', 'item_key="absent"'), "stable scalar"),
    (program("while True:", "    x = 0", "return {}"), "unsupported statement"),
    (program("import os", "return {}"), "unsupported statement"),
    (program("x = open('preview-should-not-write', 'w')", "return {}"), "unsupported expression"),
    (program("if True:", "    answer = " + CALL, 'return {"answer": answer}'), "undefined variable"),
    (program("for i in range(99):", "    info = " + CALL, "return {}"), "bounded literal"),
    (program("run = 42", "return {}"), "reserved assignment"),
    (program("x = " + CALL.replace('step="read"', 'step="../read"'), "return {}"), "identifier"),
    (program("x = " + CALL.replace('"agent.read"', '"agent.write"'), "return {}"), "unknown or incompatible"),
])
def test_program_rejected_before_dispatch(source, reason):
    with pytest.raises(RunProgramError, match=reason):
        compile_run_program(source, contract())


def test_bounded_loops_and_per_path_costs():
    source = program("for i in range(3):", "    if i == 0:", "        info = " + CALL,
                     "    else:", "        info = " + CALL.replace('"read"', '"other"'), "return {}")
    assert compile_run_program(source, contract())["max_operations"] == 3
    with pytest.raises(RunProgramError, match="exceeds max_operations"):
        compile_run_program(source, {**contract(), "max_operations": 2})
    with pytest.raises(RunProgramError, match="exceeds max_members"):
        compile_run_program(SOURCE, {**contract(), "max_members": 1})


def test_contract_is_closed_and_inputs_are_typed():
    raw = contract()
    request = {"versions": ["v1", "v2"], "probe_scope": "public"}
    validate_value(request, raw["request"], "request")
    for bad in ({**request, "unexpected": True}, {**request, "versions": [1]}, {}):
        with pytest.raises(RunProgramError):
            validate_value(bad, raw["request"], "request")
    with pytest.raises(RunProgramError):
        compile_run_program(SOURCE, {**raw, "extra": 1})
    with pytest.raises(RunProgramError):
        compile_run_program(SOURCE, {**raw, "max_operations": True})
