"""Workflow Inbox decisions must be attributable to their versioned proposal."""

from dataclasses import replace

import pytest

from tests.test_operator_workflow_approvals import seed
from zf.runtime.operator_inbox import build_operator_inbox
from zf.runtime.workflow_requests import mark_workflow_request


def _status(state, writer, status):
    mark_workflow_request(state, "req-1", status=status, actor="web", writer=writer,
                          event_type=f"workflow.request.{status}")
    return writer.event_log.read_all()[-1]


def _item(state, *events):
    item, = build_operator_inbox(state, list(events))["items"]
    return item


@pytest.mark.parametrize("fault", [
    "worker", "unsigned", "different_requirement", "missing_digest", "wrong_event", "wrong_status",
    "submitted", "running", "foreign_revision", "foreign_request", "bool_revision",
])
def test_invalid_event_cannot_consume_a_workflow_decision(tmp_path, fault):
    state, log, writer, _, _ = seed(tmp_path)
    proposal = log.read_all()[-1]
    rejected = _status(state, writer, "rejected")
    bad = replace(rejected, id="unrelated", type="workflow.request.approved",
                  payload={**rejected.payload, "status": "approved"})
    if fault in {"worker", "unsigned", "foreign_revision"}:
        bad.origin = "" if fault == "unsigned" else "worker"
        if fault == "foreign_revision":
            bad.payload["revision"] += 1
    elif fault == "different_requirement":
        bad.payload["requirement_spec_digest"] = "0" * 64
    elif fault == "missing_digest":
        bad.payload.pop("requirement_spec_digest")
    elif fault == "wrong_event":
        bad.type = "workflow.request.updated"
    elif fault == "wrong_status":
        bad.payload["status"] = "rejected"
    elif fault == "foreign_request":
        bad.correlation_id = "other"
    elif fault == "bool_revision":
        bad.payload["revision"] = True
    else:
        bad.type = f"workflow.request.{fault}"
        bad.payload["status"] = fault
    assert _item(state, proposal, bad)["status"] == "pending"
    item = _item(state, proposal, bad, rejected)
    assert item["status"] == "rejected" and item["resolved_event_id"] == rejected.id


@pytest.mark.parametrize("legacy", [True, False])
def test_execution_progress_never_replaces_or_reopens_the_approval(tmp_path, legacy):
    state, log, writer, _, _ = seed(tmp_path)
    proposal = log.read_all()[-1]
    approved, submitted, running = [_status(state, writer, s) for s in ("approved", "submitted", "running")]
    if legacy:
        proposal, approved = replace(proposal, origin=""), replace(approved, origin="")
    assert _item(state, proposal, approved, submitted)["execution_status"] == "submitted"
    for mismatched in [replace(running, origin="worker"),
                       replace(running, payload={**running.payload, "requirement_spec_digest": "bad"})]:
        assert _item(state, proposal, approved, submitted, mismatched)["execution_status"] == "submitted"
    item = _item(state, proposal, approved, submitted, running, submitted, proposal)
    assert item["status"] == "approved" and item["resolved_event_id"] == approved.id
    assert item["execution_status"] == "running"


def test_untrusted_proposal_cannot_preempt_a_kernel_request(tmp_path):
    state, log, writer, _, _ = seed(tmp_path)
    proposal = log.read_all()[-1]
    approved = _status(state, writer, "approved")
    for invalid in [replace(proposal, id="worker", origin="worker"),
                    replace(proposal, id="wrong-status", payload={**proposal.payload, "status": "approved"}),
                    replace(proposal, id="unscoped", origin="", correlation_id=None)]:
        assert not build_operator_inbox(state, [invalid])["items"]
        item = _item(state, invalid, proposal, approved)
        assert item["created_event_id"] == proposal.id and item["resolved_event_id"] == approved.id
