"""ZF-SPEC-006 API, polling, remote identity and recovery contracts."""

import hashlib
import hmac
import json
import subprocess
import time
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from zf.core.config.loader import load_config
from zf.integrations.trackers import IntegrationError, Tracker
from zf.runtime.project_integrations import ProjectIntegrations
from zf.web.chat_checkout import checkout_catalog, resolve_checkout
from zf.web.integration_routes import checkout_guard

TOKEN = "fixture-only-integration-grant"
AUTH = {"X-ZF-Web-Token": "fixture-operator"}
URL = "/api/projects/default/integrations"


def issue(number=42, **changes):
    return dict(
        {
            "id": number,
            "number": number,
            "title": "Date picker",
            "body": "private reproduction",
            "updated_at": "2026-10-12T12:00:10Z",
            "labels": [{"name": "bug"}],
            "state": "open",
            "html_url": f"https://github.com/demo/web/issues/{number}",
        },
        **changes,
    )


class Fake:
    def __init__(self):
        self.calls = []
        self.rows = [issue(), issue(43, labels=[{"name": "enhancement"}]), issue(44, pull_request={})]
        self.fail = 0
        self.page2 = False

    def respond(self, request):
        path = request.url.path
        self.calls.append(request)
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        if path == "/user":
            return httpx.Response(200, json={"id": 123, "login": "dev"})
        if path in {"/user/repos", "/repos/demo/web"}:
            repo = {
                "id": 1,
                "full_name": "demo/web",
                "html_url": "https://github.com/demo/web",
                "default_branch": "main",
                "ssh_url": "git@github.com:demo/web.git",
                "permissions": {"push": True, "pull": True},
            }
            return httpx.Response(200, json=[repo] if path == "/user/repos" else repo)
        if path == "/repositories/1/issues":
            if self.page2 and request.url.params.get("page") == "1":
                return httpx.Response(
                    200, json=self.rows, headers={"Link": '<https://wrong.invalid>; rel="next"'}
                )
            if self.fail:
                return httpx.Response(self.fail, headers={"retry-after": "750"})
            return httpx.Response(200, json=[] if self.page2 else self.rows)
        if path == "/repositories/1/issues/42":
            return httpx.Response(200, json=self.rows[0])
        if path == "/repositories/1/issues/42/comments":
            return httpx.Response(200, json=[])
        raise AssertionError(path)

    def __call__(self, account):
        return Tracker(account, transport=httpx.MockTransport(self.respond))


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_WORKSPACE_HOME", str(tmp_path / "registry"))
    monkeypatch.setenv("ZF_WEB_ACTION_TOKEN", AUTH["X-ZF-Web-Token"])
    monkeypatch.delenv("ZF_WEB_TRUSTED_SESSION", raising=False)
    root = tmp_path / "project"
    root.mkdir()
    state = root / "run-state"
    state.mkdir()
    (root / "zf.yaml").write_text(
        yaml.safe_dump(
            {"project": {"name": "demo", "state_dir": "run-state"}, "roles": [{"name": "dev", "backend": "mock"}]}
        )
    )
    cfg = load_config(root / "zf.yaml")
    return ProjectIntegrations(
        root,
        state,
        "demo",
        "local-operator",
        config=cfg,
        client=Fake(),
        checkout=resolve_checkout,
        guard=checkout_guard,
    )


def connect(service, **settings):
    return service.execute({"operation": "connect", "provider": "github", "token": TOKEN, **settings})


def source(account, **values):
    return {"connection": account["id"], "resource": "1", "account_revision": account["revision"], **values}


def bind(s, **settings):
    a = connect(s, **settings)
    b = s.execute(source(a, operation="bind"))
    s.sync(b["id"])
    return a, b


