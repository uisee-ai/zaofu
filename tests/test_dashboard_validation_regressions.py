"""Contracts reproduced by the isolated PRD handoff and approval journey."""
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from tests.test_main_bot_spec008 import _setup_state
from tests.test_operator_plan_preview import _artifacts, _preview
from tests.test_plan_artifact_package import _run_contract
from zf.core.config.workflow_profiles import expand_prd_flow
from zf.runtime.plan_artifact_package import build_plan_artifact_package, write_plan_artifact_package
from zf.web.agent_conversation_store import AgentConversationStore
from zf.web.main_bot_prd import _extract_acceptance_criteria
from zf.web.main_bot_threads import MainBotThreadMetaStore
from zf.web.server import create_app


def test_numbered_acceptance_keeps_continuations_and_excludes_goals():
    criteria = [f"**AC-{n:02}** 条件 {n}" for n in range(1, 11)]
    last = "**AC-11（筛选）**\n- 301 条筛到 300 条\n  1. " + "x" * 240 + " HTTP 422"
    md = "## 目标\n- 工作台\n## 业务验收标准\n- " + "\n- ".join(criteria)
    md += "\n\n" + last + "\n## 非目标\n- NO"
    assert _extract_acceptance_criteria(md) == criteria + [last]


@pytest.mark.parametrize("defaults,override,expected", [
    ({}, {}, "medium"),
    ({"modelReasoningEffort": "high"}, {}, "high"),
    ({"model_reasoning_effort": "high"}, {"discovery": "low"}, "low"),
])
def test_fast_plan_preserves_reasoning_precedence(defaults, override, expected):
    spec = expand_prd_flow({"prdReadiness": "approved", "roleDefaults": defaults,
                            "roleReasoningEfforts": override})
    role = next(r for r in spec["roles"] if r["name"] == "flow-discovery")
    assert role["model_reasoning_effort"] == expected


def test_approval_fanout_copy_and_immutable_port(tmp_path):
    state, _, payload = _artifacts(tmp_path)
    obj = {"tasks": [{"task_id": "API", "role": "dev", "allowed_paths": ["api.py"],
                      "verification": "python3 -m unittest tests.test_api"}]}
    original = state / payload["task_map_ref"]
    original.write_text(json.dumps(obj, indent=2))
    body = json.dumps(obj, sort_keys=True).encode()
    port = {"logical_name": "task_map", "artifact_kind": "task_map", "schema_version": "task-map.v1",
            "producer_stage_id": "plan", "ref": "artifacts/bound.json",
            "sha256": hashlib.sha256(body).hexdigest()}
    bound = state / port["ref"]
    bound.write_bytes(body)
    package = build_plan_artifact_package(
        workflow_run_id="run-1", flow_kind="prd", producer_stage_id="plan",
        run_contract=_run_contract(state), plan_revision="r1", task_map_generation="g1",
        produced=[port], required_ports=["task_map"],
    )
    descriptor = write_plan_artifact_package(state, package)
    payload.update(workflow_run_id="run-1", plan_artifact_package_ref=descriptor["ref"],
                   plan_artifact_package_digest=descriptor["sha256"])
    result = _preview(state, payload)
    assert not result["artifacts_error"]
    assert result["digest_source"] == "bound_task_map"
    assert result["refs"]["task_map_ref"] == port["ref"]
    assert _preview(state, dict(payload, workflow_run_id="other"))["artifacts_error"]
    from zf.runtime.plan_revision_scope import validate_changed_task_ids
    from zf.runtime.plan_approval_state import decide_pending_plan
    from zf.core.events.model import ZfEvent
    from zf.core.events.log import EventLog
    from zf.core.events.writer import EventWriter

    assert validate_changed_task_ids(["API"], request=payload, state_dir=state, project_root=tmp_path) == ["API"]
    writer = EventWriter(EventLog(state / "events.jsonl"))
    document = state / "artifacts" / "review.md"
    payload.update(plan_artifact_ref="artifacts/review.md")
    writer.append(ZfEvent(type="plan.approval.requested", actor="zf-cli", origin="kernel", payload=payload))
    result, error = decide_pending_plan(writer, state_dir=state, plan_id="evt-plan",
                                        event_type="plan.approved", payload={}, project_root=tmp_path)
    assert result is None and "unavailable" in error
    document.write_bytes((state / "artifacts/plan.md").read_bytes())
    original.write_text(original.read_text().replace("api.py", "other.py"))
    result, error = decide_pending_plan(writer, state_dir=state, plan_id="evt-plan",
                                        event_type="plan.approved", payload={}, project_root=tmp_path)
    assert result is None and "mismatch" in error
    assert not any(event.type == "plan.approved" for event in writer.event_log.read_all())
    assert "mismatch" in _preview(state, payload)["artifacts_error"]
    bound.write_bytes(original.read_bytes())
    assert "digest mismatch" in _preview(state, payload)["artifacts_error"]


