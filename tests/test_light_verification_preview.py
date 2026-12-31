"""Exercise the Issue Light preview and the admission boundary with the same inputs."""

import json
import subprocess
from pathlib import Path

import pytest

from tests.test_control_actions_workflow_request import _execute, _service
from tests.test_workflow_prepare import _consume, _create_payload
from tests.test_workflow_preview_review import Agent
from tests.test_workflow_proposal import _synthesis_result
from zf.core.config.loader import load_config
from zf.runtime.workflow_config_apply import WorkflowConfigApplyError, WorkflowConfigApplyService
from zf.runtime.workflow_preview_review import PreviewReviewError, WorkflowPreviewReview
from zf.runtime.workflow_registered_controller import controller_catalog
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_review_candidate import review_candidate
from zf.runtime.workflow_synthesis import run_workflow_synthesis

CHECK = "node --test app/tests/server.test.mjs"
EXTRA = "node --test app/tests/package.test.mjs app/tests/server.test.mjs"
SCOPE = ["app/server.mjs", "app/tests/server.test.mjs"]


def _preview(tmp_path, monkeypatch, initial_check=CHECK, *, extra_check=True):
    service, log = _service(tmp_path)
    base = tmp_path / "zf.yaml"
    base.write_text(base.read_text() + f"  quality_gates:\n    static:\n      enabled: true\n      required_checks: ['{initial_check}']\n")
    service.config = load_config(base)
    for args in (("init", "-b", "sample"), ("-c", "user.name=Tester", "-c", "user.email=test@example.test",
                                         "commit", "--allow-empty", "-m", "test: initialize")):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    controller = "zaofu-issue-v5-2-production-codex"
    entry = controller_catalog(project_path=base)[controller]

    def synthesize(**kwargs):
        request = load_workflow_request(service.state_dir, kwargs["request_id"])
        result = _synthesis_result(request)
        result["requested_profiles"] = ["bounded-direct-v1"]
        result["short_flow_spec"]["parameters"] = {
            "controller_id": controller, "controller_digest": entry["digest"],
            "verification_commands": [CHECK, EXTRA] if extra_check else [CHECK],
            "approval_requirements": {"plan": "not_requested", "source_quotes": []},
        }
        result["completion_profile"] = entry["completion_profile"]
        return run_workflow_synthesis(**{**kwargs, "candidate_result": result})

    payload = _create_payload()
    payload["title"] = "GET /api/pulse?status=warning 错误返回全量数据"
    payload["contract"] = {
        "behavior": "未传 status 时返回完整服务列表，传入时按状态值区分大小写精确匹配，无匹配时返回空数组。",
        "scope": SCOPE, "verification": CHECK, "verification_tiers": ["runtime"],
        "acceptance_criteria": ["warning 只返回 Checkout，保留所有字段和原始顺序。"],
        "constraints": ["保留现有静态检查，不删除、不弱化已有检查和测试。"],
    }
    created = _execute(service, "create-task", payload)
    assert created["ok"], created
    with monkeypatch.context() as patch:
        patch.setattr("zf.runtime.workflow_synthesis.run_workflow_synthesis", synthesize)
        assert _consume(service) == 1
    request = load_workflow_request(service.state_dir, created["workflow_preparation"]["request_id"])
    proposal, _ = review_candidate(service.state_dir, request, log.read_all())
    assert proposal, [(e.type, str(e.payload.get("reason"))[:400]) for e in log.read_all()]
    return service, request, proposal


