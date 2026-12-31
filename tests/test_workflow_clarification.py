"""One explicit PRD confirmation must bind real inputs, without authorizing a run."""

import json
from pathlib import Path

import pytest

from tests.test_web_workflow_proposals import _prd_client
from tests.e2e.test_intake_semantic_handoff_mock_e2e import candidate
from zf.cli.flow import build_flow_intake
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.workflow_clarification import merge_questions, review_questions
from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
from zf.runtime.workflow_requests import (
    hydrate_workflow_requirement,
    load_workflow_request,
    revise_workflow_request,
)
from zf.runtime.workflow_synthesis import run_workflow_synthesis
from zf.runtime.workflow_synthesis_consumer import consume_workflow_synthesis_operations

API = "/api/projects/default/"
RID = "browser-game"
HEADERS = {"x-zf-web-token": "test-token"}
PROMPT = "Please provide target_root for prd."
QUESTION = ("确认输入。是否将已有需求清单 artifacts/intake/browser-game.json 绑定为 source_ref，"
            "并将项目根目录（.）绑定为 target_root？")


def test_legacy_projection_and_generation_keep_independent_questions():
    legacy = {"selected_flow_family": "PrdFlow", "open_questions": [QUESTION, PROMPT]}
    assert review_questions(legacy) == [QUESTION]
    assert legacy["open_questions"] == [QUESTION, PROMPT]
    assert merge_questions(["使用哪个目标目录？"], "prd", ["target_root"]) == ["使用哪个目标目录？"]
    assert merge_questions([QUESTION, QUESTION, "Keep music?", "Keep  music?"], "prd", ["target_root"]) == [
        QUESTION, "Keep music?"]
    assert merge_questions(["Use target_root_backup?"], "prd", ["target_root"]) == ["Use target_root_backup?", PROMPT]
    assert merge_questions(["Which source_root?"], "refactor", ["source_root", "target_root"]) == [
        "Which source_root?", "Please provide target_root for refactor."]
    assert merge_questions([PROMPT], "prd", []) == []


def prd_candidate(request, questions):
    result = candidate(request)
    result.update(selected_flow_family="PrdFlow", open_questions=questions)
    result["short_flow_spec"].update(flow_family="PrdFlow", purpose="Build a race game.")
    return result


def setup_request(root, monkeypatch, questions):
    client, state = _prd_client(root, monkeypatch)
    intake = build_flow_intake(kind="auto", request_id=RID, objective="Build a race game.",
                               backend="mock", project_id="demo", output=root / f"docs/intake/{RID}.md")
    writer = EventWriter(EventLog(state / "events.jsonl"))
    ready = revise_workflow_request(state, Path(intake["workflow_input_manifest_ref"]),
                                    actor="test", confirm=True, writer=writer)
    run_workflow_synthesis(state_dir=state, project_root=root, config=load_config(root / "zf.yaml"),
                           writer=writer, request_id=RID, actor="test",
                           candidate_result=prd_candidate(ready, questions))
    detail = client.get(API + "workflow-requests/" + RID).json()
    assert detail["status"] == "clarifying", detail.get("reason")
    return client, state, detail


def confirmation(detail):
    return {"request_id": RID, "intake_ref": detail["links"]["intake_ref"],
            "expected_revision": detail["result"]["revision"],
            "expected_requirement_digest": detail["result"]["requirement_spec_digest"],
            "confirm_intake_digest": detail["input_confirmation"]["digest"],
            "target_root": ".", "open_questions": [], "confirm": True}


@pytest.mark.parametrize("questions", [[QUESTION], []])
def test_confirmation_binds_intake_and_target_and_resynthesizes(tmp_path, monkeypatch, questions):
    client, state, detail = setup_request(tmp_path, monkeypatch, questions)
    assert detail["result"]["open_questions"] == (questions or [PROMPT])
    payload = confirmation(detail)
    source = detail["input_confirmation"]["source"]
    assert source == f"artifacts/intake/{RID}.json"
    response = client.post(API + "workflow-clarify", headers=HEADERS, json=payload)
    assert response.status_code == 200, response.text
    updated = response.json()["result"]
    assert updated["revision"] == 3 and updated["status"] == "ready"
    spec = hydrate_workflow_requirement(state, updated)
    manifest = hydrate_request_workflow_input_manifest(state, updated)
    for data in [spec, manifest]:
        assert data["source_ref"] == source and data["target_root"] == "."
        assert data["clarification_answers"] == [
            {"question": (questions or [PROMPT])[0], "answer": f"source_ref={source}, target_root=."}]
    assert client.post(API + "workflow-clarify", headers=HEADERS, json=payload).status_code == 409
    log = EventLog(state / "events.jsonl")
    prepared = client.post(API + "workflow-submit", headers=HEADERS, json={
        "request_id": RID, "intake_ref": payload["intake_ref"], "kind": "prd",
        "expected_revision": updated["revision"], "expected_requirement_digest": updated["requirement_spec_digest"],
        "apply": False, "allow_missing_env": True,
    })
    assert prepared.status_code == 202, prepared.text
    monkeypatch.setattr("zf.runtime.workflow_synthesis.run_workflow_synthesis",
                        lambda **kwargs: run_workflow_synthesis(**kwargs, candidate_result=prd_candidate(updated, [])))
    assert consume_workflow_synthesis_operations(state_dir=state, project_root=tmp_path,
        config=load_config(tmp_path / "zf.yaml"), writer=EventWriter(log), limit=1) >= 1
    preview = client.get(API + "workflow-requests/" + RID).json()
    assert preview["status"] == "proposed", preview.get("preparation")
    assert preview["proposal"]["request_revision"] == 3
    assert not preview["lifecycle"]["submitted"]
    assert not log.query(event_type="workflow.invoke.requested")


