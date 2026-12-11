from __future__ import annotations

import json
from pathlib import Path

import pytest

from zf.runtime.agent_session_output import (
    apply_agent_output_contract,
    read_agent_output_artifact,
)


def test_large_agent_output_spills_to_state_dir_artifact(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    raw = "line\n" * 3000

    payload = apply_agent_output_contract(
        state_dir,
        {"content": raw, "refs": {"output": raw}},
        metadata={"run_id": "run-1", "part_id": "tool-result"},
        threshold_bytes=64,
    )

    raw_output = payload["refs"]["raw_output"]
    assert payload["content"] != raw
    assert payload["refs"]["output"] == payload["content"]
    assert raw_output["ref_schema_version"] == "sidecar-ref.v1"
    assert raw_output["kind"] == "agent_session_output"
    assert raw_output["ref"] == raw_output["raw_ref"]
    assert raw_output["raw_ref"].startswith("artifacts/agent-session-output/run-1/")
    assert raw_output["sha256"]
    assert raw not in json.dumps(payload, ensure_ascii=False)

    page = read_agent_output_artifact(state_dir, raw_output["raw_ref"])
    assert page["content"] == raw
    assert page["sha256"] == raw_output["sha256"]
    assert page["line_count"] == 3001


def test_read_agent_output_artifact_rejects_path_escape(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        read_agent_output_artifact(tmp_path / ".zf", "../secret.txt")


def test_read_agent_output_artifact_detects_hash_mismatch(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    raw = "line\n" * 3000
    payload = apply_agent_output_contract(
        state_dir,
        {"content": raw},
        metadata={"run_id": "run-1", "part_id": "tool-result"},
        threshold_bytes=64,
    )
    raw_ref = payload["refs"]["raw_output"]["raw_ref"]
    (state_dir / raw_ref).write_text("tampered", encoding="utf-8")

    with pytest.raises(ValueError):
        read_agent_output_artifact(state_dir, raw_ref)


@pytest.mark.parametrize("page_limit", [1, 2, 3, 4, 5, 7, 13])
def test_read_agent_output_artifact_preserves_multibyte_utf8_across_pages(
    tmp_path: Path,
    page_limit: int,
) -> None:
    state_dir = tmp_path / ".zf"
    raw = "A中文测试🚀café结束🎉\n第二行汉字与Emoji🔥"
    payload = apply_agent_output_contract(
        state_dir,
        {"content": raw},
        metadata={"run_id": "run-utf8", "part_id": "tool-result"},
        threshold_bytes=1,
    )
    raw_ref = payload["refs"]["raw_output"]["raw_ref"]

    pieces: list[str] = []
    offset: int | None = 0
    seen_offsets: set[int] = set()
    while offset is not None:
        assert offset not in seen_offsets
        seen_offsets.add(offset)
        page = read_agent_output_artifact(
            state_dir,
            raw_ref,
            offset=offset,
            limit=page_limit,
        )
        assert "\ufffd" not in page["content"]
        pieces.append(page["content"])
        offset = page["next_offset"]

    assert "".join(pieces) == raw


def test_read_agent_output_artifact_detects_same_size_tamper(tmp_path: Path) -> None:
    state_dir = tmp_path / ".zf"
    raw = "中文日志内容一二三四五六七八九十"
    payload = apply_agent_output_contract(
        state_dir,
        {"content": raw},
        metadata={"run_id": "run-tamper", "part_id": "tool-result"},
        threshold_bytes=1,
    )
    raw_ref = payload["refs"]["raw_output"]["raw_ref"]
    tampered = "英文日志内容一二三四五六七八九十"
    assert len(tampered.encode("utf-8")) == len(raw.encode("utf-8"))
    (state_dir / raw_ref).write_text(tampered, encoding="utf-8")

    with pytest.raises(ValueError, match="hash"):
        read_agent_output_artifact(state_dir, raw_ref, offset=0, limit=9)


def test_new_agent_output_omits_redundant_preview_head_tail_and_derives_on_demand(
    tmp_path: Path,
) -> None:
    from zf.runtime.agent_session_output import derive_agent_output_preview

    state_dir = tmp_path / ".zf"
    raw = "HEADER_START\n" + ("middle line content\n" * 2000) + "==== 42 passed in 1.23s ===="
    payload = apply_agent_output_contract(
        state_dir,
        {"content": raw},
        metadata={"run_id": "run-slim", "part_id": "tool-result"},
        threshold_bytes=64,
    )
    raw_output = payload["refs"]["raw_output"]
    assert "HEADER_START" in payload["content"]
    assert "==== 42 passed in 1.23s ====" in payload["content"]
    assert not {"preview", "head", "tail"}.intersection(raw_output)

    meta_path = state_dir / raw_output["meta_ref"]
    persisted_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert not {"preview", "head", "tail"}.intersection(persisted_meta)
    assert meta_path.stat().st_size < 2048

    derived = derive_agent_output_preview(state_dir, raw_output["raw_ref"])
    assert derived["head"].startswith("HEADER_START")
    assert derived["tail"].endswith("==== 42 passed in 1.23s ====")
    assert "==== 42 passed in 1.23s ====" in derived["preview"]

    # Legacy metadata files that still contain preview/head/tail remain readable
    persisted_meta["preview"] = derived["preview"]
    persisted_meta["head"] = derived["head"]
    persisted_meta["tail"] = derived["tail"]
    meta_path.write_text(json.dumps(persisted_meta), encoding="utf-8")
    page = read_agent_output_artifact(state_dir, raw_output["raw_ref"])
    assert page["content"] == raw
