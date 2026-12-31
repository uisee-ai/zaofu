"""Keep Issue Light writer checks separate from workflow completion evidence."""

import json

import pytest

from zf.core.config.loader import load_config
from zf.core.events import EventLog, EventWriter, ZfEvent
from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.light_flow import light_preview_scope_blockers, maybe_synthesize_light_task_map
from zf.runtime.task_workflow_plans import task_workflow_binding_digest
from zf.runtime.workflow_request_acceptance import bind_task_workflow_inputs
from zf.web.headless_agent import KanbanHeadlessAgent
from zf.web.headless_methods import read_builtin_guide
from zf.web.proposal_extraction import extract_action_proposal


REGRESSION = "先补 HTTP 回归测试并记录修复前的失败，再修复并证明新旧测试通过。"
DELIVERY = "独立 Verify 和 Judge，只交付报告与可复验的候选提交，不合并不推送。"
MIXED = "报告提供修复前新增 HTTP 测试的失败证据、修复后新旧测试全部通过的结果、候选提交标识、独立 Verify 的复验结果及 Judge 的裁定。"
REQUEST = "请在当前项目用 5.2 Issue Light 单任务修复，仅修改 app/server.mjs 和 app/tests/server.test.mjs，不改页面。"
COMMAND = "npm test --prefix app"


@pytest.mark.parametrize("message", [
    f"{REQUEST}\n4. {REGRESSION}\n5. {DELIVERY}",
    "Prepare an Issue Light fix. Show red and green HTTP tests. Report the candidate and independent verdicts.",
], ids=["chinese", "english"])
def test_main_sees_issue_light_evidence_boundaries_before_any_task_exists(tmp_path, message):
    agent = KanbanHeadlessAgent(state_dir=tmp_path / "state", project_root=tmp_path)
    context = {"operation_kind": "kanban_turn", "requested_action": "chat-orchestrator", "main_agent": True}
    prompt = agent._build_prompt(task_id="", message=message, context=context, isolated=True)
    for guide in (prompt, read_builtin_guide("Task")):
        for token in ("contract.acceptance_criteria", "task_verify", "contract.constraints", "independent Verify",
                      "contract.evidence_contract.change_surface", "create-task", "prepare_workflow=true",
                      "workflow-config-propose", "route_id"):
            assert token in guide
    other = agent._build_prompt(task_id="", message=message, context={**context, "team_member": True}, isolated=True)
    assert "contract.acceptance_criteria" not in other
    assert "contract.evidence_contract.change_surface" not in other


def _issue(tmp_path, criteria, *, policy=None):
    proposal = extract_action_proposal(json.dumps({"action_proposal": {
        "action": "create-task",
        "intent": {"decision": "propose_action", "source_quote": REQUEST},
        "payload": {"title": "Fix Product Pulse status filtering", "prepare_workflow": True, "contract": {
            "work_item_kind": "issue", "behavior": "Filter GET /api/pulse by exact status",
            "verification": COMMAND, "verification_tiers": ["runtime"],
            "acceptance_criteria": criteria, "constraints": [DELIVERY],
        }},
    }}), user_message=f"{REQUEST}\n4. {REGRESSION}\n5. {DELIVERY}")
    assert proposal["valid"], proposal["validation_error"]
    root = Task(id="ROOT", title="Pulse", contract=TaskContract(**proposal["payload"]["contract"]))
    state = tmp_path / "state"
    store = TaskStore(state / "kanban.json")
    store.add(root)
    params, binding, _, _ = bind_task_workflow_inputs({}, root, task_contract_digest=task_workflow_binding_digest(root))
    requirement = {"request_id": "pulse", "kind": "issue", "task_input_binding": binding, **params}
    path = tmp_path / "zf.yaml"
    path.write_text("""apiVersion: zaofu.dev/v1
kind: IssueFlow
metadata: {name: pulse-issue}
spec: {topology: light, backend: mock, issueRef: pulse.md}
---
apiVersion: zaofu.dev/v1
kind: ZfConfig
metadata: {name: pulse}
spec: {version: "1.0", project: {name: pulse, state_dir: state}}
""")
    config = load_config(path)
    if policy is not None:
        units = config.workflow.work_units
        units.enabled, units.split_quality.mode, units.split_quality.max_acceptance_criteria = policy
    blockers = light_preview_scope_blockers(config, requirement=requirement, flow_kind="IssueFlow", state_dir=state)
    event = maybe_synthesize_light_task_map(
        event=ZfEvent(type="issue.requested", actor="operator", task_id=root.id, payload=requirement),
        config=config, state_dir=state, event_writer=EventWriter(EventLog(state / "events.jsonl")),
        events=[], task_store=store,
    )
    return requirement, blockers, event, state / "artifacts/pulse/task_map.json"


