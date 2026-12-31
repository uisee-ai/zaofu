"""T09 tests: 1 vs 8 concurrent SSE LiveDeltaBus reader benchmark and slow-client continuity."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.runtime.live_delta_bus import LiveDeltaBus


def _run_concurrent_sse_readers(
    state_dir: Path,
    *,
    reader_count: int,
    delta_count: int = 120,
) -> dict[str, float]:
    bus = LiveDeltaBus(state_dir)
    initial_cursors = bus.current_cursors()
    done_publishing = threading.Event()
    metrics_lock = threading.Lock()
    total_polls = 0
    total_events_seen = 0
    per_reader_counts: list[int] = []
    latencies_ms: list[float] = []

    def reader_loop() -> None:
        nonlocal total_polls, total_events_seen
        cursors = dict(initial_cursors)
        seen_ids: set[str] = set()
        polls = 0
        while True:
            # A poll started before the last publication can return empty after
            # the publisher signals completion. Only a subsequent poll can drain it.
            published_before_poll = done_publishing.is_set()
            rows, cursors = bus.read_since(cursors)
            polls += 1
            now_ms = time.monotonic() * 1000.0
            for ev in rows:
                if ev.id not in seen_ids:
                    seen_ids.add(ev.id)
                    sent_ms = ev.payload.get("sent_ms")
                    if isinstance(sent_ms, (int, float)):
                        latencies_ms.append(max(0.0, now_ms - float(sent_ms)))
            if done_publishing.is_set() and len(seen_ids) >= delta_count:
                break
            if published_before_poll and not rows:
                break
            time.sleep(0.002)
        with metrics_lock:
            total_polls += polls
            total_events_seen += len(seen_ids)
            per_reader_counts.append(len(seen_ids))

    with ThreadPoolExecutor(max_workers=reader_count) as pool:
        futs = [pool.submit(reader_loop) for _ in range(reader_count)]
        for i in range(delta_count):
            bus.publish(
                "agent.session.part.delta",
                {"seq": i, "delta": f"chunk-{i}", "sent_ms": time.monotonic() * 1000.0},
                key="run-sse-bench",
                actor="kanban-agent",
            )
            if i % 20 == 0:
                time.sleep(0.002)
        done_publishing.set()
        for fut in futs:
            fut.result(timeout=10)

    assert all(c == delta_count for c in per_reader_counts)
    return {
        "readers": float(reader_count),
        "total_polls": float(total_polls),
        "events_per_reader": float(delta_count),
        "avg_latency_ms": sum(latencies_ms) / max(1, len(latencies_ms)),
    }


def test_t09_sse_1_vs_8_browsers_and_slow_client_reconnect_continuity(tmp_path: Path) -> None:
    s1 = tmp_path / "bench-1" / ".zf"
    s8 = tmp_path / "bench-8" / ".zf"
    r1 = _run_concurrent_sse_readers(s1, reader_count=1, delta_count=120)
    r8 = _run_concurrent_sse_readers(s8, reader_count=8, delta_count=120)

    assert r1["events_per_reader"] == 120
    assert r8["events_per_reader"] == 120
    # Quantifies current per-connection polling fan-out (~8x polls for 8 browsers)
    assert r8["total_polls"] > r1["total_polls"]

    # Slow client disconnects mid-stream while scratch file is discarded, then reconnects
    # and catches up continuously from committed EventLog truth + fresh LiveDeltaBus cursors.
    state_dir = tmp_path / "slow-client" / ".zf"
    bus = LiveDeltaBus(state_dir)
    log = EventLog(state_dir / "events.jsonl")

    cursors = bus.current_cursors()
    bus.publish("agent.session.part.delta", {"seq": 1, "delta": "part-1 "}, key="turn-1")
    early_rows, cursors = bus.read_since(cursors)
    assert len(early_rows) == 1

    # Client drops; turn finishes and commits final answer to ledger, scratch file discarded
    bus.publish("agent.session.part.delta", {"seq": 2, "delta": "part-2"}, key="turn-1")
    log.append(ZfEvent(
        type="kanban.agent.reply",
        id="evt-final-1",
        actor="kanban-agent",
        payload={"turn_id": "turn-1", "answer": "part-1 part-2"},
    ))
    bus.discard("turn-1")

    # Slow client reconnects: snapshot from EventLog recovers complete committed text
    snapshot_events = log.read_all()
    assert [e.payload["answer"] for e in snapshot_events if e.type == "kanban.agent.reply"] == ["part-1 part-2"]

    # Fresh deltas after reconnect stream cleanly from new cursors
    new_cursors = bus.current_cursors()
    bus.publish("agent.session.part.delta", {"seq": 1, "delta": "next-turn"}, key="turn-2")
    after_rows, _ = bus.read_since(new_cursors)
    assert [e.payload["delta"] for e in after_rows] == ["next-turn"]
