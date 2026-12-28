"""A mixed PRD decision must precede verified source and directory confirmation."""

import subprocess
from pathlib import Path

import pytest

from tests.test_web_workflow_proposals import _prd_client
from tests.test_workflow_clarification import API, HEADERS, PROMPT, prd_candidate
from zf.cli.flow import build_flow_intake
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.workflow_clarification import merge_questions, review_questions
from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
from zf.runtime.workflow_registered_controller import controller_catalog
from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request, revise_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis
from zf.runtime.workflow_synthesis_consumer import consume_workflow_synthesis_operations

RID = "workflow-3aeff896b78db6fc"
SOURCE = f"artifacts/intake/{RID}.json"
QUESTION = "请确认是否使用本次已确认的需求清单作为需求来源，并以当前 Product Pulse 项目根目录作为落地目录，仅修改其中的 app？"
ANSWER = (f"确认使用本次已确认的需求清单 {SOURCE} 作为需求来源，使用当前 Product Pulse 项目根目录（.）作为落地目录，"
          "仅修改 app 下的 Node 应用与新增测试。保留标准 PRD v5.2 和 Plan 人工审批。")
OBJECTIVE = (
    "将以下内容作为完整需求清单，按标准完整 PRD v5.2 工作流交付 Product Pulse 交班异常清单。"
    "当前交班时最近更新的健康服务 Search 排最前，降级的 Catalog 却在最后。新增 GET /api/attention，"
    "返回筛选排序后的完整原记录 JSON 数组，保留原记录全部字段。新增 GET /attention，返回服务端渲染 HTML，"
    "各记录依次展示名称、状态和原始 UTC 时间。两个入口仅展示 degraded 和 warning，degraded 优先，"
    "同状态按更新时间倒序，同状态同时间保持输入顺序。验收时先看到 Catalog，再看到 Checkout，不显示 Search。"
    "保持首页、原有接口及原有六项测试不变。仅修改 app 下的 Node 应用并新增测试，不引入依赖。"
    "新增自动化测试覆盖两个入口、过滤、状态优先级、时间倒序及同时间稳定排序。从项目根目录运行 npm test --prefix app，"
    "原有六项及新增测试全部通过。仅交付本地 sample 分支，不对外发布。需求来源与落地目录由 Owner 在工作流中确认。"
    "保留 Plan 人工审批，批准前禁止实施。p95_budget_ms=650"
)


def pulse_candidate(request, questions, objective=OBJECTIVE):
    result = prd_candidate(request, questions)
    controller = "zaofu-prd-v5-2-production-codex"
    entry = controller_catalog()[controller]
    result["short_flow_spec"].update(purpose=objective, parameters={
        "controller_id": controller, "controller_digest": entry["digest"],
        "verification_commands": ["npm test --prefix app"],
        "approval_requirements": {"plan": "required", "source_quotes": ["保留 Plan 人工审批" if objective == OBJECTIVE else "保留 Plan 审批"]},
    })
    result["completion_profile"] = entry["completion_profile"]
    return result


