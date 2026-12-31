"""Exercise the provider envelope through ingestion, routing and the Web projection."""

import json

import pytest

from tests.e2e.test_channel_group_product_mock_e2e import _create_group, _post, _runtime
from zf.runtime.channel_conversation_projection import project_channel_conversation
from zf.runtime.channel_reply_parsing import channel_reply_prose
from zf.runtime.channel_reply_stream import ChannelReplyStreamFilter
from zf.runtime.channel_router import detect_channel_mention_tokens
from zf.runtime.channel_sidecar import hydrate_channel_message_text


@pytest.mark.parametrize("field", ["body", "reply", "content", "message", "summary"])
def test_json_handoff_round_trip(tmp_path, field):
    state, log, writer, service = _runtime(tmp_path)
    channel = _create_group(service, writer, mode="clarification", members=(
        ("pm", "product_pm"), ("arch", "architect"), ("dev", "developer"), ("qa", "qa"),
    ))
    text = "核对边界。" + "字" * 2500 + "\n@arch @dev @qa @unknown @arch"
    raw = json.dumps({field: text, "consumed_message_digests": ["@pm"]}, ensure_ascii=False)
    args = dict(client_message_id="relay", member_id="pm", role="assistant", text=raw)
    first = _post(service, writer, channel, **args)
    assert first["route"]["targets"] == ["arch", "dev", "qa"]
    _post(service, writer, channel, **args)
    page = project_channel_conversation(state, channel)
    message = next(m for m in page["messages"] if m["member_id"] == "pm")
    assert message["text"] == text
    receipts = {r["target"]: r for r in message["recipient_status"]}
    assert receipts["unknown"]["reason"] == "no_target"
    assert len({receipts[k]["request_id"] for k in ("arch", "dev", "qa")}) == 3
    assert len(page["reply_requests"]) == 3
    event = next(e for e in log.read_all() if e.type == "channel.message.posted")
    assert "consumed_message_digests" not in event.payload["text"]
    assert hydrate_channel_message_text(state, event.payload, strict=True) == raw


@pytest.mark.parametrize("fenced", [True, False])
def test_trailing_receipt_is_not_speech_but_remains_auditable(tmp_path, fenced):
    state, log, writer, service = _runtime(tmp_path)
    channel = _create_group(service, writer, mode="conversation", members=(("pm", "product_pm"),))
    prose = 'Keep the phone field.\n\n```json\n{"field":"phone"}\n```'
    metadata = json.dumps({"consumed_message_digests": ["abc"], "consumed_contribution_refs": []}, indent=2)
    raw = prose + "\n\n" + (f"```json\n{metadata}\n```" if fenced else metadata)
    assert channel_reply_prose(raw) == prose
    stream = ChannelReplyStreamFilter()
    assert ("".join(stream.feed(c) for c in raw) + stream.finish()).rstrip() == prose
    _post(service, writer, channel, client_message_id="receipt", member_id="pm", role="assistant", text=raw)
    event = next(e for e in log.read_all() if e.type == "channel.message.posted")
    assert event.payload["text"] == prose
    assert hydrate_channel_message_text(state, event.payload, strict=True) == raw
    assert project_channel_conversation(state, channel)["messages"][0]["text"] == prose


@pytest.mark.parametrize("receipt", [
    "consumed_message_digests: `" + "af" * 32 + "`",
    '`consumed_message_digests`：  \n`["' + "af" * 32 + '"]`',
])
def test_trailing_markdown_digest_stays_in_audit_only(tmp_path, receipt):
    state, log, writer, service = _runtime(tmp_path)
    channel = _create_group(service, writer, mode="conversation", members=(("pm", "product_pm"),))
    prose = "1. 支持验证码自动填充。\n2. 支持整串粘贴。"
    raw = prose + "\n\n" + receipt + "\n"
    assert channel_reply_prose(raw) == prose
    stream = ChannelReplyStreamFilter()
    assert ("".join(stream.feed(c) for c in raw) + stream.finish()).rstrip() == prose
    _post(service, writer, channel, client_message_id="receipt", member_id="pm", role="assistant", text=raw)
    event = next(e for e in log.read_all() if e.type == "channel.message.posted")
    assert event.payload["text"] == prose
    assert hydrate_channel_message_text(state, event.payload, strict=True).rstrip() == raw.rstrip()
    assert project_channel_conversation(state, channel)["messages"][0]["text"] == prose
    for example in (raw + "Normal text", f"Example\n```md\n{receipt}\n```", "Example\nconsumed_message_digests: abc"):
        assert channel_reply_prose(example) == example
        stream = ChannelReplyStreamFilter()
        assert stream.feed(example) + stream.finish() == example


