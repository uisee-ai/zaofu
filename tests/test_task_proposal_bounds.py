"""Exercise owner constraints through Main Agent and registered Light admission."""

import json

import pytest

from zf.core.task.schema import Task, TaskContract
from zf.core.task.store import TaskStore
from zf.runtime.task_workflow_plans import task_workflow_binding_digest
from zf.web.proposal_extraction import extract_action_proposal


CHECK = "python3 -m unittest discover -s tests -v"


def _proposal(text, **contract):
    return extract_action_proposal(json.dumps({"action_proposal": {
        "action": "create-task",
        "intent": {"decision": "propose_action", "source_quote": "create"},
        "payload": {"title": "Queue counts", "prepare_workflow": True, "contract": {
            "work_item_kind": "feat", "behavior": "Count open tickets",
            "verification": CHECK, **contract,
        }},
    }}), user_message="create task. " + text, proposal_context={"causation_id": "evt-user"})


@pytest.mark.parametrize("text", [
    "AC-02 只新增 desk/counts.py 与 tests/test_counts.py，覆盖空队列。来源 docs/issues/sla.md",
    "变更仅限 desk/counts.py 和 tests/test_counts.py。运行测试。",
    "Only edit `desk/counts.py` and `tests/test_counts.py`. See docs/issue.md.",
])
def test_explicit_owner_file_list_is_on_the_approval_card(text):
    proposal = _proposal(text)
    assert proposal["valid"], proposal
    assert proposal["payload"]["contract"]["scope"] == ["desk/counts.py", "tests/test_counts.py"]


@pytest.mark.parametrize("scope", [["**"], ["desk/*"], ["docs/issue.md"]])
def test_conflicting_agent_scope_requires_correction(scope):
    assert not _proposal("只改 desk/counts.py 和 tests/test_counts.py。", scope=scope)["valid"]


def test_cannot_turn_unsafe_or_partial_path_lists_into_grants():
    for text in ("只改 ../other.py。", "Only edit /tmp/other.py.", "只改 desk/a.py 和 ../other.py。"):
        assert not _proposal(text)["valid"]
    plain = _proposal("Read docs/issue.md. Do not change test.py.", acceptance_criteria=["只改 bad.py。"])
    assert plain["valid"] and not plain["payload"]["contract"].get("scope")


def test_negation_and_validation_conflicts_cannot_create_permissions():
    assert not _proposal("Do not only edit a.py.")["payload"]["contract"].get("scope")
    assert not _proposal("不要只改 desk/sla.py。")["payload"]["contract"].get("scope")
    assert _proposal("只改 a.py。", scope=[{}])["payload"]["contract"]["scope"] == ["a.py"]
    assert not _proposal(f"contract.verification 只写 {CHECK}。", validation={"commands": ["other"]})["valid"]
    assert not _proposal("contract.verification 只写 python3 -m unittest。")["valid"]


def test_only_an_explicit_instruction_may_pin_light_checks():
    from zf.runtime.light_flow_contract import TASK_CHECKS_ONLY

    assert not _proposal("Please run tests.", constraints=[TASK_CHECKS_ONLY])["valid"]
    assert not _proposal(f"contract.verification only run {CHECK} && git status")["valid"]
    p = _proposal(f"contract.verification only run `{CHECK}`\nAC-01 Count open tickets")
    assert p["valid"] and TASK_CHECKS_ONLY in p["payload"]["contract"]["constraints"]


def test_light_check_binding_requires_a_current_approved_task(tmp_path):
    from zf.runtime.light_flow_contract import bind_light_checks, TASK_CHECKS_ONLY

    original = {"verification_commands": [CHECK, "git diff -- docs"]}
    assert bind_light_checks(original, {}, tmp_path) is original
    task = Task(id="PIN", title="SLA", contract=TaskContract(verification=CHECK, constraints=[TASK_CHECKS_ONLY]))
    TaskStore(tmp_path / "kanban.json").add(task)
    with pytest.raises(ValueError, match="approved Task contract"):
        bind_light_checks(original, {"constraints": task.contract.constraints, "task_input_binding": {"task_id": task.id},
                                     "source_refs": {"task_contract_digest": "stale"}}, tmp_path)


