"""Explicit Web PRD preparation must settle independent acceptance before approval."""

from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
import pytest
import yaml

from tests.test_workflow_clarification import API, HEADERS
from zf.core.config.loader import load_config
from zf.core.events import EventLog
from zf.runtime.workflow_acceptance_budget import approved_budget_ms
from zf.web.server import create_app


def _request(tmp_path, monkeypatch, *, independent=True, objective="Read README", source_ref="requirement.md"):
    root = Path(__file__).resolve().parents[1]
    flow, controller = yaml.safe_load_all((root / "zf-prd-v5.2.yaml").read_text())
    flow["spec"].update(prdRef="requirement.md", targetRoot=str(tmp_path))
    if not independent:
        del flow["spec"]["discoveryRole"]
    spec = controller["spec"]
    spec["profile_sources"] = [str(root / source) for source in spec["profile_sources"]]
    spec["skill_sources"][0]["path"] = str(root / "yoke")
    spec["project"] = {"name": "pulse", "state_dir": "state"}
    path = tmp_path / "zf.yaml"
    path.write_text(yaml.safe_dump_all([flow, controller], sort_keys=False))
    (tmp_path / "requirement.md").write_text("# Read README\nAC-1: Missing files fail explicitly.\n")
    for args in (("init", "-q", "-b", "sample"), ("-c", "user.name=Test", "-c", "user.email=test@example.test",
                                                "commit", "--allow-empty", "-qm", "test: initialize")):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    state = tmp_path / "state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", "test-token")
    client = TestClient(create_app(state, config=load_config(path), project_root=tmp_path))
    response = client.post("/api/actions/workflow-request", headers={**HEADERS, "X-Idempotency-Key": "direct-prd"},
                           json={"kind": "prd", "objective": objective, "source_ref": source_ref,
                                 "target_root": str(tmp_path), "backend": "codex", "allow_missing_env": True})
    assert response.status_code < 300, response.text[:600]
    return client, response.json(), EventLog(state / "events.jsonl")


@pytest.mark.parametrize("source", ["requirement.md", ""])
def test_direct_prd_clarifies_before_preview_and_preserves_approval(tmp_path, monkeypatch, source):
    client, created, log = _request(tmp_path, monkeypatch, source_ref=source)
    assert created["status"] == "clarifying"
    assert not created.get("proposal_digest")

    def detail():
        response = client.get(API + "workflow-requests/" + created["request_id"])
        assert response.status_code == 200, (response.text[:300], created)
        return response.json()

    def binding():
        data = detail()
        current = data["result"]
        return {"request_id": current["request_id"], "intake_ref": data["links"]["intake_ref"],
                "expected_revision": current["revision"],
                "expected_requirement_digest": current["requirement_spec_digest"]}

    def preview():
        return client.post(API + "workflow-submit", headers=HEADERS, json={
            **binding(), "kind": "prd", "apply": False, "allow_missing_env": True,
        })

    source_ref = detail()["requirement"]["source_ref"]
    assert Path(source_ref).name == source
    question, = detail()["result"]["open_questions"]
    assert "p95_budget_ms" in question
    assert preview().json()["status"] == "clarifying"
    assert detail()["result"]["revision"] == created["request_revision"]
    stale = binding()
    for answer, status in (("unknown", "clarifying"), ("850 ms", "ready" if source else "clarifying")):
        response = client.post(API + "workflow-clarify", headers=HEADERS, json={
            **binding(), "confirm": True, "open_questions": [],
            "clarification_answers": [{"question": question, "answer": answer}],
        })
        assert response.status_code == 200 and response.json()["status"] == status
    assert client.post(API + "workflow-clarify", headers=HEADERS, json={
        **stale, "confirm": True, "open_questions": [],
        "clarification_answers": [{"question": question, "answer": "1000"}],
    }).status_code == 409
    assert approved_budget_ms(detail()["requirement"]) == 850
    assert detail()["requirement"]["source_ref"] == source_ref
    if not source:
        offer = detail()["input_confirmation"]
        assert offer and offer["target"] == "."
        confirmation = client.post(API + "workflow-clarify", headers=HEADERS, json={
            **binding(), "confirm": True, "open_questions": [], "target_root": offer["target"],
            "confirm_intake_digest": offer["digest"],
        })
        assert confirmation.status_code == 200 and confirmation.json()["status"] == "ready", confirmation.text[:600]
        assert detail()["requirement"]["source_ref"] == offer["source"]
    response = preview()
    assert response.status_code == 200, response.text[:600]
    assert response.json()["result"]["proposal"]["approval_status"] == "approvable"
    assert not log.query(event_type="workflow.invoke.requested")


@pytest.mark.parametrize("independent,objective", [(True, "Read README. p95_budget_ms=650"), (False, "Read README")])
def test_direct_prd_budget_does_not_block_explicit_or_unrelated_policy(tmp_path, monkeypatch, independent, objective):
    _, result, log = _request(tmp_path, monkeypatch, independent=independent, objective=objective)
    assert result["status"] == "proposal_ready"
    assert not log.query(event_type="workflow.invoke.requested")
