"""A follow-up Issue needs its own delivery choice before the controller preview."""

import subprocess

import pytest

from tests.test_control_actions_workflow_request import _execute
from tests.test_web_workflow_proposals import _client, _prd_client
from tests.test_workflow_prepare import _create_payload
from tests.test_workflow_proposal import _synthesis_result
from zf.core.config.loader import load_config
from zf.core.events.factory import event_log_from_project
from zf.core.events.writer import EventWriter
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.workflow_proposal import materialize_synthesized_workflow_candidate
from zf.runtime.workflow_registered_controller import controller_catalog
from zf.runtime.workflow_requests import (
    hydrate_workflow_requirement,
    load_workflow_request,
)
from zf.runtime.workflow_synthesis import run_workflow_synthesis


QUESTION = "How should this follow-up Issue be delivered? Choose report_only or ship_candidate."
CONTROLLER = "zaofu-issue-v5-2-production-codex"
HEADERS = {"X-ZF-Web-Token": "test-token"}


def prepare(tmp_path, monkeypatch, *, linked=True, policy="", kind="issue"):
    client, state = (_client if policy else _prd_client)(tmp_path, monkeypatch)
    base = tmp_path / "zf.yaml"
    if policy:
        base.write_text(
            base.read_text().replace(
                "  issueRef:", f"  deliveryPolicy: {policy}\n  issueRef:"
            )
        )
    cfg = load_config(base)
    log = event_log_from_project(state, config=cfg)
    service = ControlledActionService(
        state,
        EventWriter(log),
        config=cfg,
        project_root=tmp_path,
        actor="operator",
        source="kanban-agent",
        surface="web",
    )
    parent = _execute(
        service,
        "create-task",
        {"title": "Handover", "contract": {"work_item_kind": "feat"}},
    )
    assert parent["ok"], parent
    bug = tmp_path / "deadline.md"
    bug.write_text("Deadline equality is on time.\n", encoding="utf-8")
    payload = _create_payload()
    payload.update(title="Deadline equality", target_root=".")
    payload["contract"].update(
        work_item_kind=kind,
        source_ref="deadline.md",
        constraints=[
            "Use Issue Light 5.2.0",
            "仅在本地 dev 人审交付；提及 report_only 不代表同意。",
        ],
        parent_task_id=parent["task_id"] if linked else "",
    )
    result = _execute(service, "create-task", payload)
    assert result["ok"], result
    return service, client, result["workflow_preparation"]


def answer(service, prep, policy):
    request = load_workflow_request(service.state_dir, prep["request_id"])
    return {
        "request_id": prep["request_id"],
        "intake_ref": prep["intake_ref"],
        "expected_revision": request["revision"],
        "expected_requirement_digest": request["requirement_spec_digest"],
        "clarification_answers": [{"question": QUESTION, "answer": policy}],
        "open_questions": [],
        "confirm": True,
    }


def proposal_result(request, entry):
    result = _synthesis_result(request)
    result["selected_flow_family"] = result["short_flow_spec"]["flow_family"] = (
        "IssueFlow"
    )
    result["short_flow_spec"]["parameters"] = {
        "controller_id": CONTROLLER,
        "controller_digest": entry["digest"],
        "verification_commands": ["python -m pytest -q"],
        "approval_requirements": {"plan": "not_requested", "source_quotes": []},
    }
    result["requested_profiles"] = ["bounded-direct-v1"]
    return result


@pytest.mark.parametrize("policy", ["report_only", "ship_candidate"])
def test_delivery_choice_precedes_preview_and_never_authorizes_a_run(
    tmp_path, monkeypatch, policy
):
    service, client, prep = prepare(tmp_path, monkeypatch)
    state = service.state_dir
    assert prep["status"] == "clarifying" and prep["open_questions"] == [QUESTION]
    assert not any(
        e.type == "workflow.synthesis.queued"
        for e in service.writer.event_log.read_all()
    )
    payload = answer(service, prep, policy)
    url = "/api/projects/default/workflow-clarify"
    assert client.post(url, json=payload).status_code in (401, 403)
    response = client.post(url, headers=HEADERS, json=payload)
    assert response.status_code == 200 and response.json()["status"] == "ready", (
        response.text
    )
    assert client.post(url, headers=HEADERS, json=payload).status_code == 409
    request = load_workflow_request(state, prep["request_id"])
    requirement = hydrate_workflow_requirement(state, request)
    assert requirement["clarification_answers"] == payload["clarification_answers"]
    base = tmp_path / "zf.yaml"
    before = base.read_bytes()
    entry = controller_catalog(project_path=base, requirement=requirement)[CONTROLLER]
    assert entry["completion_profile"]["delivery_policy"] == policy
    for args in (
        ("init", "-b", "dev"),
        (
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.test",
            "commit",
            "--allow-empty",
            "-m",
            "chore: initialize",
        ),
    ):
        subprocess.run(
            ["git", "-C", str(tmp_path), *args], check=True, capture_output=True
        )
    result = proposal_result(request, entry)
    result["completion_profile"] = entry["completion_profile"]
    outcome = run_workflow_synthesis(
        state_dir=state,
        project_root=tmp_path,
        config=service.config,
        writer=service.writer,
        request_id=prep["request_id"],
        actor="test",
        candidate_result=result,
    )
    candidate = materialize_synthesized_workflow_candidate(
        state,
        request=load_workflow_request(state, prep["request_id"]),
        base_config_path=base,
        synthesis_result_ref=outcome.result_ref,
        flow_kind="issue",
    )
    config = load_config(candidate)
    assert config.workflow.flow_metadata["delivery_policy"] == policy
    assert config.runtime.git.ship_target_branch == "dev"
    assert not (
        config.runtime.git.auto_ship_on_judge_passed
        or config.runtime.git.auto_ship_on_candidate_complete
    )
    assert base.read_bytes() == before
    assert not any(
        e.type
        in {
            "workflow.invoke.accepted",
            "workflow.request.approved",
            "run.delivery.approved",
        }
        for e in service.writer.event_log.read_all()
    )


