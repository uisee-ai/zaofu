from __future__ import annotations

from pathlib import Path

from zf.core.config.schema import ProjectConfig, ZfConfig
from zf.core.events import EventLog, EventWriter
from zf.core.task.store import TaskStore
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.task_contract_authority import TaskContractAuthorityService


def _runtime(
    tmp_path: Path,
) -> tuple[Path, EventWriter, ControlledActionService]:
    state_dir = tmp_path / ".zf"
    state_dir.mkdir()
    writer = EventWriter(EventLog(state_dir / "events.jsonl"))
    service = ControlledActionService(
        state_dir,
        writer,
        config=ZfConfig(project=ProjectConfig(name="task-contract-test")),
        project_root=tmp_path,
        actor="web",
        source="kanban-agent",
        surface="web",
    )
    return state_dir, writer, service


def _execute(
    service: ControlledActionService,
    writer: EventWriter,
    action: str,
    payload: dict,
) -> dict:
    requested = writer.emit(
        "web.action.requested",
        actor="web",
        payload={"action": action, "request": payload},
    )
    return service.execute(
        action=action,
        requested_action=action,
        payload=payload,
        requested=requested,
    )


def test_create_and_partial_update_preserve_task_contract_lineage(
    tmp_path: Path,
) -> None:
    state_dir, writer, service = _runtime(tmp_path)
    created = _execute(service, writer, "create-task", {
        "task_id": "TASK-LINEAGE",
        "title": "Implement the canonical PRD",
        "contract": {
            "behavior": "Implement the approved requirement.",
            "constraints": ["实施必须等待 Owner 审批", "Python 3.11 标准库"],
            "verification": "Run the acceptance contract.",
            "spec_ref": "channel-artifacts/ch-prd/prd.md",
            "source_ref": "channel:ch-prd/main",
            "handoff_artifacts": ["channel-artifacts/ch-prd/prd.md"],
            "acceptance_criteria": [{
                "id": "AC-1",
                "text": "The PRD lineage remains queryable.",
                "tier": "runtime",
            }],
            "evidence_contract": {
                "channel_prd_digest": "sha256:" + ("a" * 64),
            },
            "unknown_extension": "must-not-enter-canonical-state",
        },
    })

    assert created["ok"] is True
    store = TaskStore(state_dir / "kanban.json")
    task = store.get("TASK-LINEAGE")
    assert task is not None
    assert task.contract.constraints == ["实施必须等待 Owner 审批", "Python 3.11 标准库"]
    assert task.contract.spec_ref == "channel-artifacts/ch-prd/prd.md"
    assert task.contract.source_ref == "channel:ch-prd/main"
    assert task.contract.handoff_artifacts == [
        "channel-artifacts/ch-prd/prd.md",
    ]
    assert task.contract.acceptance_criteria[0]["id"] == "AC-1"
    assert task.contract.evidence_contract[
        "channel_prd_digest"
    ].endswith("a" * 64)
    assert not hasattr(task.contract, "unknown_extension")

    updated = _execute(service, writer, "update-task", {
        "task_id": task.id,
        "contract": {
            "behavior": "Implement and document the approved requirement.",
        },
    })

    assert updated["ok"] is True
    refreshed = store.get(task.id)
    assert refreshed is not None
    assert refreshed.contract.behavior.startswith("Implement and document")
    assert refreshed.contract.spec_ref == task.contract.spec_ref
    assert refreshed.contract.constraints == task.contract.constraints
    from zf.runtime.workflow_request_acceptance import bind_task_workflow_inputs
    parameters, _, _, _ = bind_task_workflow_inputs({}, refreshed, task_contract_digest="test")
    assert parameters["constraints"] == task.contract.constraints
    assert refreshed.contract.source_ref == task.contract.source_ref
    assert refreshed.contract.handoff_artifacts == task.contract.handoff_artifacts
    assert refreshed.contract.evidence_contract == task.contract.evidence_contract


def test_task_contract_payload_normalizes_invalid_container_types(
    tmp_path: Path,
) -> None:
    state_dir, writer, service = _runtime(tmp_path)
    result = _execute(service, writer, "create-task", {
        "task_id": "TASK-NORMALIZE",
        "title": "Normalize malformed optional containers",
        "contract": {
            "scope": "src/**,tests/**",
            "handoff_artifacts": {"unexpected": "mapping"},
            "validation": ["not", "a", "mapping"],
            "fanout_force": "false",
            "wave": "2",
        },
    })

    assert result["ok"] is True
    task = TaskStore(state_dir / "kanban.json").get("TASK-NORMALIZE")
    assert task is not None
    assert task.contract.scope == ["src/**", "tests/**"]
    assert task.contract.handoff_artifacts == []
    assert task.contract.validation == {}
    assert task.contract.fanout_force is False
    assert task.contract.wave == 2