def test_judge_is_never_reinterpreted_as_candidate_verify_for_mixed_report(tmp_path):
    criteria = [{"id": "ac-54e1c3df045a38ef", "statement": MIXED, "verification_owner": "judge"}]
    _, blockers, event, path = _issue(tmp_path, criteria)
    assert blockers and blockers[0]["kind"] == "light_task_contract_invalid"
    assert "contract.constraints" in blockers[0]["message"]
    assert event.type == "run.goal.blocked"
    assert not path.exists()


def test_issue_light_retains_local_evidence_and_independent_acceptance(tmp_path):
    from zf.runtime.impl_self_check import ImplSelfCheckError, completion_payload_template, normalize_impl_self_check
    from zf.runtime.task_contract_snapshot import build_task_contract_snapshot
    from zf.runtime.verification_result import VerificationResultError, validate_verification_acceptance

    criteria = [
        {"id": "AC-1", "verification_owner": "task_verify", "statement": "GET /api/pulse?status=warning 只返回 Checkout。"},
        {"id": "AC-2", "verification_owner": "task_verify", "statement": REGRESSION},
    ]
    requirement, blockers, event, path = _issue(tmp_path, criteria)
    assert not blockers and event.type == "task_map.ready"
    assert DELIVERY in requirement["constraints"]
    assert requirement["acceptance"] == [item["statement"] for item in criteria]
    task = json.loads(path.read_text())["tasks"][0]
    assert task["acceptance_criteria"] == criteria
    assert task["verification"] == COMMAND
    assert "independent Verify" in task["description"] and "Judge" in task["description"]
    writer = Task(id=task["task_id"], title=task["title"], contract=TaskContract(
        acceptance_criteria=task["acceptance_criteria"], verification=task["verification"],
        validation=task["validation"], scope=task["allowed_paths"],
    ))
    snapshot = build_task_contract_snapshot(
        writer, workflow_run_id="pulse", task_map_generation_id="g1", base_commit="a" * 40, task_ref=path.name,
    )
    target = {"target_commit": "b" * 40, "contract_snapshot_ref": "snapshot.json", "contract_snapshot_digest": "d" * 64}
    payload = completion_payload_template(
        contract_snapshot=snapshot, task_item=target, task_id=writer.id, run_id="pulse",
        child_id="fix-lane-0", commit=target["target_commit"],
    )
    body = payload["impl_self_check"]
    body["command_receipts"][0]["evidence_refs"] = ["tests.log"]
    for row in body["acceptance_results"]:
        row["evidence_refs"] = ["tests-before.log", "tests.log"]
    normalize_impl_self_check(payload, contract_snapshot=snapshot, target_snapshot=target)
    body["acceptance_results"][-1]["status"] = "blocked"
    with pytest.raises(ImplSelfCheckError, match="AC-2"):
        normalize_impl_self_check(payload, contract_snapshot=snapshot, target_snapshot=target)
    result = {"verification_owner": "task_verify", "requirement_results": [
        {"acceptance_id": "AC-1", "status": "passed", "verification_owner": "task_verify"},
    ]}
    with pytest.raises(VerificationResultError, match="AC-2"):
        validate_verification_acceptance(result, snapshot)