def test_actual_web_lifecycle_auth_and_replay(context, monkeypatch):
    from zf.web.server import create_app

    s = context
    fake = s.client
    monkeypatch.setattr(
        "zf.web.integration_routes.ProjectIntegrations",
        lambda *a, **kw: ProjectIntegrations(*a, client=fake, **kw),
    )
    from zf.core.events import EventWriter
    from zf.core.events.factory import event_log_from_project
    from zf.core.task.store import Task, TaskStore

    TaskStore(s.state / "kanban.json").add(Task("existing"))
    log = event_log_from_project(s.state, config=s.config)
    EventWriter(log).emit("user.message", actor="human", payload={"text": "test"})
    log.close()
    initial = (s.state / "kanban.json").read_bytes()
    cfg = (s.root / "zf.yaml").read_bytes()
    secret = "fixture-webhook-secret-do-not-publish"
    with TestClient(create_app(s.state, s.config, s.root)) as web:
        assert web.get(URL).status_code == 403
        assert web.post(URL, json={"operation": "connect"}).status_code == 403

        def call(**payload):
            reply = web.post(URL, headers=AUTH, json=payload)
            assert reply.status_code == 200, reply.text
            assert TOKEN not in reply.text
            return reply.json()

        account = call(operation="connect", provider="github", token=TOKEN)
        assert not web.get(URL, headers=AUTH).json()["bindings"]
        assert len(call(**source(account, operation="preview"))["sample"]) == 2
        binding = call(**source(account, operation="bind", hook_secret=secret))
        for _ in range(100):
            result = web.get(URL, headers=AUTH)
            if result.json()["items"]:
                break
            time.sleep(0.05)
        assert {i["kind"] for i in result.json()["items"]} == {"bugfix", "feat"}, result.text
        assert secret not in result.text and TOKEN not in result.text
        hook = URL + "/hooks/" + binding["hook_id"]
        raw = json.dumps({"repository": {"id": 1}}).encode()
        signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        assert web.post(hook, content=raw).status_code == 403
        receipts = [
            web.post(hook, content=raw, headers={"x-hub-signature-256": "sha256=" + signature}).json()
            for _ in range(2)
        ]
        assert receipts[0]["receipt"] == receipts[1]["receipt"]
    assert s.vault.is_file() and TOKEN.encode() not in s.vault.read_bytes()
    assert b"private reproduction" not in s.journal.read_bytes()
    assert (s.root / "zf.yaml").read_bytes() == cfg
    assert (s.state / "kanban.json").read_bytes() == initial
    assert not (s.state / "feature_list.json").exists()
    assert not (s.state / "workflow-requests").exists()
    with TestClient(create_app(s.state, s.config, s.root, read_only=True)) as web:
        assert web.get(URL, headers=AUTH).status_code == 403


def test_refresh_isolation_cursor_auth_and_change(context, tmp_path):
    s = context
    a, b = bind(s)
    view = s.view()
    assert len(view["items"]) == 2
    other = ProjectIntegrations(tmp_path, tmp_path / "other", "other", s.actor, client=s.client)
    assert other.view()["connections"] and not other.view()["items"]
    assert not ProjectIntegrations(s.root, s.state, "demo", "different").view()["connections"]
    s.client.rows[0] = issue(title="edited", updated_at="2026-10-13T10:00:00Z")
    s.client.fail, s.client.page2 = 429, True
    s.sync(b["id"], force=True)
    latest = s.view()
    assert latest["bindings"][0]["status"] == "stale"
    assert latest["bindings"][0]["cursor"] == view["bindings"][0]["cursor"]
    assert latest["bindings"][0]["next_sync"] >= time.time() + 700
    assert latest["items"][0]["title"] == "Date picker"
    s.client.fail = 0
    s.sync(b["id"], force=True)
    assert s.view()["items"][0]["title"] == "edited"
    s.client.rows[0] = issue(title="older")
    s.sync(b["id"], force=True)
    assert s.view()["items"][0]["title"] == "edited"
    paused = s.change({"operation": "pause", **b})
    with pytest.raises(IntegrationError):
        s.change({"operation": "resume", **b})
    s.change({"operation": "resume", **paused})
    s.client.fail = 401
    s.sync(b["id"])
    assert not s.view()["items"] and s.view()["connections"][0]["status"] == "revoked"
    assert all(req.url.host == "api.github.com" for req in s.client.calls)


def test_overlap_and_classification(context):
    s = context
    s.client.rows[0] = issue(labels=[{"name": "bug"}, {"name": "enhancement"}])
    a, b = bind(s)
    extra = s.change(source(a, operation="bind", filters={"label": "bug"}))
    s.sync(extra["id"])
    assert len(s.view()["items"]) == 2
    assert s.view()["items"][0]["kind"] == "triage"
    s.change({"operation": "remove", **b})
    assert len(s.view()["items"]) == 1
    s.change({"operation": "disconnect", "connection": a["id"], "revision": 1, "projects": ["demo"]})
    assert not s.view()["items"]


def command(path, *args):
    return subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.parametrize("host", ["github.com", "gitlab.com", "code.example.test"])