def test_fork_search_and_archive_keep_the_original_message_boundary(tmp_path):
    root, state = _setup_state(tmp_path)
    store = AgentConversationStore(state)
    scope = dict(project_id="default", conversation_id="kanban-agent:default", thread_id="orders")
    first, _ = store.add_message(**scope, role="user", origin="web", content="复核码为R8Q2，筛选")
    fork = store.fork(first["message_id"], project_id="default", new_thread_id="fork")
    store.add_message(**scope, role="assistant", origin="agent", content="R8Q2 later K7M4")
    meta = MainBotThreadMetaStore(state)
    with TestClient(create_app(state, project_root=root)) as client:
        api = "/api/projects/default/main-bot/"
        hits = client.get(api + "search?q=R8Q2").json()["items"]
        assert sorted(x["thread_id"] for x in hits) == ["fork", "orders", "orders"]
        scoped = client.get(api + "search?q=R8Q2&thread_id=fork&limit=1").json()["items"]
        assert [item["message_id"] for item in scoped] == [first["message_id"]]
        assert not client.get(api + "search?q=K7M4&thread_id=fork").json()["items"]
        meta.update_thread(**dict(scope, thread_id=fork["thread_id"]), patch={"archived": True})
        data = client.get(api + "overview").json()
        assert data["counts"]["archived"] == 1
        assert not any(t["thread_id"] == "fork" for t in data["threads"])
        assert any(t["thread_id"] == "fork" for t in client.get(
            api + "overview?include_archived=true").json()["threads"])


def test_digest_renders_literal_paths_and_marks_shortened_commands():
    from zf.runtime.plan_digest import render_plan_digest

    digest = render_plan_digest([{
        "task_id": "API", "allowed_paths": ["api/__init__.py", "app/a|b.py"],
        "verification": "python -m pytest " + "a" * 65,
    }])
    assert "`api/__init__.py`" in digest and r"`app/a\|b.py`" in digest
    assert "` … |" in digest


def test_main_prd_approval_keeps_nested_criteria_in_the_task_contract(tmp_path, monkeypatch):
    from tests.test_main_bot_spec009 import _make_git_project
    from zf.core.task.store import TaskStore

    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "approve-prd")
    root, state, cfg = _make_git_project(tmp_path)
    criteria = [
        "AC-05 冻结候选\nrun checks",
        "AC-06\n#### 冻结候选的内核验收\n- network=none\n"
        "#### 候选通过后的独立产品验收\n##### Browser\n"
        "Owner external_qa\nhttp://127.0.0.1:37120/handover.html\n"
        "agent-browser --session reader --cdp 37130",
        "AC-07\nCheck the downloaded CSV.",
    ]
    md = "# Release PRD\n## 验收标准\n### " + "\n### ".join(criteria) + "\n## 工程附录\n- excluded"
    route = "/api/projects/default/main-bot/threads/kanban:default/prd"
    with TestClient(create_app(state, project_root=root, config=cfg)) as client:
        client.headers["X-ZF-Web-Token"] = "approve-prd"
        published = client.post(route + "/publish", json={"markdown": md})
        assert published.status_code == 201, published.text
        ref = {k: published.json()[k] for k in ("revision", "artifact_ref", "artifact_digest")}
        approved = client.post(route + "/approve", json={**ref, "auto_match_workflow": True})
        assert approved.status_code == 200, approved.text
        task = TaskStore(state / "kanban.json").get(approved.json()["task_id"])
        assert task.contract.acceptance_criteria == criteria


@pytest.mark.parametrize("marker", ["```", "~~~~"])
def test_main_prd_nested_sections_respect_fences_and_sibling_boundaries(marker):
    item = (f"AC-01 Browser\n#### Example\n{marker}sh\n# output\n### AC-99\n"
            f"{marker}\n- download file\n#### Details\n- verify contents")
    md = f"## Acceptance\n### {item}\n### Appendix\n- unrelated\n## Goals\n- ignored"
    assert _extract_acceptance_criteria(md) == [item]