def test_no_keyword_based_waiver_for_an_already_approved_mixed_criterion(tmp_path):
    from zf.runtime.task_contract_snapshot import normalize_acceptance_criteria
    from zf.runtime.verification_commands import acceptance_required_for_stage

    criteria = [
        {"id": "ac-54e1c3df045a38ef", "statement": MIXED, "verification_owner": "task_verify", "mandatory": True},
        "The HTTP payload retains the Verify and Judge labels.",
        {"id": "AC-C", "statement": "Check the frozen build", "verification_owner": "candidate_verify"},
    ]
    _, blockers, event, path = _issue(tmp_path, criteria)
    assert not blockers and event.type == "task_map.ready"
    task = json.loads(path.read_text())["tasks"][0]
    assert task["acceptance_criteria"] == criteria
    rows = normalize_acceptance_criteria(task["acceptance_criteria"], task_id=task["task_id"], contract_revision="")
    assert all(row["mandatory"] for row in rows)
    assert [acceptance_required_for_stage(row, verification_owner="impl_self_check") for row in rows] == [
        True, True, False,
    ]
    assert all(acceptance_required_for_stage(row, verification_owner="candidate_verify") for row in rows)


def _pulse_criteria():
    checks = [
        "No filter", "warning", "healthy", "degraded", "Empty filter", "Warning", "unknown",
        "HTTP 200 and JSON", "Record and field order", "Failing regression", "Full suite after the fix",
    ]
    return [{"id": f"AC-{n:02d}", "verification_owner": "task_verify", "statement": text}
            for n, text in enumerate(checks, 1)]


def test_issue_light_preview_and_entry_match_the_writer_limit(tmp_path):
    from zf.runtime.light_flow import light_verification_blockers

    criteria = _pulse_criteria()
    requirement, preview, event, path = _issue(tmp_path, criteria, policy=(True, "blocking", 8))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(requirement))
    config = load_config(tmp_path / "zf.yaml")
    config.workflow.work_units.enabled = True
    config.workflow.work_units.split_quality.mode = "blocking"
    config.workflow.work_units.split_quality.max_acceptance_criteria = 8
    state = tmp_path / "state"
    preflight = light_verification_blockers(
        config=config, flow_kind="issue", state_dir=state, manifest_ref=str(manifest),
    )
    for blockers in (preview, preflight):
        assert len(blockers) == 1 and blockers[0]["severity"] == "STOP"
        assert "has 11 acceptance criteria, max is 8" in blockers[0]["message"]
    assert event.type == "run.goal.blocked"
    assert event.payload["reason"] == preview[0]["message"] == preflight[0]["message"]
    assert not path.exists()
    assert TaskStore(state / "kanban.json").get("ROOT").contract.acceptance_criteria == criteria


@pytest.mark.parametrize("count,policy", [
    (8, (True, "blocking", 8)), (11, (True, "warning", 8)),
    (11, (False, "blocking", 8)), (11, (True, "blocking", 0)),
])
def test_issue_light_does_not_restrict_admissible_criteria(tmp_path, count, policy):
    criteria = _pulse_criteria()[:count]
    _, blockers, event, path = _issue(tmp_path, criteria, policy=policy)
    assert not blockers and event.type == "task_map.ready"
    assert json.loads(path.read_text())["tasks"][0]["acceptance_criteria"] == criteria


def test_registered_issue_controller_refuses_oversized_task_before_yaml_approval(tmp_path, monkeypatch):
    from tests import test_light_verification_preview as preview

    execute = preview._execute

    def create_issue(service, action, payload):
        if action == "create-task":
            payload["contract"].update(work_item_kind="issue", acceptance_criteria=_pulse_criteria())
        return execute(service, action, payload)

    monkeypatch.setattr(preview, "_execute", create_issue)
    service, request, proposal = preview._preview(tmp_path, monkeypatch, extra_check=False)
    assert proposal["approval_status"] == "blocked"
    assert any("has 11 acceptance criteria, max is 8" in item["message"] for item in proposal["blockers"])
    assert not request.get("proposal_digest")
    assert not any(e.type == "workflow.invoke.requested" for e in service.writer.event_log.read_all())