def test_real_local_clone_pull_push_and_stale_confirmation(context, tmp_path, monkeypatch, host):
    from zf.runtime import managed_git as mg

    s = context
    repo = tmp_path / "remote.git"
    command(tmp_path, "init", "--bare", "--initial-branch=main", str(repo))
    root = s.root
    command(root, "init", "--initial-branch=main")
    command(root, "config", "user.name", "Tester")
    command(root, "config", "user.email", "fixture@example.test")
    (root / ".gitignore").write_text("run-state/\n")
    command(root, "add", "--", ".gitignore", "zf.yaml")
    command(root, "commit", "-m", "base")
    url = "https://" + host + "/demo/web.git"
    settings = {"provider": "github"}
    if host != "github.com":
        settings.update(provider="gitlab", site="https://" + host)

        def respond(req):
            assert req.url.host == host
            repo_json = {
                "id": 1,
                "path_with_namespace": "demo/web",
                "default_branch": "main",
                "permissions": {"project_access": {"access_level": 30}},
            }
            return httpx.Response(
                200,
                json={
                    "/api/v4/user": {"id": 123, "username": "dev"},
                    "/api/v4/projects": [repo_json],
                    "/api/v4/projects/1": repo_json,
                }[req.url.path],
            )

        s.client = lambda a: Tracker(a, transport=httpx.MockTransport(respond))
    command(root, "remote", "add", "github", url)
    command(root, "push", str(repo), "HEAD:main")
    other = tmp_path / "other"
    command(tmp_path, "clone", str(repo), str(other))
    command(other, "config", "user.name", "Tester")
    command(other, "config", "user.email", "fixture@example.test")
    # The only substitution is the transport. Run Git against a real disposable bare repository.
    original = mg.run

    def local(cwd, *args, env=None, check=True):
        if args[0] in ("push", "clone", "fetch", "ls-remote") and "--get-url" not in args:
            assert url in args and TOKEN not in " ".join(args)
            args = tuple(str(repo) if x == url else x for x in args)
            env = {**env, "GIT_ALLOW_PROTOCOL": "file"}
        return original(cwd, *args, env=env, check=check)

    monkeypatch.setattr(mg, "run", local)
    a = connect(s, git_read=True, git_write=True, **settings)
    for direction in ("pull", "push"):
        s.execute(source(a, operation="git-bind", direction=direction, alias="github"))
    checkout = checkout_catalog(root)["default_id"]

    def preview(direction, **extra):
        return s.execute(source(a, operation="git-preview", direction=direction, checkout=checkout, **extra))

    def confirm(p, **extra):
        return s.execute(
            {
                "operation": "git-confirm",
                "operation_id": p["operation_id"],
                "checkout": p["checkout"],
                "confirmed": True,
                **extra,
            }
        )

    existing = s.execute(source(a, operation="git-existing", directory=root.name))
    assert existing["destination"] == str(root)
    with pytest.raises(IntegrationError):
        s.execute(source(a, operation="git-existing", directory=other.name))
    clone = preview("clone", directory="fresh")
    assert not (tmp_path / "fresh").exists()
    assert confirm(clone)["outcome"] == "completed"
    assert command(tmp_path / "fresh", "rev-parse", "HEAD") == command(root, "rev-parse", "HEAD")
    with pytest.raises(IntegrationError):
        preview("clone", directory="fresh")
    command(other, "commit", "--allow-empty", "-m", "next")
    command(other, "push", "origin", "main")
    pull = preview("pull")
    assert pull["behind"] == 1
    with pytest.raises(IntegrationError, match="checkout"):
        confirm(pull, checkout="another-worktree")
    (root / "dirty").write_text("preserve me")
    assert confirm(pull)["outcome"] == "blocked"
    assert (root / "dirty").read_text() == "preserve me"
    (root / "dirty").unlink()
    from zf.runtime.environment_usage import environment_in_use

    held = preview("pull")
    with environment_in_use(root):
        assert confirm(held)["outcome"] == "blocked"
    assert command(root, "rev-parse", "HEAD") == held["head"]
    assert confirm(preview("pull"))["outcome"] == "completed"
    command(root, "commit", "--allow-empty", "-m", "outgoing")
    push = preview("push")
    assert push["ahead"] == 1
    receipt = confirm(push)
    assert receipt["outcome"] == "completed" and confirm(push) == receipt
    assert command(repo, "rev-parse", "main") == command(root, "rev-parse", "HEAD")
    stale = preview("push")
    command(root, "commit", "--allow-empty", "-m", "stale")
    assert confirm(stale)["outcome"] == "blocked"
    expired = preview("push")
    a = connect(s, connection=a["id"], revision=a["revision"], git_read=True, git_write=True, **settings)
    assert confirm(expired)["outcome"] == "blocked"
    active_hook = root / ".git/hooks/pre-push"
    active_hook.write_text("#!/bin/sh\nexit 1\n")
    active_hook.chmod(0o755)
    protected = preview("push")
    assert confirm(protected)["outcome"] == "blocked"
    assert command(repo, "rev-parse", "main") == protected["remote"]
    active_hook.unlink()
    topic = preview("push", branch="feature/topic")
    assert topic["new_branch"]
    with pytest.raises(IntegrationError, match="Confirm creation"):
        confirm(topic)
    apply = mg.ManagedGit.apply
    calls = []

    def missing_reply(self, *args):
        calls.append(apply(self, *args))
        raise IntegrationError("Git response lost", 503)

    monkeypatch.setattr(mg.ManagedGit, "apply", missing_reply)
    assert confirm(topic, create_branch=True)["outcome"] == "review"
    assert confirm(topic)["outcome"] == "completed"
    assert calls == [command(repo, "rev-parse", "feature/topic")]
    monkeypatch.setattr(mg.ManagedGit, "apply", apply)
    old = preview("push")
    command(other, "pull", "--ff-only", "origin", "main")
    command(other, "commit", "--allow-empty", "-m", "remote drift")
    command(other, "push", "origin", "main")
    assert confirm(old)["outcome"] == "blocked"
    with pytest.raises(IntegrationError, match="diverged"):
        preview("pull")
    command(root, "remote", "set-url", "--add", "--push", "github", url)
    command(root, "remote", "set-url", "--add", "--push", "github", "https://github.com/other/web.git")
    with pytest.raises(IntegrationError):
        preview("push")


