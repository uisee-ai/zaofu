"""Scope-check paths in Git verification pathspecs."""

import pytest

from zf.runtime.task_map import validate_task_map_payload
from zf.runtime.verification_path_refs import command_path_refs


@pytest.mark.parametrize("extra,allowed", [
    ("':(exclude)tests/test_sla.py'", True),
    ("':(exclude)other/test_private.py'", False),
    ("':(exclude)../other/file.py'", False),
    ("':(exclude)tests/test_sla.py' && cat other/secret.txt", False),
])
def test_issue_light_git_diff_exclusions_are_scoped(extra, allowed):
    result = validate_task_map_payload({
        "schema_version": "task-map.v1",
        "tasks": [{
            "task_id": "ISSUE", "title": "Check change boundary", "wave": 1,
            "allowed_paths": ["desk/sla.py", "tests/test_sla.py"],
            "allowed_paths_reason": "Own the boundary check and regression.",
            "validation": {"commands": [{
                "id": "check", "owner": "task_verify", "tier": "runtime",
                "command": "git diff --exit-code HEAD -- . ':(exclude)desk/sla.py' " + extra,
            }]},
        }],
    })
    assert result.passed is allowed, result.errors
    if not allowed:
        assert any("outside" in issue for issue in result.errors)


def test_pathspec_magic_does_not_change_ordinary_shell_operands():
    assert command_path_refs("cat ':(exclude)desk/sla.py'") == [":(exclude)desk/sla.py"]
