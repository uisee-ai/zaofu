"""Exercise the actual chat endpoints with a verified-identity fixture and isolated state."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from zf.integrations.controller.access import request_authority
from zf.web import main_bot_permissions as permissions
from zf.web.server import create_app

BASE = "/api/projects/default/main-bot"
URL = BASE + "/threads/kanban:default/permission"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    state = tmp_path / "store"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ZF_PROJECT_SANDBOX", "zfc.sandbox.v1")
    app = create_app(state, project_root=tmp_path)
    current = dict(iss="issuer", workspace_id="ws", sub="one", deployment_id="pod", generation=2, policy_version=4)
    gate = dict(eligible=True, writable=True, calls=0)
    config = SimpleNamespace(hosting="cloud", workspace_id="ws")
    ctx = SimpleNamespace(project_root=tmp_path, state_dir=state, config=SimpleNamespace(
        observability=SimpleNamespace(controller=SimpleNamespace(project_id="controlled-project"))))
    credentials = dict(deployment_id="pod", generation=2)
    monkeypatch.setattr(permissions, "project_binding", lambda root: (config, credentials, ctx))

    @app.middleware("http")
    async def verified(request, call_next):
        value = request_authority.set(gate["writable"])
        try:
            request.scope["zf.access"] = current.copy()
            return await call_next(request)
        finally:
            request_authority.reset(value)

    class Transport:
        def __init__(self, cfg, creds):
            assert cfg is config and creds is credentials

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def request(self, method, path, data):
            assert method == "POST" and path == "/internal/v1/me/project-sandbox/check"
            assert data == dict(protocol="zfc.sandbox.v1", deployment_id=credentials["deployment_id"],
                                generation=credentials["generation"], project_id="controlled-project", policy_version=4)
            gate["calls"] += 1
            if gate.get("offline"):
                raise OSError("sensitive-network-data")
            return {**data, "eligible": gate["eligible"], "workspace_id": gate.get("workspace", "ws")}

    monkeypatch.setattr(permissions, "WorkspaceTransport", Transport)
    with TestClient(app) as client:
        assert client.get(BASE + "/overview").json()["thread_permissions"] is True
        yield client, current, credentials, gate


def test_preference_is_scoped_and_survives_new_deployment(lab):
    client, access, creds, gate = lab
    first = client.get(URL)
    assert first.headers["cache-control"] == "private, no-store"
    assert first.json()["tier"] == "ask"
    select = dict(tier="full", revision=first.json()["revision"])
    assert client.post(URL, json={**select, "sub": "two"}).status_code == 422
    assert client.post(URL, json=dict(select, tier="dangerous_full")).status_code == 422
    assert client.post(URL, json=select).json()["tier"] == "full"
    assert client.post(URL, json=select).status_code == 409
    assert client.get(URL + "?checkout_id=missing").status_code == 409
    assert client.get(BASE + "/threads/missing/permission").status_code == 404
    assert client.post(BASE + "/threads", json={"thread_id": "second"}).status_code == 201
    assert client.get(BASE + "/threads/second/permission").json()["tier"] == "ask"
    for key in ("iss", "sub", "workspace_id"):
        original = access[key]
        access[key] = "different"
        assert client.get(URL).json()["tier"] == "ask"
        assert client.post(URL, json=select).status_code == 409
        access[key] = original
    access.update(generation=3, deployment_id="new", sid="fresh")
    creds.update(generation=3, deployment_id="new")
    restored = client.get(URL).json()
    assert restored["tier"] == "full" and gate["calls"] == 2
    assert client.post(URL, json=dict(tier="ask", revision=restored["revision"])).json()["tier"] == "ask"
    assert client.get(URL).json()["tier"] == "ask"
    assert client.post(URL, json=dict(tier="full", revision=restored["revision"])).status_code == 409


def test_revalidate_and_fail_closed(lab, monkeypatch):
    client, access, _, gate = lab
    def save():
        return client.post(URL, json=dict(tier="full", revision=client.get(URL).json()["revision"]))
    assert save().status_code == 200
    gate["offline"] = True
    failure = client.get(URL)
    assert failure.status_code == 503 and "sensitive" not in failure.text
    gate.update(offline=False, eligible=False)
    assert client.get(URL).json()["revoked"] is True
    assert client.get(URL).json()["tier"] == "ask"
    assert save().status_code == 403
    gate.update(eligible=True, workspace="elsewhere")
    assert client.get(URL).json()["tier"] == "ask"
    gate.update(workspace="ws", writable=False)
    assert client.get(URL).status_code == 403
    gate["writable"] = True
    monkeypatch.delenv("ZF_PROJECT_SANDBOX")
    assert client.get(URL).json()["tier"] == "ask"
    assert save().status_code == 403
    access.pop("sub")
    assert client.get(URL).status_code == 403


def test_no_gateway_identity_cannot_restore_from_shared_local_storage(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ZF_WEB_TRUSTED_SESSION", "1")
    state = tmp_path / "state"
    state.mkdir()
    (state / "kanban.json").write_text("[]")
    (state / "events.jsonl").touch()
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "home"))
    with TestClient(create_app(state, project_root=tmp_path)) as client:
        assert client.get(URL).status_code == 403