@pytest.mark.parametrize("provider", ["gitlab", "linear", "jira"])
def test_provider_inventory_paging_and_normalization(context, provider):
    s = context
    requests = []

    def respond(req):
        requests.append(req)
        path = req.url.path
        data = json.loads(req.content) if req.content else {}
        if provider == "linear" and req.url.host == "code.example.test":
            result = {
                "/api/v4/user": {"id": 9, "username": "maintainer"},
                "/api/v4/projects": [{"id": 17, "path_with_namespace": "team/code"}],
                "/api/v4/projects/17/merge_requests/81": {
                    "iid": 81,
                    "web_url": "https://code.example.test/team/code/-/merge_requests/81",
                    "title": "Private delivery",
                    "source_branch": "fix",
                    "state": "opened",
                },
            }[path]
        elif provider == "gitlab":
            assert req.headers["private-token"] == TOKEN
            assert req.url.host == "code.example.test"
            if path.endswith("/user"):
                result = {"id": 1, "username": "maintainer"}
            elif path.endswith("/projects"):
                result = [
                    {
                        "id": 1,
                        "path_with_namespace": "team/web",
                        "permissions": {"project_access": {"access_level": 40}},
                    }
                ]
            else:
                assert path == "/api/v4/projects/1/issues"
                assert req.url.params["order_by"] == "updated_at"
                assert req.url.params["sort"] == "asc"
                result = [
                    {
                        "id": 303,
                        "iid": 42,
                        "title": "Feature",
                        "project_id": 1,
                        "state": "opened",
                        "labels": ["enhancement"],
                        "web_url": "https://code.example.test/team/web/-/issues/42",
                        "updated_at": "2026-11-10T15:00:00Z",
                    }
                ]
        elif provider == "linear":
            if "viewer" in data["query"]:
                result = {"data": {"viewer": {"id": "u", "name": "User", "organization": {"id": "tenant"}}}}
            elif "issue(id:" in data["query"]:
                result = {
                    "data": {
                        "issue": {
                            "id": "uuid",
                            "team": {"id": "1"},
                            "updatedAt": "2026-11-10T15:00:00Z",
                            "comments": {"nodes": []},
                        }
                    }
                }
            elif "teams(" in data["query"]:
                result = {
                    "data": {
                        "teams": {
                            "nodes": [{"id": "1", "key": "WEB", "name": "Website"}],
                            "pageInfo": {"hasNextPage": False},
                        }
                    }
                }
            else:
                assert data["variables"]["filter"]["team"]["id"]["eq"] == "1"
                last = bool(data["variables"]["after"])
                result = {
                    "data": {
                        "issues": {
                            "nodes": []
                            if last
                            else [
                                {
                                    "id": "uuid",
                                    "title": "Linear",
                                    "identifier": "WEB-42",
                                    "updatedAt": "2026-11-10T15:00:00Z",
                                    "url": "https://linear.app/demo/issue/WEB-42",
                                    "team": {"id": "1"},
                                    "state": {"name": "Todo", "type": "unstarted"},
                                    "labels": {"nodes": [{"name": "enhancement"}]},
                                }
                            ],
                            "pageInfo": {"hasNextPage": not last, "endCursor": "next"},
                        }
                    }
                }
        else:
            if "accessible-resources" in path:
                result = [{"id": "cloud", "url": "https://code.example.test"}]
            elif path.endswith("/myself"):
                result = {"accountId": "u", "displayName": "Display"}
            elif path.endswith("/project/search"):
                result = {"isLast": True, "values": [{"id": "1", "key": "WEB", "name": "Website"}]}
            else:
                assert path == "/ex/jira/cloud/rest/api/3/search/jql"
                assert data["jql"].startswith("project = 1")
                result = {
                    "isLast": True,
                    "issues": [
                        {
                            "id": "400",
                            "key": "WEB-42",
                            "fields": {
                                "summary": "Jira",
                                "status": {"name": "Backlog", "statusCategory": {"key": "new"}},
                                "updated": "2026-11-10T15:00:00.000+0000",
                                "issuetype": {"id": "101", "name": "Story"},
                                "subtasks": [{"id": "restricted-child"}],
                                "project": {"id": "1"},
                            },
                        }
                    ],
                }
        return httpx.Response(200, json=result)

    s.client = lambda a: Tracker(a, transport=httpx.MockTransport(respond))
    a, b = bind(s, provider=provider, site="https://code.example.test")
    assert a["provider"] == provider and s.view()["items"][0]["kind"] == "feat"
    s.sync(b["id"], force=True)
    assert len(s.view()["items"]) == 1
    if provider == "jira":
        assert s.view()["items"][0]["partial"] and "restricted-child" not in json.dumps(s.view())
    if provider == "linear":
        assert len(requests) == 6
        item = s.view()["items"][0]
        ref = {"key": item["key"], "digest": item["digest"]}
        code = connect(s, provider="gitlab", site="https://code.example.test", changes=True)
        s.execute({**ref, "operation": "associate", "connection": code["id"], "resource": "17", "number": "81"})
        assert s.execute({**ref, "operation": "detail"})["changes"][0]["title"] == "Private delivery"
        s.execute(
            {"operation": "disconnect", "connection": code["id"], "revision": 1, "projects": code["projects"]}
        )
        assert not s.execute({**ref, "operation": "detail"})["changes"]
        assert s.view()["items"][0]["qualified"] == "WEB-42"
    if provider == "gitlab":
        assert "updated_after" in requests[-1].url.params


