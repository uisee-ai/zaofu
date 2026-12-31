"""Reproduce release acceptance failures at product entry points."""

from unittest.mock import Mock

import pytest

from zf.cli.project_controller import PRD_LIGHT_CONTROLLER_V52, draft_project_controller
from zf.web.project_command_tools import ProjectCommandTools


@pytest.mark.parametrize("stack", ["node", ""])
def test_light_controller_binds_actual_package_scripts(tmp_path, stack):
    app = tmp_path / "app"
    app.mkdir()
    (app / "package.json").write_text('{"scripts":{"test":"node --test"}}')
    docs = draft_project_controller(
        controller_id=PRD_LIGHT_CONTROLLER_V52,
        project_root=tmp_path,
        project_name="pulse",
        stack=stack,
    )
    config = next(d["spec"] for d in docs if d["kind"] == "ZfConfig")
    assert config["quality_gates"]["static"]["required_checks"] == [
        "npm test --prefix app"
    ]


def test_approved_prd_can_create_missing_doc_parents(tmp_path):
    approval = Mock(profile="project_writer", return_value={"behavior": "deny"})
    tools = ProjectCommandTools(tmp_path, tmp_path / "state", approval, "chat")
    target = tmp_path / "docs/design/proposal.md"
    args = {"path": "docs/design/proposal.md", "content": "Project requirements"}
    assert not tools.execute("project_write", args)[0]
    assert approval.call_count == 1 and not (tmp_path / "docs").exists()
    approval.return_value = {"behavior": "allow"}
    assert tools.execute("project_write", args)[0]
    assert target.read_text() == args["content"]


def test_prd_rejects_replaced_parent_during_review(tmp_path):
    def replace(_):
        (tmp_path / "docs").symlink_to(tmp_path / "elsewhere")
        return {"behavior": "allow"}

    (tmp_path / "elsewhere").mkdir()
    tools = ProjectCommandTools(
        tmp_path,
        tmp_path / "state",
        Mock(profile="project_writer", side_effect=replace),
        "chat",
    )
    assert not tools.execute(
        "project_write", {"path": "docs/design/a.md", "content": "no"}
    )[0]
    assert not list((tmp_path / "elsewhere").iterdir())


def test_overlapping_catalog_reads_share_probe_but_not_thread_defaults(
    tmp_path, monkeypatch
):
    from concurrent.futures import Future, ThreadPoolExecutor
    from threading import Event
    from zf.web.main_bot_runtime import provider_model_catalog

    started, joined, release = Event(), Event(), Event()
    calls = []

    def discover(root, **kwargs):
        calls.append(kwargs["thread_key"])
        started.set()
        release.wait(3)
        return {"models": [{"model": "available"}]}

    monkeypatch.setattr("zf.web.kanban_model_catalog.codex_model_catalog", discover)

    class ObservableFuture(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout=timeout)

    monkeypatch.setattr("zf.web.main_bot_runtime.Future", ObservableFuture)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(provider_model_catalog, tmp_path, thread_key="main")
        assert started.wait(2)
        second = pool.submit(provider_model_catalog, tmp_path, thread_key="main")
        try:
            assert joined.wait(2)
        finally:
            release.set()
        assert first.result()["models"] == second.result()["models"]
    provider_model_catalog(tmp_path, thread_key="other")
    assert calls == ["main", "other"]


def test_both_plan_routes_preserve_retry_lineage():
    from zf.runtime.plan_port_briefing import (
        inline_plan_contract_lines,
        plan_artifact_contract_lines,
    )

    for render in (inline_plan_contract_lines, plan_artifact_contract_lines):
        instructions = "\n".join(render())
        assert "reuse the admitted source_index content exactly" in instructions
        assert (
            "requirement_spec bound to its supplied artifact reference" in instructions
        )
