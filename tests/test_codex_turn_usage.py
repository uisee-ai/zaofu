"""Replay Codex app-server usage across RPC and Dashboard diagnostics."""

from zf.runtime.provider_usage import normalize_provider_usage
from zf.web.headless_agent import _CodexRpcClient


def _start(client, turn_id):
    def ack(request):
        client._queue.put({"id": request["id"], "result": {"turn": {"id": turn_id}}})

    client._write = ack
    client.request("turn/start", {"threadId": client.thread_id})


def _update(turn_id, last, total, thread_id="thread"):
    def bucket(values):
        return dict(zip(("inputTokens", "outputTokens", "cachedInputTokens"), values))

    return {"method": "thread/tokenUsage/updated", "params": {
        "threadId": thread_id, "turnId": turn_id,
        "tokenUsage": {"last": bucket(last), "total": bucket(total), "modelContextWindow": 200000},
    }}


def _finish(client, *updates):
    for update in updates:
        client._queue.put(update)
    client._queue.put({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})
    return client.wait_turn()[1]


def test_rpc_usage_aggregates_only_the_current_turn(tmp_path):
    client = _CodexRpcClient([], cwd=tmp_path, timeout_s=1, tool_timeout_s=1)
    client.thread_id = "thread"
    _start(client, "second")
    first = _update("second", (12539, 54, 100), (25013, 67, 300))
    final = _update("second", (12660, 7, 200), (37673, 74, 500))
    usage = _finish(client, first, first, final, final)
    accounting = normalize_provider_usage(usage, backend="codex-headless")
    assert accounting["turn"] == {
        "input_tokens": 25199, "output_tokens": 61, "total_tokens": 25260, "cached_input_tokens": 300,
    }
    assert accounting["receipt"]["fresh_input_tokens"] == 24899
    assert accounting["cumulative"]["input_tokens"] == 37673
    assert usage["tokenUsage"] == final["params"]["tokenUsage"]

    _start(client, "third")
    current = _update("third", (12698, 13), (50371, 87))
    third = _finish(client, current, final, _update("third", (10, 99), (99, 99), "foreign"))
    assert third["codex_turn_usage"]["input_tokens"] == 12698
    assert third["codex_turn_usage"]["output_tokens"] == 13
    _start(client, "no-usage")
    assert _finish(client) == {}


def test_rpc_usage_falls_back_to_last_request_after_counter_reset(tmp_path):
    client = _CodexRpcClient([], cwd=tmp_path, timeout_s=1, tool_timeout_s=1)
    client.thread_id = "thread"
    _start(client, "reset")
    usage = _finish(client, _update("reset", (5, 2), (500, 6)), _update("reset", (3, 0), (3, 0)))
    assert "codex_turn_usage" not in usage
    assert normalize_provider_usage(usage, backend="codex-headless")["turn"]["output_tokens"] == 0


def test_resume_counters_cannot_be_attributed_to_an_unstarted_turn(tmp_path):
    client = _CodexRpcClient([], cwd=tmp_path, timeout_s=1, tool_timeout_s=1)
    client.thread_id = "thread"
    client._handle_notification(_update("previous", (9, 7), (99, 77)))
    assert client._usage == {}
    _start(client, "current")
    usage = _finish(client, _update("current", (3, None), (102, 77)))
    assert "codex_turn_usage" not in usage
    assert "output_tokens" not in normalize_provider_usage(usage, backend="codex-headless")["turn"]