@pytest.mark.parametrize("case", ["escape", "symlink", "modified", "stale", "unconfirmed", "missing_digest", "wrong_ref"])
def test_confirmation_rejects_unreviewed_inputs(tmp_path, monkeypatch, case):
    client, state, detail = setup_request(tmp_path, monkeypatch, [QUESTION])
    payload = confirmation(detail)
    if case == "escape":
        payload["target_root"] = ".."
    elif case == "symlink":
        (tmp_path / "outside").symlink_to(tmp_path.parent)
        payload["target_root"] = "outside"
    elif case == "modified":
        path = Path(payload["intake_ref"])
        path.write_text(json.dumps(json.loads(path.read_text())))
    elif case == "stale":
        payload["expected_revision"] -= 1
    elif case == "unconfirmed":
        payload["confirm"] = False
    elif case == "missing_digest":
        del payload["expected_requirement_digest"]
    else:
        payload["intake_ref"] = "docs/prd/request.md"
    response = client.post(API + "workflow-clarify", headers=HEADERS, json=payload)
    assert response.status_code in (409, 422), response.text
    assert load_workflow_request(state, RID)["revision"] == 2


def test_independent_decision_is_not_preapproved(tmp_path, monkeypatch):
    _, _, detail = setup_request(tmp_path, monkeypatch, [QUESTION, "Keep previous games?"])
    assert detail["input_confirmation"] is None
    assert detail["result"]["open_questions"] == [QUESTION, "Keep previous games?"]


def test_combined_business_request_stays_manual(tmp_path, monkeypatch):
    question = QUESTION[:-1] + "，并删除旧游戏？"
    _, _, detail = setup_request(tmp_path, monkeypatch, [question])
    assert detail["input_confirmation"] is None
    assert detail["result"]["open_questions"] == [question]


def test_confirmation_respects_a_changed_project_directory(tmp_path, monkeypatch):
    (tmp_path / "games").mkdir()
    client, state, detail = setup_request(tmp_path, monkeypatch, [QUESTION])
    response = client.post(API + "workflow-clarify", headers=HEADERS, json={
        **confirmation(detail), "target_root": "games", "source_ref": "/another/project",
    })
    assert response.status_code == 200
    spec = hydrate_workflow_requirement(state, response.json()["result"])
    assert spec["target_root"] == "games"
    assert spec["source_ref"] == detail["input_confirmation"]["source"]


def test_manual_answer_cannot_silently_accept_a_binding(tmp_path, monkeypatch):
    client, state, detail = setup_request(tmp_path, monkeypatch, [QUESTION])
    payload = confirmation(detail)
    del payload["confirm_intake_digest"], payload["target_root"]
    payload["clarification_answers"] = [{"question": QUESTION, "answer": "No, change the plan first."}]
    response = client.post(API + "workflow-clarify", headers=HEADERS, json=payload)
    assert response.status_code == 200
    spec = hydrate_workflow_requirement(state, response.json()["result"])
    assert not spec["source_ref"] and not spec["target_root"]


def test_business_question_defers_only_mechanical_target_to_source_confirmation(tmp_path, monkeypatch):
    question = "Which browsers must be supported?"
    client, state, detail = setup_request(tmp_path, monkeypatch, [question, PROMPT])
    assert detail["result"]["open_questions"] == [question]
    assert not detail.get("input_confirmation")
    response = client.post(API + "workflow-clarify", headers=HEADERS, json={
        "request_id": RID, "intake_ref": detail["links"]["intake_ref"],
        "expected_revision": detail["result"]["revision"],
        "expected_requirement_digest": detail["result"]["requirement_spec_digest"],
        "clarification_answers": [{"question": question, "answer": "Chromium"}],
        "confirm": True, "open_questions": [],
    })
    assert response.status_code == 200, response.text
    updated = client.get(API + "workflow-requests/" + RID).json()
    assert updated["input_confirmation"]["target"] == "."
    assert updated["status"] == "clarifying"
    assert not EventLog(state / "events.jsonl").query(event_type="workflow.invoke.requested")
