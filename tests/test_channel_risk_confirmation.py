"""Owner readiness consent is a boolean bound to the current proposal."""

import pytest

from tests.test_channel_collaboration_closure import CH, seed
from tests.test_channel_templates import _execute
from zf.runtime.channel_projection import project_channel
from zf.runtime.channel_readiness import channel_prd_execution_authorized, owner_readiness_risk_accepted


def _propose(writer, revision, verdict, mode="multi_lens"):
    binding = {
        "channel_id": CH, "thread_id": "main", "artifact_ref": f"prd/r{revision}.json",
        "artifact_digest": str(revision) * 64, "prd_revision": revision,
    }
    writer.emit("channel.consensus.proposed", actor="tech_leader", payload={
        **binding, "required_signers": ["tech_leader"], "product_mode": mode,
        "readiness_ref": f"readiness/r{revision}.json", "readiness_digest": str(revision + 1) * 64,
        "readiness_verdict": verdict, "implementation_start": False, "owner_actor_ref": "web",
    })
    return binding


def _execution_allowed(consensus):
    risk = owner_readiness_risk_accepted(
        consensus, readiness_ref=consensus["readiness_ref"], readiness_digest=consensus["readiness_digest"],
    )
    return channel_prd_execution_authorized(
        readiness_verdict=consensus["readiness_verdict"],
        implementation_start=consensus["implementation_start"], risk_accepted=risk,
    )


@pytest.mark.parametrize("mode", ["multi_lens", "clarification"])
def test_revision_clears_owner_consent_before_any_new_signature(tmp_path, mode):
    state, log, writer, service = seed(tmp_path)
    first = {**_propose(writer, 1, "needs_owner", mode), "accept_readiness_risk": True}
    assert _execute(service, writer, "channel-consensus-confirm", first)["ok"]
    assert _execution_allowed(project_channel(state, CH)["consensus"]["main"])
    new = _propose(writer, 2, "ready", mode)
    current = project_channel(state, CH)["consensus"]["main"]
    assert not _execution_allowed(current)
    for key in ("human_confirmed", "human_confirmed_by", "risk_accepted", "confirmed_revision",
                "confirmed_readiness_ref", "confirmed_readiness_digest"):
        assert not current.get(key), key
    assert _execute(service, writer, "channel-consensus-confirm", first)["status"] == "consensus_stale"
    assert _execute(service, writer, "channel-consensus-confirm", new)["ok"]
    assert not _execution_allowed(project_channel(state, CH)["consensus"]["main"])
    signatures = [event.payload for event in log.read_all() if event.type == "channel.consensus.signed"]
    assert [(s["prd_revision"], s["risk_accepted"]) for s in signatures] == [(1, True), (2, False)]
    assert not any(e.type.startswith(("task.", "workflow.")) for e in log.read_all())


@pytest.mark.parametrize("value", ["false", "true", 1, 0, None, ["yes"], {"accept": True}])
@pytest.mark.parametrize("verdict", ["needs_multi_lens", "ready"])
def test_only_json_booleans_are_valid_readiness_decisions(tmp_path, verdict, value):
    _, log, writer, service = seed(tmp_path)
    request = {**_propose(writer, 1, verdict), "accept_readiness_risk": value}
    result = _execute(service, writer, "channel-consensus-confirm", request)
    assert not result["ok"] and result["status"] == "invalid_payload"
    assert result["_status_code"] == 422
    assert not any(e.type in {"channel.consensus.signed", "channel.consensus.reached"} for e in log.read_all())


@pytest.mark.parametrize("verdict", ["needs_owner", "needs_multi_lens", "ready"])
def test_risk_confirmation_is_explicit_and_does_not_launch_work(tmp_path, verdict):
    state, log, writer, service = seed(tmp_path)
    binding = _propose(writer, 1, verdict)
    if verdict != "ready":
        for payload in (binding, {**binding, "accept_readiness_risk": False}):
            result = _execute(service, writer, "channel-consensus-confirm", payload)
            assert result["status"] == "readiness_risk_unaccepted"
    request = {**binding, "accept_readiness_risk": True}
    assert _execute(service, writer, "channel-consensus-confirm", request)["ok"]
    assert _execute(service, writer, "channel-consensus-confirm", request)["duplicate"]
    assert _execution_allowed(project_channel(state, CH)["consensus"]["main"])
    assert not any(e.type.startswith(("task.", "workflow.")) for e in log.read_all())
