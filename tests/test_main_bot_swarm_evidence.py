"""A writer's file list and regression remain pinned across revisions."""

import pytest

from tests.test_main_bot_team import lab as lab
from zf.web.main_bot_checkpoint_git import capture_workspace_tree
from zf.web.main_bot_swarm_evidence import check_scope, request_check, writer_scope


def test_writer_cannot_broaden_scope_by_modifying_the_test(lab):
    _, _, _, cwd = lab
    state = cwd.parent / "state"
    test = cwd / "test_contact.py"
    test.write_text("def test_id(): assert True\n")
    original = capture_workspace_tree(state, cwd)
    scope = writer_scope(state, cwd, original, dict(files=["next_id"], test=test.name))
    binding = dict(original=original, scope=scope, tree=original)
    with pytest.raises(ValueError, match="changed version"):
        request_check({"posts": []}, {}, binding)
    (cwd / "next_id").write_text("3")
    check_scope(state, cwd, binding, capture_workspace_tree(state, cwd))
    test.write_text("def test_id(): pass\n")
    with pytest.raises(ValueError, match="outside"):
        check_scope(state, cwd, binding, capture_workspace_tree(state, cwd))