def test_legacy_mapping_is_unwrapped_only_for_plan_openers(tmp_path):
    state, log, writer, service = _runtime(tmp_path)
    channel = _create_group(service, writer, mode="conversation", members=(("pm", "product_pm"),))
    raw = str({"business_requirement": "显示空状态", "project_paths": ["/tmp/test-project"]})
    for index, refs in enumerate(({}, {"discussion_seed": raw, "discussion_seed_digest": "sha256:test"})):
        _post(service, writer, channel, client_message_id=f"seed-{index}", member_id="operator",
              role="user", text=raw, refs=refs)
    page = project_channel_conversation(state, channel)
    assert [message["text"] for message in page["messages"]] == [raw, "显示空状态"]
    assert all(hydrate_channel_message_text(state, e.payload, strict=True) == raw
               for e in log.read_all() if e.type == "channel.message.posted")


def test_regular_json_and_mixed_business_fields_are_preserved():
    for example in ('{"result":"ok"}', '{"consumed_message_digests":[],"example":true}'):
        text = f"Example\n```json\n{example}\n```"
        assert channel_reply_prose(text) == text


def test_code_quotes_metadata_and_non_addresses_are_inert():
    raw = json.dumps({"content": "`@a`\n> @b\n```ts\n@c\n```\n“@d” https://x/@e a@b.co @qa",
                      "summary": "@pm", "consumed_message_digests": []})
    assert detect_channel_mention_tokens(channel_reply_prose(raw)) == ["qa"]
    assert detect_channel_mention_tokens(channel_reply_prose('{"metadata":"@qa"}')) == []
    assert detect_channel_mention_tokens(channel_reply_prose(raw[:-1])) == []
    assert channel_reply_prose("hello\n<!-- zf:channel-contract -->\n@qa") == "hello"
    assert channel_reply_prose('{"ordinary":"json"}') == '{"ordinary":"json"}'
    stream = ChannelReplyStreamFilter()
    assert not "".join(stream.feed(char) for char in raw) + stream.finish()


def test_reordered_envelope_does_not_leak_its_first_key_to_the_live_stream():
    from dataclasses import dataclass
    from zf.runtime.channel_reply_stream import ChannelVisibleMessageEmitter
    from zf.runtime.channel_reply_text import INVALID_REPLY

    @dataclass
    class Text:
        content: str
        type: str = "text"

    raw = json.dumps({"other": "@dev", "text": "hello\n@qa", "consumed_message_digests": ["@pm"]})
    emitted = []
    bridge = ChannelVisibleMessageEmitter(emitted.append)
    for char in raw:
        bridge.emit(Text(char))
    assert not emitted
    bridge.finish(raw)
    assert emitted == [Text("hello\n@qa")]
    assert channel_reply_prose('{"reply": "broken\n@pm') == INVALID_REPLY
    code = '```json\n{"message":"@qa"}\n```'
    assert detect_channel_mention_tokens(channel_reply_prose(code)) == []


def test_summary_is_only_a_fallback_for_a_receipted_reply():
    assert channel_reply_prose('{"summary":"ordinary data"}') == '{"summary":"ordinary data"}'
    raw = json.dumps({"summary": "15 minutes", "consumed_message_digests": ["a" * 64]})
    assert channel_reply_prose(raw) == "15 minutes"
