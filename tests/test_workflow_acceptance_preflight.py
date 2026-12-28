"""Release regressions for commands emitted by the plan and its read-only assembly task."""

import pytest

from zf.runtime.task_map import validate_task_map_payload


def assembly(command, *, producer="", reads=()):
    return {"tasks": [
        {"task_id": "FILTER", "allowed_paths": ["tests/test_filter.py"], "description": producer,
         "verification": ["python3 -m unittest discover -s tests -p test_filter.py"]},
        {"task_id": "VIEW", "allowed_paths": ["tests/test_view.py"],
         "description": "Implement test_offline_download", "verification": ["python3 -m unittest"]},
        {"task_id": "ASSEMBLY", "write_free": True, "root_owner_class": "assembly",
         "allowed_paths": [], "blocked_by": ["FILTER", "VIEW"], "verification_read_paths": list(reads),
         "verification": [command]},
    ]}


@pytest.mark.parametrize("command", [
    """python3 -c 'exec("print('equal, surplus, empty: OK')")'""",
    """python -c "assert ("bad quotes" in 'input')" """,
    """python3 -c 'exec("assert 1 == ")'""",
])
def test_plan_checks_embedded_python_without_executing_it(command):
    errors = validate_task_map_payload(assembly(command)).errors
    assert any("ASSEMBLY" in error and "inline Python" in error for error in errors), errors


def test_quoted_python_and_test_producer(tmp_path):
    marker = tmp_path / "must-not-run"
    command = f"""python3 -c 'from pathlib import Path; Path("{marker}").touch()'"""
    assert not validate_task_map_payload(assembly(command)).errors
    assert not marker.exists()
    selected = "python3 -m unittest discover -s tests -p test_view.py -k test_offline_download -v"
    assert not validate_task_map_payload(assembly(selected)).errors
    wrong = selected.replace("test_view.py", "test_filter.py")
    errors = validate_task_map_payload(assembly(wrong)).errors
    assert any("test_offline_download" in error and "test_filter.py" in error for error in errors)
    assert not validate_task_map_payload(assembly(wrong, producer="Write test_offline_download")).errors
    assert not validate_task_map_payload(assembly(wrong, reads=["tests/test_filter.py"])).errors
    assert not validate_task_map_payload(assembly("python3 -m unittest discover -s tests -v")).errors


@pytest.mark.parametrize("command", [
    'python3 "$ZF_EVIDENCE_DIR/compose.py"',
    'env LD_LIBRARY_PATH=/opt/lib node "${ZF_EVIDENCE_DIR}/offline.cjs"',
    'uv run python -B "$ZF_EVIDENCE_DIR/integration.py"',
    'bash "$ZF_EVIDENCE_DIR/validate"',
    '"$ZF_EVIDENCE_DIR/check"',
])
def test_plan_cannot_use_a_fresh_evidence_directory_as_a_script_source(command):
    errors = validate_task_map_payload(assembly(command)).errors
    assert any("ZF_EVIDENCE_DIR" in error and "script" in error for error in errors)


@pytest.mark.parametrize("command", [
    'node qa/screen.cjs "$ZF_EVIDENCE_DIR/board.png"',
    'python3 -c \'print(42)\' > "$ZF_EVIDENCE_DIR/count"',
    'python3 tests/probe.py --out "$ZF_EVIDENCE_DIR/test.py"',
])
def test_plan_can_use_an_evidence_directory_for_output(command):
    assert not validate_task_map_payload(assembly(command)).errors
