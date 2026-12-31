"""Exercise GitLab delivery through the registered ZaoFu integrations API."""

import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from zf.integrations.trackers import Tracker
from zf.web.integration_routes import register_integrations

SITE = "https://code.example.test:8443"
PROJECT = {
    "id": 4564,
    "web_url": SITE + "/team/sub/app",
    "path_with_namespace": "team/sub/app",
}
BODY = json.dumps({"object_kind": "issue", "project": PROJECT}).encode()
SECRET = "fixture-only-legacy-webhook-token"
TOKEN = {"X-Gitlab-Token": SECRET}
KEY = bytes(range(32))
SIGNING = "whsec_" + base64.b64encode(KEY).decode()
URL = "/api/projects/demo/integrations"


@pytest.fixture
def gitlab(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "registry"))
    monkeypatch.setattr(
        Tracker,
        "discover",
        lambda self: (
            "1",
            "qa",
            [{"id": "4564", "name": "team/sub/app", "url": PROJECT["web_url"]}],
        ),
    )
    ctx = SimpleNamespace(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        config=SimpleNamespace(project=SimpleNamespace(state_dir="state")),
    )
    ctx.state_dir.mkdir()
    app = FastAPI()
    register_integrations(
        app,
        lambda pid: ctx,
        lambda *a, **kw: False,
        lambda req: "",
        default_id="demo",
        default_state=ctx.state_dir,
        read_only=False,
    )
    # Keep the live poller stopped so a background scan cannot race the audit assertions.
    web = TestClient(app)
    account = web.post(
        URL,
        json=dict(
            operation="connect",
            provider="gitlab",
            site=SITE,
            token="fixture-connection",
        ),
    ).json()

    def bind(secret=SECRET):
        reply = web.post(
            URL,
            json=dict(
                operation="bind",
                connection=account["id"],
                account_revision=account["revision"],
                resource="4564",
                hook_secret=secret,
            ),
        )
        assert reply.status_code == 200, reply.text
        assert secret not in reply.text
        return URL + "/hooks/" + reply.json()["hook_id"]

    yield web, bind
    web.close()


def receipts(web):
    return [r["receipt"] for r in web.get(URL).json()["audit"] if r["action"] == "hook"]


def test_gitlab_legacy_missing_instance_and_modern_replay(gitlab):
    web, bind = gitlab
    url = bind()
    first = web.post(url, headers=TOKEN, content=BODY)
    assert first.status_code == 200, first.text
    replay = web.post(url, headers={**TOKEN, "X-Gitlab-Instance": SITE}, content=BODY)
    assert replay.status_code == 200 and replay.json() == first.json()
    assert receipts(web) == [first.json()["receipt"]]


def test_gitlab_modern_header_with_minimal_project(gitlab):
    web, bind = gitlab
    reply = web.post(
        bind(),
        headers={**TOKEN, "X-Gitlab-Instance": SITE},
        json={"project": {"id": 4564}},
    )
    assert reply.status_code == 200


def test_gitlab_rejects_untrusted_source_without_audit(gitlab):
    web, bind = gitlab
    url = bind()
    for headers in (
        {},
        {"X-Gitlab-Token": "wrong"},
        {**TOKEN, "X-Gitlab-Instance": ""},
        {**TOKEN, "X-Gitlab-Instance": SITE + "/misleading"},
        {**TOKEN, "X-Gitlab-Instance": "https://other.example.test"},
        [
            *TOKEN.items(),
            ("X-Gitlab-Instance", SITE),
            ("X-Gitlab-Instance", "https://other.example.test"),
        ],
        [*TOKEN.items(), ("X-Gitlab-Token", "wrong")],
    ):
        reply = web.post(url, headers=headers, content=BODY)
        assert reply.status_code == 403, reply.text
    for value in (
        None,
        "",
        7,
        "http://code.example.test:8443/team/sub/app",
        "https://code.example.test/team/sub/app",
        "https://code.example.test:8443@other.test/team/sub/app",
        SITE + "/team/sub/other",
        PROJECT["web_url"] + "?host=other",
        SITE + "/team/sub/app/../app",
    ):
        reply = web.post(
            url, headers=TOKEN, json={"project": {**PROJECT, "web_url": value}}
        )
        assert reply.status_code == 403, reply.text
    assert (
        web.post(url, headers=TOKEN, json={"project": {"id": 4564}}).status_code == 403
    )
    for headers in (TOKEN, {**TOKEN, "X-Gitlab-Instance": SITE}):
        reply = web.post(url, headers=headers, json={"project": {**PROJECT, "id": 7}})
        assert reply.status_code == 403
    assert receipts(web) == []


def signed_headers(timestamp):
    message_id = "fixture-issue-1"
    digest = hmac.new(
        KEY, f"{message_id}.{timestamp}.".encode() + BODY, hashlib.sha256
    ).digest()
    return {
        "X-Gitlab-Instance": SITE,
        "webhook-id": message_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": "v1,old v1," + base64.b64encode(digest).decode(),
    }


def test_gitlab_standard_signatures_do_not_downgrade_to_secret_token(gitlab):
    web, bind = gitlab
    url = bind(SIGNING)
    now = int(time.time())
    valid = signed_headers(now)
    for headers, raw in (
        ({"X-Gitlab-Token": SIGNING, "X-Gitlab-Instance": SITE}, BODY),
        ({**valid, "webhook-id": "other"}, BODY),
        ({**valid, "webhook-timestamp": "bad"}, BODY),
        ({**valid, "webhook-signature": "v1,wrong", "X-Gitlab-Token": SIGNING}, BODY),
        ({**valid, "X-Gitlab-Instance": "https://wrong.test"}, BODY),
        (signed_headers(now - 600), BODY),
        (signed_headers(now + 600), BODY),
        (valid, BODY + b" "),
    ):
        reply = web.post(url, headers=headers, content=raw)
        assert reply.status_code == 403, reply.text
    assert receipts(web) == []
    first = web.post(url, headers=valid, content=BODY)
    assert first.status_code == 200, first.text
    retry = web.post(url, headers=signed_headers(now + 1), content=BODY)
    assert retry.json() == first.json()
    assert receipts(web) == [first.json()["receipt"]]


def test_gitlab_hook_auth_survives_edits_and_rotates_with_the_url(gitlab):
    web, bind = gitlab
    signed_url = bind(SIGNING)
    headers = signed_headers(int(time.time()))

    def edit(**changes):
        row = web.get(URL).json()["bindings"][0]
        fields = {
            k: row[k]
            for k in ("id", "revision", "resource", "connection", "account_revision")
        }
        return web.post(URL, json=dict(operation="bind", **fields, **changes))

    malformed = "whsec_" + "!" * 40
    rejected = edit(hook_secret=malformed)
    assert rejected.status_code == 422 and malformed not in rejected.text
    assert edit(filters={"state": "open"}).status_code == 200
    assert web.post(signed_url, headers=TOKEN, content=BODY).status_code == 403
    assert web.post(signed_url, headers=headers, content=BODY).status_code == 200
    rotated = edit(hook_secret=SECRET).json()
    assert web.post(signed_url, headers=headers, content=BODY).status_code == 403
    url = URL + "/hooks/" + rotated["hook_id"]
    assert web.post(url, headers=TOKEN, content=BODY).status_code == 200
    assert edit(remove_hook=True).status_code == 200
    assert web.post(url, headers=TOKEN, content=BODY).status_code == 403
    assert len(receipts(web)) == 2
