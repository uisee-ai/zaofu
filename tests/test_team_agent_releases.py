"""Real Connector ledger, repository and metering with isolated model/command peers."""

import json
import subprocess
import time
from dataclasses import replace
from uuid import uuid4

import httpx2
import pytest

from tests.test_controller_managed import managed as managed
from tests.test_controller_model_contract import CLIENTS, MODELS, POLICY
from tests.test_controller_workspace import workspace as workspace
from zf.integrations.controller import cpa_client, model_catalog, team_agents
from zf.integrations.controller.commands import consume_commands, digest
from zf.integrations.controller.installation import Installation
from zf.integrations.controller.ledger import Ledger


@pytest.mark.parametrize("direct", [False, True])
def test_connector_review_report_and_replay(managed, monkeypatch, tmp_path, direct):
    config, peer, context, credentials = managed
    config = replace(
        config,
        cpa_model_policy=replace(POLICY, direct=direct),
        cpa_request_namespace="fixture-cpa",
        provider_modes=dict.fromkeys(CLIENTS, "managed_cpa"),
    )
    monkeypatch.setenv("ZF_CPA_MODEL_GUARD", "0" if direct else "1")
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct" if direct else "guarded")
    fixture_key = tmp_path / "inference-key"
    fixture_key.write_text("workspace-fixture")
    monkeypatch.setattr(cpa_client, "KEY_FILE", fixture_key)
    monkeypatch.setenv("ZF_CPA_CODEX_URL", "https://guard.example/codex/v1")
    monkeypatch.setattr(model_catalog, "options", lambda *_: (list(MODELS), "checked"))
    project = context.config.observability.controller.project_id
    key, command_id = str(uuid4()), str(uuid4())
    policy = peer.policy
    manifest = {
        "prompt_digest": team_agents.PROMPT_DIGEST,
        "handler": "project-review.v1",
        "model": "gpt-6-astra",
        "client": "codex",
        "draft_target": None,
    }
    desired = dict(
        id=key,
        agent="review",
        version="v1",
        revision=1,
        project=project,
        digest=digest(manifest),
        manifest=manifest,
    )
    root = context.project_root
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "sample.txt").write_text("A small sample\n")
    subprocess.run(["git", "add", "sample.txt"], cwd=root, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=root,
        check=True,
    )
    command = dict(
        id=command_id,
        action="agent.review",
        user_id="owner",
        workspace_id=config.workspace_id,
        deployment_id=credentials["deployment_id"],
        generation=credentials["generation"],
        policy_version=policy["version"],
        expires_at=int(time.time()) + 180,
        payload=dict(
            action="agent.review",
            assignment_id=key,
            agent="review",
            revision=1,
            release="v1",
            project_id=project,
            manifest=manifest,
            digest=digest(manifest),
        ),
    )
    receipts = []

    class Sink:
        def request(self, method, path, body=None):
            if path.endswith("/authorize"):
                return {
                    "protocol": "zfc.control.v1",
                    "authorized": True,
                    "command": command,
                }
            receipts.append(body)
            return {}

    wire = Sink()
    team_agents.sync(
        config,
        credentials,
        wire,
        dict(policy, capabilities=["observe"]),
        [context],
        [desired],
    )
    assert (
        receipts[-1]["state"] == "unsupported"
        and receipts[-1]["reason"] == "capabilities_missing"
    )
    with monkeypatch.context() as mismatch:
        mismatch.setenv("ZF_CPA_MODEL_GUARD", "1" if direct else "0")
        team_agents.sync(config, credentials, wire, policy, [context], [desired])
        assert receipts[-1]["state"] == "unsupported" and receipts[-1]["reason"] == "model_unavailable"
    team_agents.sync(config, credentials, wire, policy, [context], [desired])
    assert receipts[-1]["state"] == "applied"
    requests = []
    original = httpx2.Client.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        old = self._transport

        def handle(request):
            if request.url.host != "guard.example":
                return old.handle_request(request)
            data = json.loads(request.content)
            credential = fixture_key.read_text() if direct else peer.budgets[-1]["id"]
            assert request.headers["Authorization"] == "Bearer " + credential
            assert (
                data["model"] == "gpt-6-astra"
                and data["tools"] == []
                and "A small sample" in data["input"]
            )
            requests.append(data["model"])
            return httpx2.Response(
                200,
                headers={"x-oai-request-id": "req_0123456789abcdef"},
                json={
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {"type": "output_text", "text": "Review fixture"}
                            ],
                        }
                    ],
                    "usage": {"input_tokens": 7, "output_tokens": 3},
                },
            )

        self._transport = httpx2.MockTransport(handle)

    monkeypatch.setattr(httpx2.Client, "__init__", init)
    for _ in range(2):
        consume_commands(config, credentials, wire, policy, [context], [command])
    assert [r["status"] for r in receipts if "status" in r] == [
        "accepted",
        "running",
        "completed",
    ]
    assert requests == ["gpt-6-astra"]
    from zf.integrations.controller.collector import Collector

    collector = Collector(context.state_dir, context.config)
    from zf.core.events.factory import event_log_from_project

    log = event_log_from_project(context.state_dir, config=context.config)
    try:
        for event in log.read_all():
            if event.type == "controller.usage.receipt":
                collector(event)
    finally:
        log.close()
    with collector.outbox.connect() as db:
        messages = [json.loads(row["body"])["payload"] for row in db.execute("SELECT body FROM messages")]
    if direct:
        matched = [r for r in messages if r.get("source_request_id") == "req_0123456789abcdef"]
        assert len(matched) == 1 and matched[0]["request_namespace"] == "fixture-cpa"
        assert matched[0]["run_id"] == matched[0]["session_id"] == command_id
        assert not peer.budgets
        assert fixture_key.read_text() not in json.dumps(receipts)
    else:
        assert peer.budgets[-1]["input"]["agent_command_id"] == command_id
    local = Ledger(config.state_dir).get(command_id)
    assert local["status"] == "receipted" and local["body"]["result"]["report_digest"]
    report = json.loads(
        (Installation(config).path / f"agent-review-{command_id}.json").read_text()
    )
    assert report["text"] == "Review fixture" and report["owner"] == "owner"
    assert "Review fixture" not in json.dumps(receipts)
    team_agents.sync(
        config,
        credentials,
        wire,
        policy,
        [context],
        [dict(desired, version=None, revision=2, manifest=None, digest=digest(None))],
    )
    assert receipts[-1]["state"] == "withdrawn"
    with pytest.raises(ValueError, match="release_not_applied"):
        team_agents.execute(config, credentials, wire, context, command)


def test_private_report_uses_current_gateway_identity(managed):
    from fastapi.testclient import TestClient
    from tests.test_controller_managed import gateway_token
    from zf.web.server import create_app

    config, peer, context, credentials = managed
    identifier = str(uuid4())
    route = "/api/team-agent-reports/" + identifier
    Installation(config).write(
        "agent-review-" + identifier + ".json",
        dict(
            owner="owner",
            generation=1,
            deployment=credentials["deployment_id"],
            text="Private review",
        ),
    )
    app = create_app(
        context.state_dir, config=context.config, project_root=context.project_root
    )
    with TestClient(app, base_url=config.gateway_origin) as browser:
        assert browser.get(route).status_code == 403

        def read(subject):
            token = gateway_token(config, peer, path=route, overrides={"sub": subject})
            return browser.get(route, headers={"x-zf-access-context": token})

        assert read("owner").text == "Private review"
        assert read("other-member").status_code == 404
        peer.access_allowed = False
        assert read("owner").status_code == 403
