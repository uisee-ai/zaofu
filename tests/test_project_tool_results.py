"""Verify user-visible tool receipts without recording private tool inputs or output."""
import json
from pathlib import Path

import pytest

from tests.test_main_agent_project_isolation import invoke
from tests.test_main_agent_skill_delivery import dispatch
from tests.test_webchat_runtime_integration import _state
from zf.web.headless_agent import _CodexRpcClient
from zf.web.headless_turn_observability import _message_event_payload
from zf.web.webchat_runtime import DurablePartRecorder, prepare_durable_webchat_run

GUIDES = ["references/" + name + ".md" for name in (
    "cinematic", "driving", "photorealism", "renderer-selection", "asset-pipeline", "lighting-camera", "visual-review",
)]


@pytest.mark.parametrize("backend", ["codex-headless", "claude-headless"])
def test_real_method_batch_is_ordered_bounded_and_partial(tmp_path, backend):
    def inspect(prompt, tools):
        call = invoke(tools, backend)
        spec = next(s for s in tools.specs() if s["name"] == "read_skill")
        assert spec["inputSchema"]["properties"]["paths"]["maxItems"] == 12
        args = {"name": "living-scenarios"}
        assert not call("read_skill", dict(args, paths=GUIDES[:1]))[0]
        assert call("read_skill", args)[0]
        ok, data = call("read_skill", dict(args, paths=GUIDES))
        assert ok
        for i, item in enumerate(json.loads(data)["items"]):
            assert item["index"] == i and item["path"] == GUIDES[i] and item["ok"]
            assert item["content"] == (Path("yoke/living-scenarios") / GUIDES[i]).read_text()
        ok, data = call("read_skill", dict(args, paths=[GUIDES[0], "../personal.env", GUIDES[-1]]))
        assert not ok and "../personal.env" not in data
        assert [x["ok"] for x in json.loads(data)["items"]] == [True, False, True]
        for bad in [[], [1], ["SKILL.md"], GUIDES * 2, ["a", "a"], ["a" * 321], "bad"]:
            assert not call("read_skill", dict(args, paths=bad))[0]
        assert not call("read_skill", dict(args, paths=GUIDES, path=GUIDES[0]))[0]
        ok, data = call("read_skill", dict(args, paths=GUIDES))
        assert not ok and sum(x["ok"] for x in json.loads(data)["items"]) == 6

    evidence = dispatch(tmp_path, "Read methods", inspect, backend)["main_agent_skills"]
    assert len(evidence["reads"]) == 16


def receipt(client, call, success, *, args=None, text="", tool="project_shell", turn="one", status=None):
    item = dict(type="dynamicToolCall", tool=tool, id=call, arguments=args or {"command": "sample-private-input"})
    if success == "start":
        return client._handle_notification(dict(method="item/started", params={"item": item, "turnId": turn}))
    item.update(status=status or ("failed" if success is False else "completed"), success=success,
                contentItems=[{"type": "inputText", "text": text}])
    return client._handle_notification(dict(method="item/completed", params={"item": item, "turnId": turn}))


@pytest.fixture
def client(tmp_path):
    return _CodexRpcClient([], cwd=tmp_path, timeout_s=3, tool_timeout_s=3)


def test_retry_needs_a_later_matching_success_in_this_turn(client):
    receipt(client, "a", "start")
    receipt(client, "parallel", "start")
    first = receipt(client, "a", False, text="Exit 1\nprivate stderr")
    assert first.raw["tool_outcome"] == "failed" and first.raw["tool_feedback"] == {"exit_code": 1}
    assert "retry_of" not in receipt(client, "parallel", True).raw["tool_feedback"]
    for call, data in [("other", {"args": {"command": "other"}}), ("next", {"turn": "two"})]:
        receipt(client, call, "start", **data)
        assert "retry_of" not in receipt(client, call, True, **data).raw["tool_feedback"]
    receipt(client, "b", "start")
    assert receipt(client, "b", True, text="Exit 0\n").raw["tool_feedback"] == {"retry_of": "a", "exit_code": 0}
    assert receipt(client, "c", None).raw["tool_outcome"] == "unknown"
    assert receipt(client, "d", False, status="completed").raw["tool_outcome"] == "failed"
    assert receipt(client, "e", True, status="failed").raw["tool_outcome"] == "failed"
    assert receipt(client, "f", False, status="cancelled").raw["tool_outcome"] == "cancelled"


def test_stream_and_durable_feedback_omit_raw_outputs(tmp_path, client):
    state = _state(tmp_path)
    run = prepare_durable_webchat_run(state_dir=state, project_root=tmp_path,
                                     payload={"project_id": "default", "conversation_id": "c", "thread_key": "main"},
                                     message="run", backend="codex-headless", permission_profile="workspace_writer",
                                     turn_id="tool-status", user_message_id="msg-tool-status")
    recorder = DurablePartRecorder(state_dir=state, run=run)
    sample = json.dumps({"items": [{"ok": True, "content": "private-body"}, {"ok": False}]})
    for key, tool, text, expected in [
        ("a", "read_skill", sample, {"read_count": 1, "requested_count": 2}),
        ("b", "project_shell", "Exit 3\nprivate stderr", {"exit_code": 3}),
        ("c", "project_shell", "Cloud sandbox timeout. No changes applied.", {"reason": "timeout"}),
        ("d", "read_skill", "Method unavailable, not selected", {"reason": "skill_unavailable"}),
    ]:
        recorder(receipt(client, key, "start", tool=tool))
        event = receipt(client, key, False, text=text, tool=tool)
        live = _message_event_payload(event)
        assert live["tool_feedback"] == expected and "private" not in json.dumps(live)
        recorder(event)
        saved = recorder.store.replay_parts(run.turn_id)["items"][-1]
        assert saved["refs"]["tool_feedback"] == expected and "private" not in json.dumps(saved)
