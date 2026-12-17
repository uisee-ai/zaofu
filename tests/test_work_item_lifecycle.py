"""Exercise the GitLab work-item lifecycle with real local stores and a transport fixture."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from tests.test_integration_tasks import work
from tests.test_project_integrations import TOKEN, command, context, source
from zf.cli.main import main
from zf.core.config.loader import load_config
from zf.core.events.factory import event_log_from_project
from zf.core.events.writer import EventWriter
from zf.core.feature.store import FeatureStore
from zf.core.task.store import TaskStore
from zf.integrations.trackers import IntegrationError, Tracker
from zf.runtime.feature_completion import close_feature_if_all_tasks_done
from zf.runtime.integration_delivery import available
from zf.runtime.integration_tasks import delivery_evidence
from zf.runtime.project_integrations import ProjectIntegrations

SITE = "https://code.example.test"


class CalendarTracker:
    def __init__(self):
        self.online = True
        self.writes = []
        self.notes = {}
        self.clock = datetime(2026, 10, 21, tzinfo=timezone.utc)
        self.rows = {
            str(n): {
                "id": 500 + n,
                "iid": n,
                "project_id": 1,
                "title": f"Calendar {n}",
                "description": "Switch the selected date",
                "state": "opened",
                "labels": ["enhancement" if n == 1 else "bug"],
                "web_url": f"{SITE}/qa/calendar/-/issues/{n}",
                "updated_at": self.clock.isoformat(),
                "user_notes_count": 0,
            }
            for n in range(1, 4)
        }

    def change(self, n, **changes):
        self.clock += timedelta(minutes=1)
        self.rows[n].update(updated_at=self.clock.isoformat(), **changes)

    def __call__(self, account):
        return Tracker(account, transport=httpx.MockTransport(self.respond))

    def respond(self, request):
        assert request.url.host == "code.example.test"
        assert request.headers["private-token"] == TOKEN
        path = request.url.path.removeprefix("/api/v4")
        if not self.online:
            return httpx.Response(503, json={"message": "offline"})
        if path == "/user":
            return httpx.Response(200, json={"id": 1, "username": "operator"})
        if path == "/projects":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 1,
                        "path_with_namespace": "qa/calendar",
                        "permissions": {"project_access": {"access_level": 40}},
                    }
                ],
            )
        if path == "/projects/1/merge_requests/11":
            assert request.method == "GET"
            return httpx.Response(
                200,
                json={
                    "iid": 11,
                    "web_url": SITE + "/qa/calendar/-/merge_requests/11",
                    "source_branch": "qa-week",
                    "title": "Calendar release",
                    "state": "merged",
                },
            )
        base = "/projects/1/issues"
        assert path.startswith(base)
        if path == base:
            assert request.method == "GET"
            return httpx.Response(200, json=list(self.rows.values()))
        n = path[len(base) + 1 :].split("/")[0]
        row = self.rows[n]
        if path.endswith("/notes"):
            if request.method == "GET":
                return httpx.Response(200, json=self.notes.get(n, []))
            assert request.method == "POST"
            body = json.loads(request.content)["body"]
            assert "[ZF-" in body
            self.writes.append(("comment", n))
            self.notes[n] = [{"id": 70 + int(n), "body": body}]
            self.change(n, user_notes_count=row["user_notes_count"] + 1)
            return httpx.Response(201, json={"id": 70 + int(n)})
        assert path == f"{base}/{n}"
        if request.method == "PUT":
            assert json.loads(request.content) == {"state_event": "close"}
            self.writes.append(("close", n))
            self.change(n, state="closed")
        else:
            assert request.method == "GET"
        return httpx.Response(200, json=row)


@pytest.fixture
def calendar(context, tmp_path):
    root = tmp_path / "calendar"
    assert (
        main(
            [
                "project",
                "init",
                "--name",
                "calendar",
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
    config.runtime.git.ship_target_branch = command(root, "branch", "--show-current")
    s = ProjectIntegrations(
        root,
        root / config.project.state_dir,
        "calendar",
        context.actor,
        config=config,
        client=CalendarTracker(),
    )
    account = s.execute(
        {
            "operation": "connect",
            "provider": "gitlab",
            "site": SITE,
            "token": TOKEN,
            "changes": True,
            "comment": True,
            "close": True,
        }
    )
    binding = s.execute(source(account, operation="bind", history=True))
    s.sync(binding["id"], force=True)
    assert len(s.view()["items"]) == 3
    return s, binding["id"], account["id"]


def item(s, n):
    return next(i for i in s.view()["items"] if i["number"] == n)


def action(s, n, operation, **params):
    current = item(s, n)
    return {
        "operation": operation,
        "key": current["key"],
        "digest": current["digest"],
        **params,
    }


def submit(s, n, attempt=""):
    route = next(
        r["route_id"]
        for r in available(s.config)
        if r["kind"] == ("prd" if n == "1" else "issue")
    )
    request = s.execute(
        action(
            s,
            n,
            "prepare",
            route=route,
            objective=f"Calendar {n}",
            scope="calendar_app.py",
            acceptance="Keep selected date",
            reproducer="Switch month",
            reviewed=True,
            attempt=attempt,
        )
    )
    review = action(s, n, "review", request_id=request["request_id"], confirmed=True)
    run = s.execute(review)["run_id"]
    assert s.execute(review)["run_id"] == run
    return run


def test_three_issues_six_tasks_and_one_feature(calendar):
    s, _, _ = calendar
    feature = s.execute(
        action(s, "1", "link", adopt=True, title="Calendar views", reviewed=True)
    )["feature_id"]
    for n in ("2", "3"):
        s.execute(action(s, n, "link", feature_id=feature))
    command(
        s.root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=dev@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    sha = command(s.root, "rev-parse", "HEAD")
    store = TaskStore(s.state / "kanban.json")
    runs = [submit(s, n) for n in s.client.rows]
    assert len(set(runs)) == 3
    for n, run in zip(s.client.rows, runs, strict=True):
        for part in ("app", "test"):
            status = "in_progress" if n == "3" and part == "test" else "done"
            store.add(
                work(f"{n}-{part}", run=run, status=status, sha=sha, feature_id=feature)
            )
        link = item(s, n)["link"]
        assert link["task_ids"] == [f"{n}-app", f"{n}-test"]
        assert link["verified_count"] == (1 if n == "3" else 2)
    store.archive_to_monthly_shard(task_ids=["1-app"])
    log = event_log_from_project(s.state, config=s.config)
    try:
        assert sum(e.type == "workflow.invoke.requested" for e in log.read_all()) == 3

        def finish(task_id):
            return close_feature_if_all_tasks_done(
                state_dir=s.state,
                task=store.get(task_id),
                task_store=store,
                event_writer=EventWriter(log),
                event_log=log,
            )

        def evidence(n):
            key = item(s, n)["key"]
            with s.records() as (_, db):
                return delivery_evidence(s, db["links"][key], key=key, close=True)

        assert finish("2-test") is None
        with pytest.raises(IntegrationError, match="Incomplete or cancelled"):
            evidence("1")
        store.update("3-test", status="done")
        assert finish("3-test") == feature
        assert finish("3-test") is None
        assert FeatureStore(s.state / "feature_list.json").get(feature).status == "done"
        assert sum(e.type == "feature.status_changed" for e in log.read_all()) == 1
        for n in s.client.rows:
            assert evidence(n) == {f"{n}-app": sha, f"{n}-test": sha}
    finally:
        log.close()
    assert not s.client.writes


def test_retry_after_outage_then_deliver_once_and_reopen(calendar):
    s, bid, account = calendar
    n = "2"
    store = TaskStore(s.state / "kanban.json")
    first = submit(s, n)
    store.add(work("abandoned", run=first, status="cancelled"))
    stale = action(
        s,
        n,
        "comment",
        confirmed=True,
        message="Delivered",
        scope_version=item(s, n)["link"]["scope_version"],
    )
    with pytest.raises(IntegrationError):
        s.execute(stale)
    s.client.online = False
    s.sync(bid, force=True)
    assert s.view()["bindings"][0]["status"] == "stale"
    assert item(s, n)["link"]["run_id"] == first
    s.client.online = True
    s.client.change(n, title="Calendar updated")
    s.sync(bid, force=True)
    assert s.view()["bindings"][0]["status"] == "current"
    assert item(s, n)["digest"] != stale["digest"]
    with pytest.raises(IntegrationError):
        s.execute(stale)
    second = submit(s, n, attempt="retry")
    assert first != second
    assert item(s, n)["link"]["history"][0]["task_ids"] == ["abandoned"]
    command(
        s.root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=dev@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    sha = command(s.root, "rev-parse", "HEAD")
    store.add(work("fixed", run=second, sha=sha))
    link = item(s, n)["link"]
    assert link["task_ids"] == ["fixed"] and link["verified_count"] == 1
    association = action(
        s, n, "associate", connection=account, resource="1", number="11"
    )
    for _ in range(2):
        assert s.execute(association)["status"] == "merged"
    assert len(s.execute(action(s, n, "detail"))["changes"]) == 1
    with pytest.raises(IntegrationError, match="evidence changed"):
        s.execute({**stale, "digest": item(s, n)["digest"]})
    assert not s.client.writes
    rule = action(s, n, "rule", action="close", label="landed")
    preview = s.execute(rule)
    assert (
        s.execute({**rule, "preview": preview["preview"], "confirmed": True})["status"]
        == "armed"
    )
    post = action(
        s,
        n,
        "comment",
        confirmed=True,
        message="Delivered",
        scope_version=link["scope_version"],
    )
    for _ in range(2):
        assert s.execute(post)["status"] == "sent"
    s.client.change(n, labels=["bug", "landed"])
    for _ in range(3):
        s.sync(bid, force=True)
    assert item(s, n)["state"] == "closed" and item(s, n)["link"]["closure_confirmed"]
    s.client.change(n, state="opened")
    for _ in range(2):
        s.sync(bid, force=True)
    reopened = item(s, n)
    assert reopened["state"] == "open" and not reopened["link"].get("closure_confirmed")
    assert reopened["digest"] != reopened["link"]["accepted"]
    assert s.client.writes == [("comment", n), ("close", n)]


def test_delivery_review_after_gitlab_mr_note_preserves_admission(calendar):
    s, bid, _ = calendar
    n = "2"
    run = submit(s, n)
    command(
        s.root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=dev@example.test",
        "commit",
        "--allow-empty",
        "-m",
        "initial",
    )
    store = TaskStore(s.state / "kanban.json")
    sha = command(s.root, "rev-parse", "HEAD")
    store.add(work("app", run=run, sha=sha))
    old = item(s, n)["link"]

    def change(**fields):
        s.client.change(n, **fields)
        s.sync(bid, force=True)

    def review():
        return action(
            s,
            n,
            "review-delivery",
            confirmed=True,
            accepted=old["accepted"],
            scope_version=old["scope_version"],
        )

    change()  # GitLab system notes move updated_at without changing the requirement.
    rule = action(s, n, "rule", action="close", label="landed")
    post = action(
        s,
        n,
        "comment",
        confirmed=True,
        message="Verified",
        scope_version=old["scope_version"],
    )
    for invalid in [
        post,
        rule,
        {**review(), "confirmed": False},
        {**review(), "scope_version": "stale"},
        {**review(), "accepted": "old"},
    ]:
        with pytest.raises(IntegrationError):
            s.execute(invalid)
    assert not s.client.writes
    assert s.execute(review())["status"] == "reviewed"
    current = item(s, n)["link"]
    assert current["accepted"] == old["accepted"] and current["delivery_reviewed"]
    assert current["run_id"] == run and current["request_id"] == old["request_id"]
    with pytest.raises(IntegrationError, match="changed requirement"):
        s.execute(action(s, n, "review", request_id=old["request_id"], confirmed=True))
    preview = s.execute(rule)
    s.execute({**rule, "preview": preview["preview"], "confirmed": True})
    assert s.execute(post)["status"] == "sent"
    change(labels=["bug", "landed"])
    s.sync(bid, force=True)
    assert item(s, n)["link"]["closure_confirmed"]
    change(state="opened", labels=["bug"])
    assert not item(s, n)["link"].get("delivery_reviewed")
    with pytest.raises(IntegrationError):
        s.execute(
            {
                **rule,
                "digest": item(s, n)["digest"],
                "revision": s.view()["rules"][0]["revision"],
            }
        )
    s.execute(review())
    assert item(s, n)["link"]["delivery_reviewed"]
    change(state="closed")
    assert not item(s, n)["link"].get("delivery_reviewed")
    s.execute(review())
    assert item(s, n)["link"]["delivery_reviewed"]
    assert s.client.writes == [("comment", n), ("close", n)]
    change(state="opened", title="New scope")
    with pytest.raises(IntegrationError):
        s.execute(review())
    change(title="Calendar 2", labels=["bug", "another"])
    with pytest.raises(IntegrationError):
        s.execute(review())
    change(labels=["bug"], user_notes_count=2)
    with pytest.raises(IntegrationError):
        s.execute(review())
    change(user_notes_count=1)
    saved_note = s.client.notes[n][0]
    s.client.notes[n] = [dict(saved_note, body="Different comment")]
    with pytest.raises(IntegrationError):
        s.execute(review())
    s.client.notes[n] = [dict(saved_note, id=99)]
    with pytest.raises(IntegrationError):
        s.execute(review())
    s.client.notes[n] = [saved_note]
    s.execute(review())
    store.add(work("late", run=run, status="in_progress"))
    assert not item(s, n)["link"].get("delivery_reviewed")
    with pytest.raises(IntegrationError):
        s.execute(review())