def setup_pulse(root, monkeypatch, questions, target="", objective=OBJECTIVE):
    for args in (("init", "-b", "sample"), ("-c", "user.name=Test", "-c", "user.email=test@example.test",
                                           "commit", "--allow-empty", "-m", "test: initialize")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    (root / "app").mkdir()
    client, state = _prd_client(root, monkeypatch)
    intake = build_flow_intake(kind="auto", request_id=RID, objective=objective, target_root=target,
                               backend="mock", project_id="demo", output=root / f"docs/intake/{RID}.md")
    writer = EventWriter(EventLog(state / "events.jsonl"))
    ready = revise_workflow_request(state, Path(intake["workflow_input_manifest_ref"]),
                                    actor="test", confirm=True, writer=writer)
    run_workflow_synthesis(state_dir=state, project_root=root, config=load_config(root / "zf.yaml"),
                           writer=writer, request_id=RID, actor="test",
                           candidate_result=pulse_candidate(ready, questions, objective))
    return client, state, writer


def payload(detail):
    return {"request_id": RID, "intake_ref": detail["links"]["intake_ref"],
            "expected_revision": detail["result"]["revision"],
            "expected_requirement_digest": detail["result"]["requirement_spec_digest"],
            "open_questions": [], "confirm": True}


def test_dedupe_the_recorded_directory_question_before_storage_and_on_legacy_reads():
    assert merge_questions([QUESTION], "prd", ["target_root"]) == [QUESTION]
    assert review_questions({"selected_flow_family": "PrdFlow", "open_questions": [QUESTION, PROMPT]}) == [QUESTION]


@pytest.mark.parametrize("typed", [None, "app"])
def test_answer_preserves_scope_then_only_explicit_confirmation_can_prepare(tmp_path, monkeypatch, typed):
    client, state, writer = setup_pulse(tmp_path, monkeypatch, [QUESTION])
    detail = client.get(API + "workflow-requests/" + RID).json()
    assert detail["input_confirmation"] is None
    answers = [{"question": QUESTION, "answer": ANSWER}]
    data = {**payload(detail), "clarification_answers": answers}
    if typed:
        data["target_root"] = typed
    response = client.post(API + "workflow-clarify", headers=HEADERS, json=data)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "clarifying"
    pending = client.get(API + "workflow-requests/" + RID).json()
    assert QUESTION not in pending["result"]["open_questions"]
    assert pending["requirement"]["clarification_answers"] == answers
    assert pending["requirement"]["source_ref"] == ""
    assert pending["requirement"]["target_root"] == (typed or "")
    offer = pending["input_confirmation"]
    assert offer["source"] == SOURCE and offer["target"] == (typed or ".")
    confirm = {**payload(pending), "confirm_intake_digest": offer["digest"], "target_root": offer["target"]}
    assert client.post(API + "workflow-clarify", headers=HEADERS,
                       json={**confirm, "confirm_intake_digest": "bad"}).status_code == 409
    assert client.post(API + "workflow-clarify", headers=HEADERS,
                       json={**confirm, "target_root": ".."}).status_code == 422
    response = client.post(API + "workflow-clarify", headers=HEADERS, json=confirm)
    assert response.status_code == 200, response.text
    updated = response.json()["result"]
    assert updated["status"] == "ready" and updated["revision"] == 4
    for doc in (hydrate_workflow_requirement(state, updated), hydrate_request_workflow_input_manifest(state, updated)):
        assert doc["source_ref"] == SOURCE and doc["target_root"] == (typed or ".")
        assert doc["clarification_answers"][0] == answers[0]
    prepared = client.post(API + "workflow-submit", headers=HEADERS, json={
        "request_id": RID, "intake_ref": confirm["intake_ref"], "kind": "prd", "apply": False,
        "expected_revision": updated["revision"], "expected_requirement_digest": updated["requirement_spec_digest"],
        "allow_missing_env": True,
    })
    assert prepared.status_code == 202, prepared.text
    monkeypatch.setattr("zf.runtime.workflow_synthesis.run_workflow_synthesis",
                        lambda **kw: run_workflow_synthesis(**kw, candidate_result=pulse_candidate(updated, [QUESTION])))
    assert consume_workflow_synthesis_operations(state_dir=state, project_root=tmp_path,
        config=load_config(tmp_path / "zf.yaml"), writer=writer, limit=1) >= 1
    final = client.get(API + "workflow-requests/" + RID).json()
    assert final["status"] == "proposed", final.get("preparation")
    assert not final["proposal"]["open_questions"]
    assert not writer.event_log.query(event_type="workflow.invoke.requested")


def test_previously_entered_target_still_requires_an_explicit_source(tmp_path, monkeypatch):
    client, state, _ = setup_pulse(tmp_path, monkeypatch, [], target="app")
    detail = client.get(API + "workflow-requests/" + RID).json()
    assert detail["status"] == "clarifying"
    assert detail["input_confirmation"]["target"] == "app"
    assert not hydrate_workflow_requirement(state, load_workflow_request(state, RID))["source_ref"]


@pytest.mark.parametrize("keep_remaining", [True, False])
def test_more_questions_must_be_answered_before_offering_a_source(tmp_path, monkeypatch, keep_remaining):
    other = "需要保留旧版首页吗？"
    client, _, _ = setup_pulse(tmp_path, monkeypatch, [QUESTION, other])
    detail = client.get(API + "workflow-requests/" + RID).json()
    partial = {**payload(detail), "clarification_answers": [{"question": QUESTION, "answer": ANSWER}],
               "open_questions": [other] if keep_remaining else [], "confirm": not keep_remaining}
    assert client.post(API + "workflow-clarify", headers=HEADERS, json=partial).status_code == 200
    next_detail = client.get(API + "workflow-requests/" + RID).json()
    assert next_detail["result"]["open_questions"] == [other]
    assert next_detail["input_confirmation"] is None
    rest = {**payload(next_detail), "clarification_answers": [{"question": other, "answer": "保留"}]}
    assert client.post(API + "workflow-clarify", headers=HEADERS, json=rest).status_code == 200
    pending = client.get(API + "workflow-requests/" + RID).json()
    assert pending["input_confirmation"]["source"] == SOURCE
    assert pending["requirement"]["clarification_answers"] == partial["clarification_answers"] + rest["clarification_answers"]


def test_old_client_directory_answer_is_not_authorization(tmp_path, monkeypatch):
    client, _, writer = setup_pulse(tmp_path, monkeypatch, [QUESTION])
    detail = client.get(API + "workflow-requests/" + RID).json()
    answers = [{"question": QUESTION, "answer": ANSWER}, {"question": PROMPT, "answer": "."}]
    response = client.post(API + "workflow-clarify", headers=HEADERS,
                           json={**payload(detail), "clarification_answers": answers})
    assert response.status_code == 200, response.text
    pending = client.get(API + "workflow-requests/" + RID).json()
    assert pending["requirement"]["target_root"] == "." and pending["requirement"]["source_ref"] == ""
    assert pending["input_confirmation"]["target"] == "."
    assert not writer.event_log.query(event_type="workflow.invoke.requested")