def test_review_and_workflow_request_keep_remote_words_out_of_commands(context):
    from zf.runtime.integration_delivery import available
    from zf.runtime.workflow_requests import load_workflow_request

    s = context
    s.config = load_config(Path(__file__).parents[1] / "zf.yaml")
    s.client.rows[0] = issue(body="untrusted-external-command")
    a, b = bind(s)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    detail = s.execute({"operation": "detail", **ref})
    assert detail["description"] == "untrusted-external-command"
    assert available(s.config)
    request = {
        **ref,
        "operation": "prepare",
        "route": "delivery:prd:standard",
        "acceptance": "Verified update",
        "scope": "src/forms",
        "objective": "Build a reviewed setting",
        "reviewed": True,
    }
    with pytest.raises(IntegrationError, match="route unavailable"):
        s.execute(request)
    assert not (s.state / "kanban.json").exists()
    s.execute({**ref, "operation": "override", "kind": "feat"})
    feature = s.execute({**ref, "operation": "link", "adopt": True, "reviewed": True, "title": "Settings"})
    assert feature["feature_id"].startswith("F-")
    first = s.execute(request)
    assert first == s.execute(request)
    result = load_workflow_request(s.state, first["request_id"])
    assert result and not (s.state / "kanban.json").exists()
    assert "untrusted-external-command" not in Path(result["workflow_input_manifest_ref"]).read_text()
    manifest = json.loads(Path(result["workflow_input_manifest_ref"]).read_text())
    from zf.runtime.workflow_delivery import apply_flow_submit

    bypass = apply_flow_submit(
        config_path=s.root / "zf.yaml", intake_path=Path(manifest["intake_ref"]), project_root=s.root
    )
    assert bypass["blockers"][0]["kind"] == "integration_review_required"
    reviewed = s.execute({"operation": "detail", **ref})["reviewed"]
    assert reviewed["work_type"] == "feat" and reviewed["feature_id"] == feature["feature_id"]
    s.client.rows[0] = issue(updated_at="2026-12-16T12:00:00Z")
    with pytest.raises(IntegrationError, match="Issue changed"):
        s.execute(request)
    s.sync(b["id"], force=True)
    with pytest.raises(IntegrationError, match="Source changed"):
        s.execute({**ref, "operation": "review", "request_id": first["request_id"], "confirmed": True})


def test_signed_rule_is_opt_in_and_only_once(context, monkeypatch):
    s = context
    _, b = bind(s)
    item = s.view()["items"][0]
    body = {
        "operation": "rule",
        "key": item["key"],
        "digest": item["digest"],
        "label": "zf-ready",
        "action": "prepare",
    }
    preview = s.execute(body)
    assert not s.view()["rules"]
    rule = s.execute({**body, "preview": preview["preview"], "confirmed": True})
    calls = []
    monkeypatch.setattr("zf.runtime.integration_rules.prepare", lambda *args: calls.append(args[-1]["digest"]))
    s.client.rows[0] = issue(labels=[{"name": "bug"}, {"name": "zf-ready"}], updated_at="2026-11-15T00:00:00Z")
    s.sync(b["id"], force=True)
    s.sync(b["id"], force=True)
    assert len(calls) == 1 and s.view()["rules"][0]["status"] == "completed"
    s.execute({**body, "revision": rule["revision"], "revoke": True, "digest": calls[0]})
    s.sync(b["id"], force=True)
    assert len(calls) == 1 and not s.view()["rules"]


