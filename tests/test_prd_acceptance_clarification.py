"""Independent acceptance starts with a confirmed latency budget on the current PRD."""

import pytest

from tests.test_prd_input_confirmation import (
    ANSWER, API, HEADERS, QUESTION, RID, SOURCE, payload, setup_pulse,
)
from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
from zf.runtime.workflow_requests import hydrate_workflow_requirement

PULSE = (
    "Product Pulse 交班时，最近更新的健康服务 Search 排最前，降级的 Catalog 却在最后。"
    "请做一份交班异常清单，既要网页也要接口。"
    "新增 GET /api/attention 返回原记录完整数组，GET /attention 显示服务端 HTML，各记录依次列名称、状态和原始 UTC 时间。"
    "仅展示 degraded、warning，降级排前，同状态按更新时间倒序，同状态同时间保持输入顺序。"
    "应该先看到 Catalog 再看到 Checkout，不显示 Search。"
    "保持首页、原有接口及原有六项测试不变。"
    "只改 app 下的 Node 应用和新增测试，不引入依赖，补自动化覆盖两种入口及排序，从项目根运行 npm test --prefix app。"
    "只交付本地 sample 分支，不对外发布。"
    "请把以上内容当作完整需求清单，走标准完整 PRD v5.2 工作流，请现在给出可审批的工作流提案。"
    "需求来源与落地目录由我在工作流里确认，请保留 Plan 审批，批准前不要实施。"
    "\n另请验收同状态同时间、空列表和不同时间的数据。"
    "记录当前运行的实际需求来源，不复用旧运行编号。"
)


def test_pulse_missing_budget_stays_in_clarification_until_owner_answers(tmp_path, monkeypatch):
    client, state, writer = setup_pulse(tmp_path, monkeypatch, [QUESTION], objective=PULSE)

    def current():
        return client.get(API + "workflow-requests/" + RID).json()

    def clarify(detail, **updates):
        response = client.post(API + "workflow-clarify", headers=HEADERS, json={**payload(detail), **updates})
        assert response.status_code == 200, response.text
        return current()

    detail = current()
    questions = detail["result"]["open_questions"]
    assert detail["status"] == "clarifying"
    assert QUESTION in questions
    assert len(questions) == 2
    budget, = [q for q in questions if "p95" in q]
    assert not detail["input_confirmation"]
    pending = clarify(detail, clarification_answers=[{"question": QUESTION, "answer": ANSWER}])
    assert pending["result"]["open_questions"] == [budget]
    for invalid in ("先不定", "0", "-10", "100 ms or 200 ms"):
        pending = clarify(pending, clarification_answers=[{"question": budget, "answer": invalid}])
        assert pending["status"] == "clarifying"
        assert pending["result"]["open_questions"] == [budget]
        assert not pending["input_confirmation"]
    answer = {"question": budget, "answer": "758.5 ms"}
    approved = clarify(pending, clarification_answers=[answer])
    offer = approved["input_confirmation"]
    assert offer["source"] == SOURCE and offer["target"] == "."
    final = clarify(approved, confirm_intake_digest=offer["digest"], target_root=".")
    assert final["status"] == "ready"
    for doc in (hydrate_workflow_requirement(state, final["result"]),
                hydrate_request_workflow_input_manifest(state, final["result"])):
        assert doc["source_ref"] == SOURCE
        assert doc["clarification_answers"][1] == answer
    assert not writer.event_log.query(event_type="workflow.invoke.requested")


