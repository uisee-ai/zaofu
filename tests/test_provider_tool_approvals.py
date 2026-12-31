"""A user decision must stay bound to its native call, attempt and workspace."""

from pathlib import Path

import pytest

from zf.web.acp_headless import AcpJsonRpcClient
from zf.web.agent_turn_store import AgentTurnConflict, AgentTurnStore
from zf.web.main_bot_runtime import TOOL_APPROVAL_BROKER, ToolApprovalBroker
from zf.web.provider_approvals import CodexPatchReview, ProviderApprovals


def _acp(options, behavior, profile="project_writer"):
    client = object.__new__(AcpJsonRpcClient)
    client.permission_profile = profile
    client.on_permission_request = lambda params: {"behavior": behavior}
    return client._handle_permission_request({"options": [
        {"optionId": value, "kind": kind} for kind, value in options
    ]})["outcome"]


@pytest.mark.parametrize("reverse", [True, False])
def test_acp_never_substitutes_a_persistent_decision(reverse):
    options = [("allow_always", "a"), ("reject_always", "b"), ("reject_once", "c"), ("allow_once", "d")]
    if reverse:
        options.reverse()
    assert _acp(options, "allow") == {"outcome": "selected", "optionId": "d"}
    assert _acp(options, "deny") == {"outcome": "selected", "optionId": "c"}
    assert _acp(options, "deny", "workspace_writer")["optionId"] == "d"


@pytest.mark.parametrize("options", [
    [], [("allow_always", "a"), ("reject_always", "b")], [("allow_once", "")],
    [("allow_once", "ambiguous"), ("allow_always", "ambiguous")],
])
def test_acp_missing_or_ambiguous_one_shot_options_cancel(options):
    for profile in ("workspace_writer", "project_writer"):
        assert _acp(options, "allow", profile) == {"outcome": "cancelled"}
    assert _acp([("allow_once", "a"), ("reject_always", "r")], "deny") == {"outcome": "cancelled"}


def _start(root):
    store = AgentTurnStore(root)
    turn, _ = store.submit(
        project_id="default", conversation_id="chat", thread_id="t", backend="codex-headless",
        permission_profile="project_writer", idempotency_key="request",
    )
    claim = store.claim(turn["turn_id"], owner="worker")
    store.mark_running(claim)
    args = dict(state_dir=root, turn_id=claim.turn_id, attempt_id=claim.attempt_id,
                tool_name="Edit", tool_input={"path": "a"}, session_scope="s", timeout_s=3)
    return store, claim, args


def test_grant_requires_exact_input_and_current_attempt(tmp_path):
    store, claim, args = _start(tmp_path)
    broker = ToolApprovalBroker()
    decisions = iter(["allow_once", "allow_session", "decline", "deny"])
    seen = []

    def answer(item):
        iid = item["interaction_id"]
        seen.append(iid)
        store.renew(claim)
        assert store.get(claim.turn_id)["state"] == "waiting_input"
        response = {"decision": next(decisions)}
        store.answer_interaction(iid, revision=1, response=response)
        assert broker.resolve(iid, response)
        assert not broker.resolve(iid, response)
        assert store.get(claim.turn_id)["state"] == "running"

    args["on_created"] = answer
    assert broker.request_and_wait(**args)["decision"] == "allow"
    assert broker.request_and_wait(**args)["decision"] == "allow"
    assert broker.request_and_wait(**args)["scope"] == "session_cached"
    assert broker.request_and_wait(**{**args, "tool_input": {"path": "b"}})["decision"] == "deny"
    assert broker.request_and_wait(**{**args, "session_scope": "other"})["decision"] == "deny"
    assert len(set(seen)) == 4
    store.apply_control(operation="cancel", turn_id=claim.turn_id, idempotency_key="stop")
    assert broker.request_and_wait(**args)["decision"] == "deny"


def test_stopped_and_timed_out_approvals_cannot_be_replayed(tmp_path):
    store, claim, args = _start(tmp_path)
    broker = ToolApprovalBroker()
    seen = []
    result = broker.request_and_wait(**{**args, "timeout_s": 1}, on_created=seen.append)
    assert result["decision"] == "deny"
    assert store.get(claim.turn_id)["state"] == "running"

    def cancel(item):
        seen.append(item)
        store.apply_control(operation="cancel", turn_id=claim.turn_id, idempotency_key="stop")

    assert broker.request_and_wait(**args, on_created=cancel)["decision"] == "deny"
    assert store.get(claim.turn_id)["state"] == "cancelled"
    for item, status in zip(seen, ("expired", "cancelled"), strict=True):
        iid = item["interaction_id"]
        assert store.get_interaction(iid)["status"] == status
        with pytest.raises(AgentTurnConflict, match=status):
            store.answer_interaction(iid, revision=1, response={"decision": "allow_once"})
        assert not broker.resolve(iid, {"decision": "allow_once"})