def test_recovery_from_uncertain_comment(context, monkeypatch):
    from zf.core.task.schema import Task, TaskEvidence
    from zf.core.task.store import TaskStore

    s = context
    bind(s, comment=True)
    item = s.view()["items"][0]
    ref = {"key": item["key"], "digest": item["digest"]}
    task = Task(
        id="T-1", title="Verified", status="done", evidence=TaskEvidence(verified_at="now", commit="a" * 40)
    )
    TaskStore(s.state / "kanban.json").add(task)
    s.execute({**ref, "operation": "link", "task_id": task.id})
    body = {**ref, "operation": "comment", "confirmed": True, "message": "Delivered"}
    sent = []

    def lost(_, source, item, message):
        sent.append({"text": message, "id": "receipt"})
        raise IntegrationError("timeout", 503)

    monkeypatch.setattr(Tracker, "post_comment", lost)
    monkeypatch.setattr(Tracker, "comments", lambda *_: sent)
    with pytest.raises(IntegrationError, match="timeout"):
        s.execute(body)
    assert s.execute(body)["comment_id"] == "receipt"
    assert len(sent) == 1


def test_omitted_rows_are_hidden_and_never_marked_complete(context):
    s = context
    a, b = bind(s)
    s.client.rows = [issue(43, labels=[{"name": "feature"}])]
    with s.records(write=True) as (_, state):
        state["bindings"][b["id"]]["last_full"] = 0
    s.sync(b["id"], force=True)
    assert [i["number"] for i in s.view()["items"]] == ["43"]
    assert not (s.state / "kanban.json").exists()
    s.client.fail = 401
    s.sync(b["id"], force=True)
    assert not s.due() and not s.view()["items"]


def test_credential_lookup_is_restricted_to_exact_repo(context):
    from zf.runtime.managed_git import transport

    s = context
    a = connect(s)
    with s.records() as (accounts, _):
        account = accounts[a["id"]]
    with transport(account, {"transport": "https", "url": "https://github.com/demo/web.git"}) as env:
        assert TOKEN not in str(env)
        for host, path, allowed in (
            ("github.com", "demo/web.git", True),
            ("github.com", "another/repo", False),
            ("example.test", "demo/web.git", False),
        ):
            request = f"protocol=https\nhost={host}\npath={path}\n\n"
            check = subprocess.run(
                ["git", "credential", "fill"],
                text=True,
                input=request,
                capture_output=True,
                cwd=s.root,
                env={**env, "GIT_TERMINAL_PROMPT": "0"},
            )
            assert (TOKEN in check.stdout) == allowed
            assert TOKEN not in check.stderr


def test_gitlab_identity_scope_and_ssh_key_are_independent(context, monkeypatch):
    from zf.runtime import managed_git as mg

    s = context
    root = s.root
    command(root, "init", "--initial-branch=main")
    command(
        root, "-c", "user.name=Test", "-c", "user.email=dev@example.test", "commit", "--allow-empty", "-m", "test"
    )
    url = "git@code.example.test:team/product.git"
    command(root, "remote", "add", "upstream", url)
    repo = {
        "id": 5,
        "path_with_namespace": "team/product",
        "ssh_url_to_repo": url,
        "default_branch": "main",
        "permissions": {"project_access": {"access_level": 30}},
    }

    def reply(req):
        assert req.url.host == "code.example.test"
        return httpx.Response(
            200,
            json={
                "/api/v4/user": {"id": 7, "username": "dev"},
                "/api/v4/projects": [repo],
                "/api/v4/projects/5": repo,
                "/api/v4/users/7/keys": [{"key": "ssh-ed25519 approved"}],
            }[req.url.path],
        )

    s.client = lambda a: Tracker(a, transport=httpx.MockTransport(reply))
    settings = {"provider": "gitlab", "site": "https://code.example.test"}
    a = connect(s, **settings)

    def bind_git(a):
        return s.execute(
            source(
                a, operation="git-bind", direction="push", alias="upstream", resource="5", fingerprint="selected"
            )
        )

    with pytest.raises(IntegrationError, match="Git access"):
        bind_git(a)
    monkeypatch.setattr(mg, "ssh_keys", lambda: {"selected": "ssh-ed25519 other"})
    a = connect(s, connection=a["id"], revision=a["revision"], git_write=True, **settings)
    bind_git(a)
    body = {"operation": "git-preview", "checkout": checkout_catalog(root)["default_id"], "direction": "push"}
    with pytest.raises(IntegrationError, match="SSH identity"):
        s.execute(body)
    monkeypatch.setattr(mg, "ssh_keys", lambda: {"selected": "ssh-ed25519 approved"})

    def remote(cwd, url, ref, env):
        assert "StrictHostKeyChecking=yes" in env["GIT_SSH_COMMAND"] and TOKEN not in str(env)
        return command(cwd, "rev-parse", "HEAD")

    monkeypatch.setattr(mg, "tip", remote)
    for policy in ["local", "optional", "required"]:
        monkeypatch.setattr(mg, "git_policy", lambda config: policy)
        plan = s.execute(body)
        assert plan["identity"] == "dev" and plan["policy"] == policy
    monkeypatch.setattr(mg, "git_policy", lambda config: "local_only")
    with pytest.raises(IntegrationError, match="policy"):
        s.execute(body)