def test_pulse_plan_cannot_replace_the_owner_limit_or_use_an_array(tmp_path):

    from tests.test_product_acceptance_agent import spec
    from tests.test_product_acceptance_plan_replay import _admit
    from tests.test_workflow_proposal import _request
    from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
    from zf.core.events import ZfEvent
    from zf.runtime.plan_artifact_package import PlanArtifactPackageError, admit_plan_artifact_package_for_payload
    from zf.runtime.plan_candidate_preflight import _product_acceptance_spec_errors
    from zf.runtime.workflow_acceptance_budget import budget_question

    service, payload, kwargs, _ = _admit(tmp_path)
    requirement = {"objective": PULSE, "kind": "prd", "confirmed": True}
    answer = {"question": budget_question(requirement), "answer": "p95_budget_ms=758.5"}
    request = _request(service.state_dir, requirement_fields={**requirement, "clarification_answers": [answer]})
    event = ZfEvent(type="workflow.invoke.accepted", origin="kernel", payload={
        **request, "request_revision": request["revision"], "workflow_run_id": kwargs["workflow_run_id"],
    })
    service.writer.event_log.append(event)
    kwargs["metadata"]["product_acceptance"] = {"independent_role": PRODUCT_AGENT}
    body = payload["plan_ports"][0]["body"]

    def preflight():
        return _product_acceptance_spec_errors(
            body, task_map={}, manifest={"workflow_run_id": kwargs["workflow_run_id"]},
            flow_kind="prd", flow_metadata=kwargs["metadata"], state_dir=service.state_dir,
        )

    checks = spec()["independent_checks"]
    for invalid, reason in (([checks], "independent_checks"), (checks, "p95_budget_ms")):
        body["independent_checks"] = invalid
        with pytest.raises(PlanArtifactPackageError, match=reason):
            admit_plan_artifact_package_for_payload(events=[event], **kwargs)
        assert reason in preflight()[0]["message"]
    body["independent_checks"] = {**checks, "p95_budget_ms": 758.5}
    assert not preflight()
    assert admit_plan_artifact_package_for_payload(events=[event], **kwargs)["plan_artifact_package_digest"]


def test_clarification_respects_independent_scope_and_explicit_limits():
    from zf.runtime.workflow_acceptance_budget import approved_budget_ms
    from zf.runtime.workflow_clarification import prd_questions

    generic = {"objective": PULSE, "target_root": ".", "source_ref": SOURCE}
    assert not prd_questions([], generic, registered=True)
    for text in ("p95_budget_ms=450", "p95 <= 450 ms", "p95不超过450毫秒",
                 "至少测 3 次；p95 不超过 450 ms；保留每次原始数据。"):
        requirement = {**generic, "objective": PULSE + "\n" + text}
        assert approved_budget_ms(requirement) == 450
        assert not prd_questions([], requirement, registered=True, independent=True)
    for text in ("p95_budget_ms=0", "do not use p95_budget_ms=80", "例如 p95 不超过 450 ms",
                 "p95 <= 50 ms or 70 ms", "p95_budget_ms=1, p95_budget_ms=2", "p95 <= 100 s"):
        requirement = {**generic, "objective": text}
        assert approved_budget_ms(requirement) is None
        prompt, = prd_questions([], requirement, registered=False, independent=True)
        assert "p95_budget_ms" in prompt


@pytest.mark.parametrize("fields", [
    {"objective": "至少测 3 次，p95 不超过 450 ms，保留每次原始数据。"},
    {"objective": "p95_budget_ms=1,500 ms"},
    {"objective": "p95_budget_ms=1,5"},
    {"objective": "Do not adopt this limit, p95 <= 450 ms"},
    {"objective": "之前观测到的延迟，p95 不超过 450 毫秒"},
    {"objective": "Do not use the following example:\np95_budget_ms=90"},
    {"objective": "Measure latency", "clarification_answers": [
        {"question": "What was the old p95?", "answer": "p95 <= 450 ms"},
    ]},
])
def test_ambiguous_or_unrelated_limits_require_explicit_owner_confirmation(fields):
    from zf.runtime.workflow_acceptance_budget import approved_budget_ms, budget_question
    from zf.runtime.workflow_clarification import prd_questions

    question = budget_question(fields)
    assert approved_budget_ms(fields) is None
    assert prd_questions([], fields, registered=True, independent=True) == [question]
    confirmed = {**fields, "clarification_answers": [{"question": question, "answer": "1500 ms"}]}
    assert approved_budget_ms(confirmed) == 1500
    assert prd_questions([], confirmed, registered=True, independent=True) == []