def test_bound_task_light_check_is_pinned_before_proposal(tmp_path):
    from tests.test_workflow_proposal import _config, _request, _synthesis_result
    from zf.core.config.loader import load_config
    from zf.core.events import EventLog, EventWriter
    from zf.runtime.workflow_registered_controller import controller_catalog
    from zf.runtime.workflow_synthesis import run_workflow_synthesis
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    path = tmp_path / "zf.yaml"
    _config(path)
    state = tmp_path / "test-state"
    proposal = _proposal(f"变更仅限 desk/sla.py 和 tests/test_sla.py。contract.verification 只写 {CHECK}，禁用远端。",
                         work_item_kind="issue", scope=["desk/sla.py", "tests/test_sla.py"])
    contract = TaskContract(**proposal["payload"]["contract"])
    task = Task(id="ROOT", title="SLA", contract=contract)
    TaskStore(state / "kanban.json").add(task)
    req = _request(state, requirement_fields={
        "task_input_binding": {"task_id": task.id},
        "source_refs": {"task_contract_digest": task_workflow_binding_digest(task)},
        "constraints": contract.constraints, "scope": contract.scope,
    })
    result = _synthesis_result(req)
    key = "zaofu-issue-v5-2-production-codex"
    entry = controller_catalog()[key]
    result["short_flow_spec"]["parameters"] = {
        "controller_id": key, "controller_digest": entry["digest"],
        "verification_commands": [CHECK, "git diff -- docs/issues/"],
        "approval_requirements": {"plan": "not_requested", "source_quotes": []},
    }
    result["completion_profile"] = entry["completion_profile"]
    outcome = run_workflow_synthesis(
        state_dir=state, project_root=tmp_path, config=load_config(path),
        writer=EventWriter(EventLog(state / "events.jsonl")),
        request_id=req["request_id"], actor="test", candidate_result=result,
    )
    short = hydrate_sidecar_ref(state, outcome.result["short_flow_spec_ref"]).payload
    assert short["parameters"]["verification_commands"] == [CHECK]


def test_follow_up_issue_preserves_explicit_files_and_surface_in_bound_inputs(tmp_path):
    from zf.runtime.workflow_request_acceptance import bind_task_workflow_inputs

    proposal = _proposal(f"只允许修改 desk/sla.py 和新增 tests/test_sla.py。contract.verification 只写 {CHECK}，change_surface=library。",
                         work_item_kind="issue", change_surface="library", parent_task_id="PRD",
                         evidence_contract={"source": "SLA-15"})
    assert proposal["valid"], proposal["validation_error"]
    assert "unmapped" not in proposal["payload"].get("notes", "")
    contract = TaskContract(**proposal["payload"]["contract"])
    assert contract.scope == ["desk/sla.py", "tests/test_sla.py"]
    assert contract.parent_task_id == "PRD" and contract.verification == CHECK
    store = TaskStore(tmp_path / "kanban.json")
    store.add(Task(id="FOLLOWUP", title="SLA", contract=contract))
    issue = store.get("FOLLOWUP")
    effective, binding, frozen, _ = bind_task_workflow_inputs({}, issue, task_contract_digest=task_workflow_binding_digest(issue))
    assert frozen["evidence_contract"] == {"source": "SLA-15", "change_surface": "library"}
    assert binding["task_evidence_contract_digest"]
    assert "change_surface" not in effective


def test_issue_surface_is_literal_metadata_and_never_grants_a_path():
    issue = _proposal("Only edit desk/sla.py and add tests/test_sla.py. change_surface=library.", work_item_kind="issue")
    assert issue["valid"], issue["validation_error"]
    assert issue["payload"]["contract"]["evidence_contract"]["change_surface"] == "library"
    assert not _proposal("只允许修改 desk/sla.py 和新增 ../bad.py。", work_item_kind="issue")["valid"]
    assert not _proposal("change_surface=library.", work_item_kind="issue", evidence_contract={"change_surface": "ui"})["valid"]
    for text in ("Do not set change_surface=library.", "例如 change_surface=library。", "Just review the issue."):
        untouched = _proposal(text, work_item_kind="issue")["payload"]["contract"]
        assert not untouched.get("evidence_contract") and not untouched.get("scope")


def test_issue_surface_preserved_when_provider_uses_the_short_key():
    proposed = _proposal("change_surface=library.", work_item_kind="issue", change_surface="library")
    assert proposed["valid"]
    assert "unmapped" not in proposed["payload"].get("notes", "")
    assert proposed["payload"]["contract"]["evidence_contract"]["change_surface"] == "library"