def test_update_task_uses_contract_authority_after_workflow_binding(
    tmp_path: Path,
) -> None:
    state_dir, writer, service = _runtime(tmp_path)
    created = _execute(service, writer, "create-task", {
        "task_id": "TASK-AUTHORITY",
        "title": "Update an authority-stamped contract",
        "contract": {
            "behavior": "Initial behavior.",
            "verification": "Run the contract check.",
        },
    })
    assert created["ok"] is True
    store = TaskStore(state_dir / "kanban.json")
    task = store.get("TASK-AUTHORITY")
    assert task is not None
    stamped = TaskContractAuthorityService(
        task_store=store,
        event_writer=writer,
        state_dir=state_dir,
    ).replace(
        task,
        contract=task.contract,
        source="workflow-binding-test",
        actor="web",
    ).task
    assert stamped.contract_authority_revision

    updated = _execute(service, writer, "update-task", {
        "task_id": task.id,
        "contract": {"behavior": "Updated behavior."},
    })

    assert updated["ok"] is True
    refreshed = store.get(task.id)
    assert refreshed is not None
    assert refreshed.contract.behavior == "Updated behavior."
    assert refreshed.contract.verification == "Run the contract check."
    assert refreshed.contract_authority_revision

def test_create_task_causation_binds_original_requirement_for_critical_context(tmp_path):
    from zf.runtime.critical_context import critical_context_sources
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    state, writer, service = _runtime(tmp_path)
    origin = writer.emit('user.message', actor='user', payload={
        'project_id':'P', 'conversation_id':'C', 'thread_key':'main',
        'message':'完整原始需求，保留全部约束。',
    })
    result = _execute(service, writer, 'create-task', {
        'task_id':'T-SOURCE', 'title':'Minimal requirement', 'project_id':'P',
        'conversation_id':'C', 'thread_id':'main', 'causation_id':origin.id,
    })
    assert result['ok'], result
    created = next(e for e in writer.event_log.read_all() if e.type == 'task.created')
    assert created.payload['request']['originating_message_event_ids'] == [origin.id]
    writer.emit('config.run_contract.request_bound', actor='kernel', task_id='T-SOURCE', payload={'run_id':'R'})
    sources = critical_context_sources(state, writer.event_log.read_all(), 'R')
    body = hydrate_sidecar_ref(state, next(s for s in sources if s['source_id']=='critical-user-and-config')).payload
    assert body['original_user_inputs'][0]['message'] == origin.payload['message']


def test_create_task_rejects_foreign_explicit_requirement_before_mutation(tmp_path):
    state, writer, service = _runtime(tmp_path)
    origin = writer.emit('user.message', actor='user', payload={
        'project_id':'foreign', 'conversation_id':'C', 'message':'foreign requirement',
    })
    result = _execute(service, writer, 'create-task', {
        'task_id':'T-FOREIGN', 'title':'Rejected requirement', 'project_id':'P',
        'conversation_id':'C', 'originating_message_event_ids':[origin.id],
    })
    assert not result['ok']
    assert TaskStore(state / 'kanban.json').get('T-FOREIGN') is None


def test_local_issue_cannot_link_a_missing_or_self_parent(tmp_path):
    state_dir, writer, service = _runtime(tmp_path)
    store = TaskStore(state_dir / "kanban.json")
    feat = {"task_id": "TASK-FEAT", "title": "[Feat] Export", "execution_mode": "workflow"}
    issue = {"task_id": "TASK-ISSUE", "title": "[Issue] Deadline", "execution_mode": "workflow"}
    for parent in ("TASK-ISSUE", "TASK-FEAT"):
        issue["contract"] = {"parent_task_id": parent}
        assert not _execute(service, writer, "create-task", issue)["ok"]
        assert store.get("TASK-ISSUE") is None
    assert _execute(service, writer, "create-task", feat)["ok"]
    assert _execute(service, writer, "create-task", issue)["ok"]
    assert store.get("TASK-ISSUE").contract.parent_task_id == "TASK-FEAT"


def test_local_work_item_kind_round_trip_and_legacy_projection(tmp_path):
    from zf.core.events import ZfEvent
    from zf.web.projections.common import normalize_proposed_task_contract
    from zf.web.projections.tasks import _local_work_item

    state_dir, writer, service = _runtime(tmp_path)
    store = TaskStore(state_dir / "kanban.json")
    for kind in ("feat", "issue"):
        payload = normalize_proposed_task_contract({
            "task_id": "TASK-" + kind, "title": "Plain title", "execution_mode": "workflow",
            "contract": {"task_type": kind, "parent_task_id": "TASK-feat" if kind == "issue" else ""},
        })
        assert payload["contract"]["work_item_kind"] == kind
        assert _execute(service, writer, "create-task", payload)["ok"]
        task = store.get(payload["task_id"])
        assert task.contract.work_item_kind == kind
        assert _local_work_item(task, [])["work_item_kind"] == kind
    assert not _execute(service, writer, "create-task", {
        "title": "Bad kind", "contract": {"work_item_kind": "other"},
    })["ok"]

    task.contract.work_item_kind = ""
    assert not _local_work_item(task, [])
    request = {"source": "main-bot-proposal", "proposal_event_id": "p",
               "notes": "contract.task_type(unmapped): issue\nother"}
    event = ZfEvent(type="task.created", task_id=task.id, payload={"request": request, "proposal_event_id": "p"})
    assert _local_work_item(task, [(1, event)]) == {"work_item_kind": "issue", "parent_task_id": "TASK-feat"}
    request["proposal_event_id"] = "unrelated"
    assert not _local_work_item(task, [(1, event)])
    request["proposal_event_id"] = "p"
    request["notes"] += "\ncontract.task_type(unmapped): feat"
    assert not _local_work_item(task, [(1, event)])
