"""Test candidate content and evidence without attributing execution to a provider."""

from types import SimpleNamespace

import pytest

from tests.test_main_bot_team import lab as lab
from zf.web.main_bot_checkpoint_git import capture_workspace_tree, git_output
from zf.web.main_bot_swarm_candidate import (
    combined_evidence, compose, integration_test, run_combined_check,
)
from zf.web.main_bot_swarm_evidence import writer_scope


@pytest.fixture
def candidate(lab):
    _, initial, _, cwd = lab
    ctx = SimpleNamespace(state_dir=cwd.parent / "state", project_root=cwd.parent / "repo")
    (cwd / "a b").write_text("original")
    (cwd / "test_unit.py").write_text("def test_unit(): pass\n")
    (cwd / "test_all.py").write_text(
        "from pathlib import Path\ndef test_combined():\n"
        "    assert not Path('a b').exists() and Path('replacement').read_text() == 'value'\n")
    base = capture_workspace_tree(ctx.state_dir, cwd)
    scope = writer_scope(ctx.state_dir, cwd, base, dict(files=["a b", "replacement"], test="test_unit.py"))
    writer = dict(original=base, head=initial["head"], checkout=initial["checkout_id"], scope=scope, write=True)
    run = dict(id="board-example", binding={"dev": writer}, verified={"dev": "v2"}, scopes={"dev": scope},
               authors=["dev"], integration=integration_test(ctx, {"dev": writer}, "test_all.py"))
    (cwd / "a b").unlink()
    (cwd / "replacement").write_text("value")
    writer["tree"] = capture_workspace_tree(ctx.state_dir, cwd)
    run["posts"] = [dict(stage="work", target="dev", delivery="v2", tree=writer["tree"])]
    post = dict(versions=dict(run["verified"]), number=3)
    return ctx, cwd, run, post


def test_combined_version_pins_additions_deletions_and_original_artifact(candidate):
    ctx, cwd, run, post = candidate
    index = git_output(cwd, "ls-files", "--stage")
    check = post["check"] = compose(ctx, run, post)
    result = run_combined_check(ctx, "default", run, post)
    run["candidate_results"] = {check["request_id"]: result}
    assert combined_evidence(ctx, "default", run, post)["status"] == "passed"
    assert git_output(cwd, "ls-files", "--stage") == index
    assert (cwd / "replacement").read_text() == "value" and not (cwd / "a b").exists()
    with pytest.raises(ValueError, match="evidence"):
        combined_evidence(ctx, "other-project", run, post)
    result["digest"] = "tampered"
    with pytest.raises(ValueError, match="evidence"):
        combined_evidence(ctx, "default", run, post)
    run["verified"]["dev"] = "newer"
    with pytest.raises(ValueError, match="versions changed"):
        compose(ctx, run, post)


def test_combined_rejects_link_and_out_of_scope_changes(candidate):
    ctx, cwd, run, post = candidate
    (cwd / "replacement").unlink()
    (cwd / "replacement").symlink_to(cwd / "test_unit.py")
    run["binding"]["dev"]["tree"] = run["posts"][0]["tree"] = capture_workspace_tree(ctx.state_dir, cwd)
    with pytest.raises(ValueError, match="regular project files"):
        compose(ctx, run, post)
    (cwd / "test_all.py").write_text("def test_changed(): pass\n")
    run["binding"]["dev"]["tree"] = run["posts"][0]["tree"] = capture_workspace_tree(ctx.state_dir, cwd)
    with pytest.raises(ValueError, match="outside"):
        compose(ctx, run, post)


def test_green_test_that_changes_the_candidate_cannot_pass(candidate, monkeypatch):
    ctx, cwd, run, post = candidate
    check = post["check"] = compose(ctx, run, post)

    def mutate(dest, path):
        assert dest != cwd and not (dest / ".git").exists()
        (dest / "replacement").write_text("different")
        return "passed", 0, "1 passed"

    monkeypatch.setattr("zf.web.main_bot_swarm_candidate._run_test", mutate)
    result = run_combined_check(ctx, "default", run, post)
    assert result["status"] == "changed" and (cwd / "replacement").read_text() == "value"
    run["candidate_results"] = {check["request_id"]: result}
    with pytest.raises(ValueError, match="inconclusive"):
        combined_evidence(ctx, "default", run, post)