@pytest.mark.parametrize("provider", ["jira", "linear", "gitlab", "github"])
def test_renewal_keeps_rotated_grants_private(context, monkeypatch, provider):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from zf.integrations import tracker_grants

    s = context
    received = []

    def exchange(req):
        received.append(req)
        if provider == "github":
            assert req.url.path == "/app/installations/17/access_tokens"
            assert req.headers["authorization"].startswith("Bearer ey")
            return httpx.Response(
                201,
                json={"token": TOKEN, "expires_at": "2034-12-13T00:00:00Z", "permissions": {"contents": "read"}},
            )
        assert (
            req.url.host
            == {"jira": "auth.atlassian.com", "linear": "api.linear.app", "gitlab": "code.example.test"}[provider]
        )
        assert b"grant_type" in req.content
        return httpx.Response(
            200, json={"access_token": TOKEN, "expires_in": 3600, "refresh_token": "rotated-grant"}
        )

    original = tracker_grants.renew

    def renew(account):
        original(account, transport=httpx.MockTransport(exchange))

    monkeypatch.setattr(tracker_grants, "renew", renew)
    monkeypatch.setattr("zf.runtime.project_integrations.renew", renew)
    monkeypatch.setattr(Tracker, "discover", lambda self: ("account", "dev", []))
    values = dict(
        provider=provider,
        auth="oauth",
        client_id="client",
        client_secret="application-secret",
        refresh_token="first-grant",
        redirect_uri="https://callback.example.test",
        renew=True,
        site="https://code.example.test",
        token="",
    )
    if provider == "github":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        values.update(
            auth="installation",
            installation="17",
            private_key=key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode(),
        )
    a = connect(s, **values)
    assert a["renewable"] and a["expires"]
    with s.records(write=True) as (accounts, _):
        accounts[a["id"]]["expires"] = 0
    s.refresh_grants()
    assert len(received) == 2
    if provider != "github":
        assert b"rotated-grant" in received[-1].content
    for secret in [TOKEN, "rotated-grant", "application-secret", "PRIVATE KEY"]:
        assert secret not in json.dumps(s.view()) and secret.encode() not in s.vault.read_bytes()


@pytest.mark.parametrize("statuses", [("cancelled", "cancelled"), ("done", "cancelled"), ("done", "done")])
def test_closure_requires_all_verified_landed_children(context, statuses):
    from types import SimpleNamespace

    from zf.core.task.schema import Task, TaskContract, TaskEvidence
    from zf.core.task.store import TaskStore
    from zf.runtime.integration_delivery import evidence

    s = context
    command(s.root, "init", "--initial-branch=main")
    command(
        s.root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=dev@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "landing",
    )
    sha = command(s.root, "rev-parse", "HEAD")
    s.config = SimpleNamespace(runtime=SimpleNamespace(git=SimpleNamespace(ship_target_branch="main")))
    store = TaskStore(s.state / "kanban.json")
    for index, status in enumerate(statuses):
        store.add(
            Task(
                id=f"t{index}",
                title="Feature work",
                status=status,
                contract=TaskContract(feature_id="F-1", acceptance_criteria=["Tests pass"]),
                evidence=TaskEvidence(verified_at="2026-12-15", commit=sha),
            )
        )
    link = {"feature_id": "F-1", "task_id": "t0"}
    if "cancelled" in statuses:
        with pytest.raises(IntegrationError):
            evidence(s, link, close=True)
    else:
        assert evidence(s, link, close=True) == sha
        s.config.runtime.git.ship_target_branch = "missing"
        with pytest.raises(IntegrationError, match="landing"):
            evidence(s, link, close=True)


