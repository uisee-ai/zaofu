"""Exercise the native handoff API with independently signed gateway identities."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient

from tests.test_controller_managed import gateway_token, managed, workspace  # noqa: F401
from tests.test_main_bot_operations import _HANDOFF, start, transfer
from tests.test_main_bot_review import git
from tests.test_main_bot_service import _AUTH, order_project  # noqa: F401
from zf.core.events import EventLog, EventWriter
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.web.chat_checkout import checkout_catalog
from zf.web.main_bot_handoff import COOKIE
from zf.web.server import create_app

BASE = "/api/projects/default/main-bot"
OPERATIONS = BASE + "/threads/orders/operations/"


def test_gateway_subject_cannot_inherit_a_shared_browsers_handoff(managed):
    config, peer, ctx, _ = managed
    root = ctx.project_root
    git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text(ctx.state_dir.name + "/\n")
    (root / "order").write_text("10")
    files = [".gitignore", "order", "zf.yaml"]
    git(root, "add", "--", *files)
    assert git(root, "diff", "--cached", "--name-only").splitlines() == files
    git(root, "commit", "-qm", "test: prepare order fixture", "--", *files)
    (root / "order").write_text("21")
    checkout = checkout_catalog(root)["default_id"]
    TaskStore(ctx.state_dir / "kanban.json").add(Task(id="T1", title="Order totals"))
    EventWriter(EventLog(ctx.state_dir / "events.jsonl")).emit("project.initialized", actor="test")
    app = create_app(ctx.state_dir, config=ctx.config, project_root=root)
    queue = "/api/projects/default/webchat/queue"
    message = {
        "checkout_id": checkout, "thread_id": "orders", "conversation_id": "kanban-agent:default",
        "idempotency_key": "q1", "message": "verify the order", "project_id": "default",
    }

    with TestClient(app, base_url=config.gateway_origin) as client:
        def post(subject, path, data=None, status=200, login="first"):
            token = gateway_token(config, peer, path=path, method="POST", overrides={
                "sub": subject, "sid": subject + "-" + login,
            })
            headers = {"x-zf-access-context": token, "origin": config.gateway_origin}
            response = client.post(path, headers=headers, json=data or {})
            assert response.status_code == status, response.text
            return response.json()

        def handoff(subject, action="view", previous=None, status=200, **extra):
            body = {"action": action, "checkout_id": checkout, **extra}
            if previous:
                body.update(version=previous["version"], revision=previous["handoff"].get("revision", ""))
            return post(subject, OPERATIONS + "handoff", body, status)

        register = OPERATIONS + "register"
        alice = post("alice", register)["browser"]
        first, = [c for c in client.cookies.jar if c.name.startswith(COOKIE)]
        claimed = handoff("alice", "claim", handoff("alice"))
        assert claimed["handoff"]["owner"] == alice
        post("bob", queue, message, 403)
        bob = post("bob", register)["browser"]
        assert alice != bob
        # Binding only the cookie name would let a copied secret retain its old authority.
        second, = [c for c in client.cookies.jar if c.name.startswith(COOKIE) and c.name != first.name]
        client.cookies.set(second.name, first.value, domain=second.domain, path=second.path)
        post("bob", queue, message, 403)
        client.cookies.set(second.name, second.value, domain=second.domain, path=second.path)
        assert post("alice", register, login="renewed")["browser"] == alice
        handoff("bob", "release", claimed, 409)
        offer = handoff("alice", "offer", claimed, recipient=bob, next_step="check price")
        handoff("alice", "accept", offer, 409)
        peer.access_allowed = False
        handoff("bob", "accept", offer, 403)
        peer.access_allowed = True
        accepted = handoff("bob", "accept", offer)
        assert accepted["handoff"]["owner"] == bob
        assert accepted["handoff"]["next_step"] == "check price"
        assert accepted["history"][0]["previous"] == alice
        assert accepted["files"] == claimed["files"] and accepted["tree"] == claimed["tree"]
        handoff("alice", "cancel", offer, 409)
        post("alice", queue, message, 403)
        post("bob", queue, message, 201)


def test_competing_accept_and_cancel_leave_one_audited_owner(order_project):
    ctx, sender = order_project
    checkout = checkout_catalog(ctx.project_root)["default_id"]
    with TestClient(sender.app) as recipient:
        first, second = start(sender), start(recipient)
        claimed = transfer(sender, checkout, "claim", transfer(sender, checkout))
        offer = transfer(sender, checkout, "offer", claimed, recipient=second, next_step="check price")
        ready = Barrier(2)

        def decide(client, action):
            body = {"action": action, "checkout_id": checkout,
                    "version": offer["version"], "revision": offer["handoff"]["revision"]}
            ready.wait(timeout=10)
            return client.post(_HANDOFF, json=body, headers=_AUTH)

        with ThreadPoolExecutor(max_workers=2) as pool:
            accept = pool.submit(decide, recipient, "accept")
            cancel = pool.submit(decide, sender, "cancel")
            replies = [accept.result(), cancel.result()]
        assert sorted(r.status_code for r in replies) == [200, 409]
        action, owner = ("accept", second) if replies[0].is_success else ("cancel", first)
        final = transfer(sender, checkout)
        assert final["handoff"]["owner"] == owner and not final["handoff"]["recipient"]
        assert [row["action"] for row in final["history"]] == [action, "offer", "claim"]
        assert transfer(recipient, checkout)["handoff"] == final["handoff"]