def test_light_preview_blocks_before_approval_and_revises_in_place(tmp_path, monkeypatch):
    service, request, proposal = _preview(tmp_path, monkeypatch)
    assert proposal["approval_status"] == "blocked", proposal["blockers"]
    blocker, = [b for b in proposal["blockers"] if b["kind"] == "light_verification_scope"]
    assert not any(b["kind"] == "verification_path_out_of_scope" for b in proposal["blockers"])
    assert "app/tests/package.test.mjs" in blocker["message"]
    assert request["status"] == "ready"
    assert not request.get("proposal_digest")
    review = WorkflowPreviewReview(service.state_dir, tmp_path, service.writer)
    binding = {"request_id": request["request_id"], "revision": request["revision"],
               "proposal_digest": proposal["proposal_digest"]}
    key, = [k for k in review.public_context(binding)["fields"] if k.endswith(".static.required_checks")]
    apply = WorkflowConfigApplyService(state_dir=review.state_dir, project_root=tmp_path)
    with pytest.raises(WorkflowConfigApplyError, match="not approvable"):
        apply.apply({"proposal_ref": review.context(binding)["proposal_ref"],
                     "proposal_digest": binding["proposal_digest"], "approval_ref": "owner-approved",
                     "validation_result_ref": proposal["validation_result_ref"]})
    message = {**binding, "mode": "chat", "message": "移除越界的额外验证命令，保留现有静态检查。"}

    def revise(commands):
        reply = {"answer": "修订静态检查", "changes": [{"field": key, "replacement": commands}]}
        return review.discuss(message, agent=Agent(reply))

    for invalid in ([], [EXTRA], [CHECK, "node --test app/server.mjs"]):
        with pytest.raises(PreviewReviewError):
            revise(invalid)
    baseline = review.config_path.read_bytes()
    edit = revise([CHECK])
    assert edit["changes"] == [{"field": key, "before": [CHECK, EXTRA], "after": [CHECK]}]
    result = review.apply(edit["draft_ref"])
    assert not result["started"] and not result["blockers"], result
    assert review.apply(edit["draft_ref"])["replayed"]
    current = load_workflow_request(service.state_dir, request["request_id"])
    assert current["revision"] == request["revision"] + 1 and current["status"] == "proposed"
    with pytest.raises(PreviewReviewError):
        review.context(binding)
    updated = review.context({k: current[k] for k in binding})
    assert key not in updated["fields"]
    assert updated["proposal"]["run_parameters"]["verification_commands"] == [CHECK]
    assert EXTRA not in updated["config_text"]
    assert review.config_path.read_bytes() == baseline
    assert not any(e.type == "workflow.invoke.requested" for e in service.writer.event_log.read_all())
    approved = _execute(service, "workflow-config-apply", {
        "proposal_id": updated["proposal"]["proposal_id"],
        "proposal_ref": result["proposal_ref"], "proposal_digest": result["proposal_digest"],
        "validation_result_ref": updated["proposal"]["validation_result_ref"],
        "approval_ref": "owner-approved", "idempotency_key": "apply-scope-repair",
    })
    assert approved["ok"], approved
    service.config = load_config(review.config_path)
    assert service.config.quality_gates["static"].required_checks == [CHECK]
    monkeypatch.setattr("zf.runtime.workflow_delivery.ensure_submitted_workflow_runtime", lambda result, **kw: result)
    manifest = json.loads(Path(current["workflow_input_manifest_ref"]).read_text())
    submit = {"request_id": current["request_id"], "intake_ref": manifest["intake_ref"],
              "kind": "issue", "proposal_ref": result["proposal_ref"], "allow_missing_env": True}
    stale = _execute(service, "workflow-submit", {**submit, "proposal_digest": binding["proposal_digest"]})
    assert not stale["ok"] and "stale" in stale["reason"]
    started = _execute(service, "workflow-submit", {**submit, "proposal_digest": result["proposal_digest"]})
    assert started["ok"], started.get("reason") or started
    invoke, = [e for e in service.writer.event_log.read_all() if e.type == "workflow.invoke.requested"]
    assert invoke.task_id == manifest["task_input_binding"]["task_id"]


def test_light_cannot_remove_existing_project_check(tmp_path, monkeypatch):
    service, request, proposal = _preview(tmp_path, monkeypatch, initial_check=EXTRA)
    review = WorkflowPreviewReview(service.state_dir, tmp_path, service.writer)
    binding = {"request_id": request["request_id"], "revision": request["revision"],
               "proposal_digest": proposal["proposal_digest"]}
    assert proposal["approval_status"] == "blocked"
    assert not any(k.endswith(".static.required_checks") for k in review.public_context(binding)["fields"])