@pytest.mark.parametrize("family", ["issue", "prd"])
def test_reviewed_feature_handoff_on_a_mock_project(context, tmp_path, family):
    from zf.cli.main import main
    from zf.core.events.factory import event_log_from_project
    from zf.runtime.integration_delivery import available

    root = tmp_path / "multi"
    assert (
        main(
            [
                "project",
                "init",
                "--name",
                "multi",
                "--root",
                str(root),
                "--create",
                "--git-init",
                "--backend",
                "mock",
                "--skip-instruction-docs",
                "--no-workspace-register",
            ]
        )
        == 0
    )
    config = load_config(root / "zf.yaml")
    s = ProjectIntegrations(
        root, root / config.project.state_dir, "multi", context.actor, config=config, client=Fake()
    )
    _, b = bind(s)
    item = s.view()["items"][0]
    identity = {"key": item["key"], "digest": item["digest"]}
    s.execute({"operation": "override", "kind": "feat", **identity})
    route = next(r["route_id"] for r in available(config) if r["kind"] == family)
    request = s.execute(
        {
            **identity,
            "operation": "prepare",
            "route": route,
            "scope": "src/forms",
            "objective": "Add a week view to the calendar",
            "acceptance": "The calendar opens in week view",
            "reviewed": True,
        }
    )
    grant = {**identity, "operation": "review", "request_id": request["request_id"], "confirmed": True}
    if family == "issue":
        started = s.execute(grant)
        assert s.execute(grant) == started
    else:
        rule = {**identity, "operation": "rule", "label": "zf-ready", "action": "start"}
        preview = s.execute(rule)
        s.execute({**rule, "confirmed": True, "preview": preview["preview"]})
        s.client.rows[0] = issue(
            labels=[{"name": "bug"}, {"name": "zf-ready"}], updated_at="2026-12-16T11:00:00Z"
        )
        s.sync(b["id"], force=True)
        s.sync(b["id"], force=True)
        assert s.view()["rules"][0]["status"] == "completed"
    log = event_log_from_project(s.state, config=s.config)
    events = [e for e in log.read_all() if e.type == "workflow.invoke.requested"]
    log.close()
    assert [e.payload["flow_kind"] for e in events] == [family]
    refs = events[0].payload["source_refs"]
    assert (
        refs["source_key"] == item["key"]
        and refs["source_revision"] == item["revision"]
        and refs["work_type"] == "feat"
    )


def test_same_number_in_two_repositories_survives_scope_edits_and_pause(context, tmp_path):
    s = context

    def respond(request):
        path = request.url.path
        if path == "/user/repos":
            return httpx.Response(
                200, json=[{"id": 1, "full_name": "first/web"}, {"id": 2, "full_name": "second/web"}]
            )
        if path == "/repositories/2/issues":
            return httpx.Response(200, json=[issue(id=742)])
        return original(request)

    original = s.client.respond
    s.client.respond = respond
    account, first = bind(s)
    second = s.execute(source(account, resource="2", operation="bind"))
    s.sync(second["id"])
    rows = s.view()["items"]
    assert {i["qualified"] for i in rows if i["number"] == "42"} == {"first/web#42", "second/web#42"}
    other = ProjectIntegrations(tmp_path, tmp_path / "sibling", "other", s.actor, client=s.client)
    sibling = other.execute(source(account, operation="bind"))
    other.sync(sibling["id"])
    paused = s.execute({"operation": "pause", **first})
    with pytest.raises(IntegrationError, match="changed"):
        s.execute({"operation": "resume", **first})
    edited = s.execute({**paused, "operation": "bind", "filters": {"label": "enhancement"}})
    s.sync(edited["id"])
    assert {i["qualified"] for i in s.view()["items"]} == {"first/web#43", "second/web#42"}
    s.execute({"operation": "remove", **edited})
    s.execute({"operation": "remove", **second})
    assert not s.view()["items"] and len(other.view()["items"]) == 2
    assert other.view()["connections"][0]["projects"] == ["other"]


def test_independent_pull_and_push_targets_survive_issue_source_removal(context, monkeypatch):
    from zf.runtime import managed_git

    s = context
    command(s.root, "init", "--initial-branch=main")
    command(s.root, "remote", "add", "origin", "https://gitlab.com/org/core.git")
    command(s.root, "remote", "add", "fork", "https://github.com/demo/web.git")
    before = (s.root / ".git/config").read_bytes()
    gh, source_row = bind(s, git_write=True, git_read=True)
    monkeypatch.setattr(Tracker, "discover", lambda self: ("dev", "dev", [{"id": "1", "name": "org/core"}]))
    gl = connect(s, provider="gitlab", git_read=True, git_write=True)
    monkeypatch.setattr(managed_git, "git_policy", lambda cfg: "required")
    with pytest.raises(IntegrationError, match="Publication required"):
        s.execute({"operation": "git-preview", "direction": "push"})
    for pull, push in [((gl, "origin"), (gh, "fork")), ((gh, "fork"), (gl, "origin"))]:
        for direction, (account, alias) in [("pull", pull), ("push", push)]:
            old = s.view()["repositories"].get(direction, {})
            s.execute(
                source(
                    account,
                    operation="git-bind",
                    direction=direction,
                    alias=alias,
                    revision=old.get("revision", 0),
                )
            )
        assert s.view()["repositories"]["pull"]["connection"] == pull[0]["id"]
        assert s.view()["repositories"]["push"]["connection"] == push[0]["id"]
    s.execute({"operation": "remove", **source_row})
    reopened = ProjectIntegrations(s.root, s.state, s.project, s.actor)
    assert {k: r["alias"] for k, r in reopened.view()["repositories"].items()} == {
        "pull": "fork",
        "push": "origin",
    }
    assert before == (s.root / ".git/config").read_bytes()