def test_invalid_decision_and_unavailable_session_are_not_consumed(tmp_path):
    store, claim, args = _start(tmp_path)
    req = {"tool": "edit", "args_digest": "sha", "origin": "provider_tool", "session_allowed": False}
    item, _ = store.request_interaction(turn_id=claim.turn_id, attempt_id=claim.attempt_id,
                                        kind="tool_approval", request=req)
    for decision in ("allow_session", "allow_always", "accept", "approve"):
        with pytest.raises(AgentTurnConflict):
            store.answer_interaction(item["interaction_id"], revision=1, response={"decision": decision})
    assert store.get_interaction(item["interaction_id"])["status"] == "pending"


def test_session_boundary_and_acp_input_identity(tmp_path, monkeypatch):
    calls = []

    def capture(**kwargs):
        calls.append(kwargs)
        return {"decision": "allow"}

    monkeypatch.setattr(TOOL_APPROVAL_BROKER, "request_and_wait", capture)
    base = dict(state_dir=tmp_path, turn_id="t", attempt_id="a", backend="antigravity-headless",
                thread_id="thread", project_id="project", checkout_id="main", cwd=tmp_path,
                profile="project_writer", timeout_s=10)
    for override in ({}, {"backend": "codex-headless"}, {"thread_id": "other"},
                     {"checkout_id": "second"}, {"cwd": tmp_path / "second"}, {"project_id": "other"}):
        callback = ProviderApprovals(**{**base, **override})
        callback.session_id = "s"
        callback({"sessionId": "s", "toolCall": {"title": "edit", "toolCallId": "id", "rawInput": {"x": 1}}})
        assert "toolCallId" not in calls[-1]["tool_input"]
    assert len({c["session_scope"] for c in calls}) == 6
    assert callback({"sessionId": "wrong"})["behavior"] == "deny"
    assert len(calls) == 6
    callback({"sessionId": "s", "toolCall": {"title": "edit", "toolCallId": "any"}})
    assert not calls[-1]["session_scope"]


