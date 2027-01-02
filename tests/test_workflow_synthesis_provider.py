"""Keep provider-only omissions separate from durable synthesis identities."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_workflow_synthesis import _context, _result
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_requests import load_workflow_request
from zf.runtime.workflow_synthesis import WorkflowSynthesisError, run_workflow_synthesis


def _provider(tmp_path, **updates):
    config, state_dir, writer, request = _context(tmp_path)
    reply = _result(request, "IssueFlow")
    del reply["requirement_ref"]
    reply.update(updates)
    messages = []

    def run_turn(**kwargs):
        assert kwargs["permission_profile"] == "read_only"
        messages.append(kwargs["message"])
        return SimpleNamespace(ok=True, reply=json.dumps(reply))

    args = dict(
        state_dir=state_dir, project_root=tmp_path, config=config, writer=writer,
        request_id=request["request_id"], actor="test", backend="codex-headless",
        agent=SimpleNamespace(run_turn=run_turn),
    )
    return args, request, reply, messages


@pytest.mark.parametrize("legacy", [False, True])
def test_provider_uses_current_requirement_without_transcribing_a_path(tmp_path, legacy):
    args, request, reply, messages = _provider(tmp_path)
    if legacy:
        reply["requirement_ref"] = request["requirement_spec_ref"]
    outcome = run_workflow_synthesis(**args)
    stored = hydrate_sidecar_ref(args["state_dir"], outcome.result_ref).payload
    assert stored["requirement_ref"] == request["requirement_spec_ref"]
    assert stored["requirement_digest"] == request["requirement_spec_digest"]
    assert run_workflow_synthesis(**args).replayed
    prompt, = messages
    assert request["requirement_spec_ref"] not in prompt
    assert "requirement_ref" not in json.loads(prompt.split("Contract:\n", 1)[1])
    assert not any(e.type == "workflow.invoke.requested" for e in args["writer"].event_log.read_all())


@pytest.mark.parametrize(("update", "error"), [
    ({"requirement_ref": "other-source.json"}, "requirement identity is stale"),
    ({"requirement_ref": ""}, "requirement identity is stale"),
    ({"requirement_ref": None}, "requirement identity is stale"),
    ({"requirement_digest": "f" * 64}, "requirement identity is stale"),
    ({"request_id": "other"}, "request_id is stale"),
    ({"request_revision": 2}, "revision is stale"),
    ({"request_revision": True}, "revision is stale"),
    ({"request_revision": 1.5}, "revision is stale"),
    ({"requested_roles": ["root"]}, "unknown role"),
])
def test_provider_ref_binding_rejects_disagreement_and_preserves_admission(tmp_path, update, error):
    args, _, _, _ = _provider(tmp_path, **update)
    with pytest.raises(WorkflowSynthesisError, match=error):
        run_workflow_synthesis(**args)
    assert not load_workflow_request(args["state_dir"], args["request_id"]).get("synthesis_ref")


def test_provider_rejects_replaced_requirement_ref_during_turn(tmp_path, monkeypatch):
    from zf.runtime import workflow_synthesis_input_correction as admission

    args, request, _, _ = _provider(tmp_path)
    monkeypatch.setattr(admission, "load_workflow_request",
                        lambda *_: {**request, "requirement_spec_ref": "another-source.json"})
    with pytest.raises(WorkflowSynthesisError, match="obsolete workflow request"):
        run_workflow_synthesis(**args)


def test_supplied_candidate_still_requires_the_exact_reference(tmp_path):
    args, _, reply, messages = _provider(tmp_path)
    with pytest.raises(WorkflowSynthesisError, match="requirement identity is stale"):
        run_workflow_synthesis(**args, candidate_result=reply)
    assert not messages


def test_missing_digest_cannot_be_supplied_by_provider_adapter(tmp_path):
    args, _, reply, _ = _provider(tmp_path)
    del reply["requirement_digest"]
    with pytest.raises(WorkflowSynthesisError, match="requirement identity is stale"):
        run_workflow_synthesis(**args)


def test_scripted_providers_accept_the_same_path_free_contract(tmp_path, monkeypatch):
    from tests.e2e.prd_ui.provider import reply
    from tests.e2e.scripts.four_flow_fake_headless import GENERAL_ROLES, _workflow_synthesis

    args, _, _, messages = _provider(tmp_path)
    run_workflow_synthesis(**args)
    instruction, body = messages[0].split("Contract:\n")
    contract = json.loads(body)
    contract["allowed_roles"] = list(GENERAL_ROLES)
    contract["registered_controllers"] = {"zaofu-prd-v5-production-codex": {
        "digest": "a" * 64, "completion_profile": {"id": "software_delivery"},
    }}
    prompt = instruction + "Contract:\n" + json.dumps(contract)
    monkeypatch.delenv("ZF_UI_FAKE_FAULT", raising=False)
    for result in (_workflow_synthesis(prompt), reply(prompt, tmp_path)):
        assert "requirement_ref" not in result
        for key in ("request_id", "request_revision", "requirement_digest"):
            assert result[key] == contract[key]


def test_live_v1_method_example_matches_provider_request(tmp_path):
    guide = Path(__file__).resolve().parents[1] / "yoke/zf-workflow-synthesis/references/synthesis-shapes.md"
    example = json.loads(guide.read_text(encoding="utf-8").split("```json", 1)[1].split("```", 1)[0])
    args, _, _, messages = _provider(tmp_path)
    run_workflow_synthesis(**args)
    contract = json.loads(messages[0].split("Contract:\n")[1])
    for field in ("request_id", "request_revision", "requirement_digest"):
        assert field in example and field in contract
    assert "requirement_ref" not in example and "requirement_ref" not in contract
