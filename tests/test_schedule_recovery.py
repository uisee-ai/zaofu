"""Recovery contracts through the schedule API, worker tick and workflow start service."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from tests.test_project_schedules import NOW, project, report, save
from tests.test_workflow_start_service import _project
from zf.core.config.loader import load_config
from zf.runtime import control_actions_workflow_request, schedule_executors
from zf.runtime.project_schedules import ProjectSchedules, ScheduleConflict
from zf.runtime.schedule_ledger import read_body


def restart(s):
    return ProjectSchedules(s.root, s.state, s.config, s.project_id)


def workflow(tmp_path, monkeypatch, auto=True):
    root, state = _project(tmp_path)
    cfg = load_config(root / "zf.yaml")
    s = ProjectSchedules(root, state, cfg, "demo")
    job = report(
        kind="workflow",
        mode="manual",
        route="research:fixed",
        permission="approved" if auto else "propose",
    )
    if auto:
        scope = s.preview(job, NOW)["candidates"][0]["approval_scope"]
        cfg.workflow.flow_metadata["schedule_policy"] = {
            "approved_workflows": {scope: "2099-01-01T00:00:00Z"}
        }
        s = restart(s)
    monkeypatch.setattr(
        control_actions_workflow_request,
        "ensure_submitted_workflow_runtime",
        lambda result, **_: result,
    )
    return s, save(s, **job)


def invokes(s):
    return [e for e in s.log.read_all() if e.type == "workflow.invoke.requested"]


def test_manual_queue_replays_across_hosts_and_revalidates(tmp_path):
    s = project(tmp_path)
    j = save(s, mode="manual")
    req = dict(j, request_id="same")
    with ThreadPoolExecutor(2) as pool:
        a, b = list(pool.map(lambda _: restart(s).enqueue(req, NOW), range(2)))
    assert a["occurrence"] == b["occurrence"] and a["status"] == "claimed"
    assert not s.ledger.read().receipts
    [completed] = restart(s).tick(NOW)["runs"]
    assert completed["status"] == "completed"
    assert s.enqueue(req, NOW)["occurrence"] == completed["occurrence"]
    assert not s.tick(NOW)["runs"]
    s.enqueue(dict(req, request_id="b"), NOW)
    s.change("delete", j)
    assert restart(s).tick(NOW)["runs"][0]["status"] == "cancelled"
    assert len(s.ledger.read().receipts) == 1


def test_approve_is_scoped_and_consumed_once(tmp_path, monkeypatch):
    s, j = workflow(tmp_path, monkeypatch, False)
    pending = s.change("run", dict(j, request_id="manual"))["run"]
    assert not invokes(s)
    [item] = read_body(s.state, pending["result_ref"])["candidates"]
    req = dict(
        occurrence=pending["occurrence"],
        task_id=item["task_id"],
        proposal_digest=item["proposal_digest"],
    )
    with pytest.raises(ValueError):
        s.change("approve", dict(req, proposal_digest="invalid"))
    approval = s.change("approve", req)["run"]
    assert approval["status"] == "claimed" and not invokes(s)
    assert s.change("approve", req)["run"]["occurrence"] == approval["occurrence"]
    [row] = restart(s).tick()["runs"]
    assert row["dispatched"] == 1
    assert s.change("approve", req)["run"]["occurrence"] == row["occurrence"]
    assert not s.tick()["runs"]
    assert len(invokes(s)) == 1


@pytest.mark.parametrize("at", ["dispatch", "finish"])
def test_crash_after_workflow_invocation_recovers_original(tmp_path, monkeypatch, at):
    from zf.runtime.control_actions import ControlledActionService

    s, j = workflow(tmp_path, monkeypatch)
    s.enqueue(dict(j, request_id="test"), NOW)
    original = ControlledActionService.execute

    def crash(*args, **kwargs):
        if at == "dispatch":
            original(*args, **kwargs)
        raise SystemExit()

    with monkeypatch.context() as m:
        if at == "dispatch":
            m.setattr(ControlledActionService, "execute", crash)
        else:
            m.setattr(s, "_finish", crash)
        with pytest.raises(SystemExit):
            s.tick(NOW)
    [invoke] = invokes(s)
    [row] = restart(s).tick(NOW)["runs"]
    assert row["dispatched"] == 1 and row["status"] == "completed"
    [item] = schedule_executors.evidence(s, s.ledger.read(), row)["candidates"]
    assert item["invoke_id"] == invoke.id
    assert item["run_id"] == invoke.payload["workflow_run_id"]
    assert not restart(s).tick()["runs"] and len(invokes(s)) == 1


def test_unknown_outcome_blocks_edits_from_bypassing_owner_check(tmp_path, monkeypatch):
    s = project(tmp_path)
    j = save(s)
    with monkeypatch.context() as m:
        m.setattr(schedule_executors, "execute", lambda *_: 1 / 0)
        unknown = s.change("run", dict(j, request_id="a"))["run"]
    assert unknown["status"] == "needs_owner"
    ref = dict(occurrence=unknown["occurrence"], trace_id=unknown["trace_id"])
    with pytest.raises(ScheduleConflict):
        s.change("reconcile", ref)
    j = s.change("save", dict(j, job=report()))["job"]
    with pytest.raises(ScheduleConflict):
        s.enqueue(dict(j, request_id="b"), NOW)
    with pytest.raises(ValueError):
        s.change("abandon", dict(ref, trace_id="other", reason="verified externally"))
    s.change("abandon", dict(ref, reason="verified externally"))
    assert s.ledger.read().runs[ref["occurrence"]]["status"] == "cancelled"
    assert not s.ledger.read().receipts


def test_queued_job_cannot_run_after_policy_revoked(tmp_path):
    s = project(tmp_path)
    job = save(s, mode="manual")
    s.enqueue(dict(job, request_id="queued"), NOW)
    fresh = project(tmp_path, {"enabled": False})
    [row] = fresh.tick(NOW + timedelta(minutes=1))["runs"]
    assert row["status"] == "cancelled" and not fresh.ledger.read().receipts


def test_standard_prd_reconcile_after_submit_uses_request_before_run_binding(
    tmp_path, monkeypatch
):
    import subprocess
    from zf.core.task.schema import Task, TaskContract
    from zf.core.task.store import TaskStore
    from zf.runtime.control_actions import ControlledActionService
    from zf.runtime import workflow_delivery

    root, state = _project(tmp_path)
    cfg_file = root / "zf.yaml"
    import yaml

    docs = list(yaml.safe_load_all(cfg_file.read_text()))
    docs[0]["spec"]["backend"] = "mock"
    docs[1]["spec"] = {
        "workflow": {
            "candidate_quality_source": "task_contract_required",
            "kind_routes": docs[1]["spec"]["workflow"]["kind_routes"],
        },
        "project": {"name": "demo", "state_dir": state.name},
        "roles": [{"name": "orchestrator", "backend": "mock"}],
    }
    cfg_file.write_text(yaml.safe_dump_all(docs))
    for args in [
        ("init", "-q", "-b", "main"),
        ("add", "--", "zf.yaml"),
        (
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "test: fixture baseline",
            "--",
            "zf.yaml",
        ),
    ]:
        subprocess.run(["git", *args], cwd=root, check=True)
    TaskStore(state / "kanban.json").add(
        Task(
            id="PRD-042",
            title="Deliver a page",
            contract=TaskContract(
                behavior="Implement a local page",
                verification="Check the page",
                owner_role="orchestrator",
                spec_skip_reason="Isolated dispatch exercise with no product edits",
                verification_tiers=["runtime"],
                scope=["src/**"],
            ),
        )
    )
    cfg = load_config(root / "zf.yaml")
    s = ProjectSchedules(root, state, cfg, "demo")
    job = save(
        s,
        mode="manual",
        kind="workflow",
        route="delivery:prd:standard",
        strategy="direct",
        target="PRD-042",
    )
    row = s.change("run", dict(job, request_id="propose"))["run"]
    assert not invokes(s)
    [item] = read_body(state, row["result_ref"])["candidates"]
    approval = s.change(
        "approve",
        dict(
            occurrence=row["occurrence"],
            task_id="PRD-042",
            proposal_digest=item["proposal_digest"],
        ),
    )["run"]
    original = ControlledActionService.execute

    def crash(*args, **kwargs):
        outcome = original(*args, **kwargs)
        assert outcome["ok"]
        raise SystemExit()

    with monkeypatch.context() as m:
        m.setattr(
            control_actions_workflow_request,
            "ensure_submitted_workflow_runtime",
            lambda result, **_: result,
        )
        m.setattr(
            workflow_delivery,
            "ensure_submitted_workflow_runtime",
            lambda result, **_: result,
        )
        m.setattr(ControlledActionService, "execute", crash)
        with pytest.raises(SystemExit):
            s.tick()
    [invoke] = invokes(s)
    [result] = restart(s).tick()["runs"]
    assert result["occurrence"] == approval["occurrence"]
    assert result["run_ids"] == [invoke.payload["workflow_run_id"]]
    assert result["receipt_id"] == invoke.id
    assert s.preview(job, NOW)["candidates"][0]["reason"] == "active_or_bound"
    assert s.view()["runs"][0]["downstream"] == "submitted"
    [candidate] = schedule_executors.evidence(s, s.ledger.read(), result)["candidates"]
    assert candidate["downstream"] == "submitted" and "decision" not in candidate
    assert len(invokes(s)) == 1


def test_inbox_coalesces_equal_proposals_and_closes_original_after_approval(
    tmp_path, monkeypatch
):
    from zf.runtime.operator_inbox import build_operator_inbox
    from zf.runtime.owner_visible_delivery import project_owner_visible_inbox
    from zf.web.projections.read_model import operator_inbox

    s, job = workflow(tmp_path, monkeypatch, False)
    job = s.change(
        "save", dict(job, job={**job, "notify": "inbox", "notify_on": "attention"})
    )["job"]
    first = s.change("run", dict(job, request_id="first"))["run"]
    row = s.change("run", dict(job, request_id="second"))["run"]
    [pending] = build_operator_inbox(s.state, s.log.read_all())["pending"]
    assert pending["dedupe_count"] == 2 and row["occurrence"] in pending["deep_link"]
    assert project_owner_visible_inbox(events=s.log.read_all())["summary"]["total"] == 1
    [item] = read_body(s.state, row["result_ref"])["candidates"]
    fields = dict(task_id=item["task_id"], proposal_digest=item["proposal_digest"])
    decision = s.change("approve", dict(occurrence=row["occurrence"], **fields))["run"]
    s.tick()
    replay = s.change("approve", dict(occurrence=first["occurrence"], **fields))["run"]
    assert replay["occurrence"] == decision["occurrence"] and replay["dispatched"] == 1
    assert (
        schedule_executors.evidence(s, s.ledger.read(), first)["candidates"][0][
            "decision"
        ]
        == "completed"
    )
    inbox = operator_inbox(s.state, config=s.config, project_root=s.root)
    assert inbox["summary"]["pending"] == 0
    assert inbox["items"][0]["status"] == "approved"
    assert not project_owner_visible_inbox(events=s.log.read_all())["pending"]
    assert len(invokes(s)) == 1


def test_reconcile_late_receipt_does_not_redispatch_or_mark_business_complete(
    tmp_path, monkeypatch
):
    from zf.core.events import ZfEvent
    from zf.runtime import schedule_recovery
    from zf.runtime.control_actions import ControlledActionService

    s, j = workflow(tmp_path, monkeypatch)
    original = ControlledActionService.execute

    def disconnect(*args, **kwargs):
        assert original(*args, **kwargs)["ok"]
        raise OSError("lost response")

    with monkeypatch.context() as m:
        m.setattr(ControlledActionService, "execute", disconnect)
        m.setattr(schedule_recovery, "_recover_submission", lambda *_: None)
        row = s.change("run", dict(j, request_id="recover"))["run"]
    assert row["status"] == "needs_owner"
    fields = dict(occurrence=row["occurrence"], trace_id=row["trace_id"])
    resolved = restart(s).change("reconcile", fields)["run"]
    assert resolved["dispatched"] == 1
    [invoke] = invokes(s)
    assert resolved["receipt_id"] == invoke.id
    assert s.view()["runs"][0]["downstream"] == "submitted"
    with pytest.raises(ScheduleConflict):
        s.change("reconcile", fields)
    event = s.writer.append(
        ZfEvent(
            type="workflow.run.failed",
            actor="zf-cli",
            origin="kernel",
            payload={"workflow_run_id": invoke.payload["workflow_run_id"]},
        )
    )
    [view] = s.view()["runs"]
    assert view["downstream"] == "failed" and view["status"] == "completed"
    assert view["downstream_refs"] == [event.id]
    assert (
        schedule_executors.evidence(s, s.ledger.read(), view)["owner_review"][
            "decision"
        ]
        == "reconcile"
    )
    assert len(invokes(s)) == 1