def test_codex_accepts_only_bound_single_use_project_patches(tmp_path: Path):
    policy = {"allowed_write_paths": ["docs/plans/"]}
    allowed = tmp_path / "docs/plans"
    allowed.mkdir(parents=True)
    (allowed / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    calls = []

    def answer(payload):
        calls.append(payload)
        return {"behavior": "allow"}

    review = CodexPatchReview(answer, tmp_path, policy)
    params = {"threadId": "t", "turnId": "turn", "itemId": "i"}
    method = "item/fileChange/requestApproval"

    def begin(path, kind):
        item = {"type": "fileChange", "id": "i", "changes": [{"path": path, "kind": kind, "diff": "x"}]}
        review.observe("item/started", {**params, "item": item})

    assert not review.approve("t", method, params)
    for bad in ("docs/plans/link/b", "../x", "board.mjs"):
        begin(bad, {"type": "add"})
        assert not review.approve("t", method, params)
    begin("docs/plans/a", {"type": "update", "move_path": "board.mjs"})
    assert not review.approve("t", method, params)
    begin("docs/plans/a", {"type": "add"})
    assert not review.approve("t", method, {**params, "grantRoot": str(tmp_path)})
    begin("docs/plans/a", {"type": "add"})
    assert not review.approve("s", method, params)
    assert not review.approve("t", "item/commandExecution/requestApproval", params)
    assert review.approve("t", method, params)
    assert not review.approve("t", method, params)
    assert len(calls) == 1


@pytest.mark.parametrize("lost", [True, False])
def test_pending_call_is_retired_with_its_attempt(tmp_path, lost):
    store, claim, args = _start(tmp_path)
    pending, _ = store.request_interaction(
        turn_id=claim.turn_id, attempt_id=claim.attempt_id, kind="tool_approval",
        request={"tool": "edit", "args_digest": "input", "origin": "provider_tool"},
    )
    iid = pending["interaction_id"]
    with pytest.raises(AgentTurnConflict):
        store.answer_interaction(iid, revision=1, response={"decision": "allow_once", "approved": False})
    if lost:
        store.reconcile_expired(now="2099-01-01T00:00:00Z")
    else:
        store.settle(claim, state="failed")
    assert store.get_interaction(iid)["status"] == "cancelled"
    assert not store.get(claim.turn_id)["pending_interaction_id"]
    with pytest.raises(AgentTurnConflict):
        store.answer_interaction(iid, revision=1, response={"decision": "allow_once"})


def test_codex_does_not_apply_a_patch_to_a_changed_target(tmp_path):
    path = tmp_path / "docs/plans/a"
    path.parent.mkdir(parents=True)

    def changed(_):
        path.write_text("another writer")
        return {"behavior": "allow"}

    review = CodexPatchReview(changed, tmp_path, {"allowed_write_paths": ["docs/plans/"]})
    params = {"threadId": "t", "turnId": "turn", "itemId": "i"}
    change = {"path": str(path), "kind": {"type": "add"}, "diff": "x"}
    item = {"type": "fileChange", "id": "i", "changes": [change]}
    review.observe("item/started", {**params, "item": item})
    assert not review.approve("t", "item/fileChange/requestApproval", params)


def test_antigravity_ask_isolated_scopes_and_invalid_policy(tmp_path):
    import json
    from contextlib import ExitStack

    from zf.web.provider_approvals import antigravity_ask_argv

    cli = tmp_path / ".gemini" / "antigravity-cli"
    with pytest.raises(RuntimeError, match="provider failed"), ExitStack() as stack:
        first, second = [antigravity_ask_argv(["agy", "acp"], tmp_path, stack) for _ in range(2)]
        assert first[-1] != second[-1]
        for argv in (first, second):
            assert argv[:-1] == ["agy", "acp", "--cli_dir_name"]
            rules = json.loads((cli / argv[-1] / "settings.json").read_text())
            assert rules["permissions"]["ask"] == ["write_file(*)", "command(*)"]
        raise RuntimeError("provider failed")
    assert not list(cli.iterdir())
    with ExitStack() as stack:
        for option in ("--dangerously-skip-permissions", "--cli_dir_name=custom", "--app-data-dir", "--settings"):
            with pytest.raises(ValueError, match="conflicting"):
                antigravity_ask_argv(["agy", "acp", option], tmp_path, stack)
        for bad in ("{", "[]", '{"permissions":null}', '{"permissions":{"ask":"invalid"}}'):
            (cli / "settings.json").write_text(bad)
            with pytest.raises(ValueError):
                antigravity_ask_argv(["agy", "acp"], tmp_path, stack)
            assert not list(cli.glob("zf-ask-*"))


@pytest.mark.parametrize("answer", ["allow", "deny", "swap"])
def test_patch_approval_only_prepares_missing_parents_after_allow(tmp_path, answer):
    target = tmp_path / "docs/plans/notice.md"
    params = {"threadId": "t", "turnId": "turn", "itemId": "i"}

    def decide(payload):
        assert not target.parent.exists()
        assert payload["input"]["create_directories"] == ["docs", "docs/plans"]
        if answer == "swap":
            (tmp_path / "outside").mkdir()
            (tmp_path / "docs").symlink_to(tmp_path / "outside", target_is_directory=True)
            return {"behavior": "allow"}
        return {"behavior": answer}

    review = CodexPatchReview(decide, tmp_path, {"allowed_write_paths": ["docs/plans/"]})
    change = {"path": "docs/plans/notice.md", "kind": {"type": "add"}, "diff": "threshold"}
    review.observe("item/started", {**params, "item": {"id": "i", "type": "fileChange", "changes": [change]}})
    assert review.approve("t", "item/fileChange/requestApproval", params) is (answer == "allow")
    assert target.parent.is_dir() is (answer == "allow")
    assert not target.exists()


def test_recreated_store_cannot_inherit_a_session_grant(tmp_path):
    broker = ToolApprovalBroker()
    prompts = []
    for name, decision in (("original", "allow_session"), ("replacement", "decline")):
        store, _, args = _start(tmp_path / name)

        def answer(item):
            prompts.append(item["interaction_id"])
            store.answer_interaction(item["interaction_id"], revision=1, response={"decision": decision})
            broker.resolve(item["interaction_id"], {})

        result = broker.request_and_wait(**args, on_created=answer)
        assert result["decision"] == ("allow" if name == "original" else "deny")
    assert len(prompts) == 2