def test_delivery_choice_rejects_unbound_answers_and_cannot_be_cleared(
    tmp_path, monkeypatch
):
    service, client, prep = prepare(tmp_path, monkeypatch)
    assert prep["status"] == "clarifying"
    payload = answer(service, prep, "ship_candidate")
    url = "/api/projects/default/workflow-clarify"
    for bad in (
        {"expected_requirement_digest": ""},
        {"expected_requirement_digest": " "},
        {"expected_revision": None},
        {"clarification_answers": []},
        {"clarification_answers": [{"question": "Other", "answer": "ship_candidate"}]},
        {
            "clarification_answers": [
                {"question": QUESTION, "answer": "report_only or ship_candidate"}
            ]
        },
        {
            "clarification_answers": [
                *payload["clarification_answers"],
                {"question": QUESTION, "answer": "report_only"},
            ]
        },
    ):
        response = client.post(url, headers=HEADERS, json={**payload, **bad})
        assert response.status_code in (409, 422), response.text
        assert answer(service, prep, "ship_candidate") == payload


@pytest.mark.parametrize(
    "kwargs",
    [
        {"linked": False},
        {"kind": "feat"},
        {"policy": "report_only"},
        {"policy": "ship_candidate"},
    ],
)
def test_existing_policy_or_unrelated_requests_keep_their_route(
    tmp_path, monkeypatch, kwargs
):
    service, _, prep = prepare(tmp_path, monkeypatch, **kwargs)
    assert prep["status"] == "synthesis_queued", prep
    requirement = hydrate_workflow_requirement(
        service.state_dir, load_workflow_request(service.state_dir, prep["request_id"])
    )
    assert QUESTION not in requirement["open_questions"]
    requirement["clarification_answers"] = [
        {"question": QUESTION, "answer": "ship_candidate"}
    ]
    catalog = controller_catalog(
        project_path=tmp_path / "zf.yaml", requirement=requirement
    )
    assert catalog[CONTROLLER]["completion_profile"]["delivery_policy"] == kwargs.get(
        "policy", "report_only"
    )
    assert not any(
        e.type == "workflow.invoke.accepted"
        for e in service.writer.event_log.read_all()
    )


def test_synthesis_cannot_substitute_a_different_delivery_mode(tmp_path, monkeypatch):
    from zf.runtime.workflow_synthesis import WorkflowSynthesisError
    from zf.runtime.workflow_synthesis_support import (
        admission_catalog,
        synthesis_prompt,
    )

    service, client, prep = prepare(tmp_path, monkeypatch)
    payload = answer(service, prep, "report_only")
    assert (
        client.post(
            "/api/projects/default/workflow-clarify", headers=HEADERS, json=payload
        ).status_code
        == 200
    )
    request = load_workflow_request(service.state_dir, prep["request_id"])
    requirement = hydrate_workflow_requirement(service.state_dir, request)
    catalog = admission_catalog(service.config, tmp_path, requirement=requirement)
    entry = catalog["registered_controllers"][CONTROLLER]
    result = proposal_result(request, entry)
    result["completion_profile"] = {
        **entry["completion_profile"],
        "delivery_policy": "ship_candidate",
    }
    with pytest.raises(WorkflowSynthesisError, match="follow-up Issue"):
        run_workflow_synthesis(
            state_dir=service.state_dir,
            project_root=tmp_path,
            config=service.config,
            writer=service.writer,
            request_id=prep["request_id"],
            actor="test",
            candidate_result=result,
        )
    prompt = synthesis_prompt(request=request, requirement=requirement, catalog=catalog)
    assert "Owner selected report_only" in prompt