@pytest.mark.parametrize("source", ["configured", "matrix", "missing_contract", "fanout"])
def test_scope_matches_the_effective_light_input(tmp_path, monkeypatch, source):
    from types import SimpleNamespace

    from tests.test_light_flow import _light_config
    from zf.core.task.schema import Task, TaskContract
    from zf.core.task.store import TaskStore
    from zf.runtime.light_flow import light_verification_blockers

    config = _light_config()
    config.quality_gates = {"static": SimpleNamespace(enabled=True, required_checks=[EXTRA])}
    task = Task(title="Status filter", contract=TaskContract(scope=SCOPE, verification=CHECK))
    data = {"task_input_binding": {"task_id": task.id}}
    if source == "matrix":
        matrix = tmp_path / "test-matrix.json"
        matrix.write_text(json.dumps({
            "status": "ready", "metadata": {"enrichment_contract": {"status": "fulfilled"}},
            "tests": [{"commands": [CHECK]}],
        }))
        data["test_matrix_ref"] = str(matrix)
    if source == "fanout":
        config.workflow.flow_metadata["topology"] = "fanout"
    if source == "missing_contract":
        task.contract = None
    monkeypatch.setattr(TaskStore, "get", lambda store, task_id: task)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(data))
    blockers = light_verification_blockers(
        config=config, flow_kind="prd", state_dir=tmp_path, manifest_ref=str(manifest),
    )
    expected = {"configured": ["light_verification_scope"], "missing_contract": ["light_task_contract_invalid"]}
    assert [b["kind"] for b in blockers] == expected.get(source, [])

def test_registered_light_delivery_change_needs_a_new_approved_preview(tmp_path, monkeypatch):
    service, request, proposal = _preview(tmp_path, monkeypatch, extra_check=False)
    review = WorkflowPreviewReview(service.state_dir, tmp_path, service.writer)
    binding = dict(request_id=request["request_id"], revision=request["revision"], proposal_digest=proposal["proposal_digest"])
    assert proposal["completion_profile"]["delivery_policy"] == "report_only"
    assert proposal["completion_profile"]["delivery_approval"] == "disabled"
    before = review.config_path.read_bytes()
    field, = [key for key in review.public_context(binding)["fields"] if key.endswith(".deliveryPolicy")]
    message = {**binding, "mode": "chat", "message": "只改为交付候选版本"}

    def revise(value):
        return review.discuss(message, agent=Agent({
            "answer": "Candidate", "changes": [{"field": field, "replacement": value}],
        }))

    with pytest.raises(PreviewReviewError, match="editable field"):
        revise("push_remote")
    edit = revise("ship_candidate")
    assert edit["changes"] == [{"field": field, "before": "report_only", "after": "ship_candidate"}]
    result = review.apply(edit["draft_ref"])
    assert not result["started"] and not result["blockers"], result
    assert review.apply(edit["draft_ref"])["replayed"]
    current = load_workflow_request(service.state_dir, request["request_id"])
    updated = review.context({k: current[k] for k in binding})
    assert updated["proposal"]["completion_profile"]["delivery_policy"] == "ship_candidate"
    assert updated["proposal"]["completion_profile"]["delivery_approval"] == "before_delivery"
    assert updated["proposal"]["run_parameters"] == proposal["run_parameters"]
    assert updated["requirement"]["scope"] == SCOPE
    assert updated["fields"][field]["value"] == "ship_candidate"
    assert review.config_path.read_bytes() == before
    with pytest.raises(PreviewReviewError):
        review.context(binding)
    assert not any(e.type == "workflow.invoke.requested" for e in service.writer.event_log.read_all())
    approved = _execute(service, "workflow-config-apply", {
        "proposal_id": updated["proposal"]["proposal_id"],
        "proposal_ref": result["proposal_ref"], "proposal_digest": result["proposal_digest"],
        "validation_result_ref": updated["proposal"]["validation_result_ref"],
        "approval_ref": "owner-approved", "idempotency_key": "approve-delivery",
    })
    assert approved["ok"], approved
    service.config = load_config(review.config_path)
    assert service.config.workflow.flow_metadata["delivery_policy"] == "ship_candidate"
    monkeypatch.setattr("zf.runtime.workflow_delivery.ensure_submitted_workflow_runtime", lambda result, **kw: result)
    manifest = json.loads(Path(current["workflow_input_manifest_ref"]).read_text())
    started = _execute(service, "workflow-submit", {
        "request_id": current["request_id"], "intake_ref": manifest["intake_ref"], "kind": "issue",
        "proposal_ref": result["proposal_ref"], "proposal_digest": result["proposal_digest"], "allow_missing_env": True,
    })
    assert started["ok"], started
    from zf.runtime.run_contract import load_run_contract
    contract = load_run_contract(service.state_dir)
    assert contract["protocols"]["goal_closure"]["delivery_approval"] == "before_delivery"
