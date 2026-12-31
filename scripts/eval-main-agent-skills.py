"""Score host-observed method delivery against independent, per-turn review labels."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path


def ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def score(events, labels: dict) -> dict:
    totals = Counter()
    seen = set()
    for event in events:
        if "type" in event:
            if event["type"] != "kanban.agent.reply" or event.get("actor") != "web":
                continue
            event = event["payload"]
        evidence = (event.get("telemetry") or {}).get("main_agent_skills")
        if not isinstance(evidence, dict):
            continue
        turn = event["turn_id"]
        if not turn or turn in seen:
            raise ValueError("Expected unique turn IDs in a single project export")
        seen.add(turn)
        if event.get("status") != "completed":
            totals["failed"] += 1
            continue
        totals["completed"] += 1
        totals["catalog_errors"] += int(evidence["catalog_error"])
        totals["denied"] += evidence["denied"]
        totals["estimated_tokens"] += evidence["estimated_tokens"]
        usage = event.get("usage") or {}
        tokens = (usage.get("codex_turn_usage") or usage).get("input_tokens")
        if type(tokens) is int and tokens >= 0:
            totals["usage_samples"] += 1
            totals["turn_input_tokens"] += tokens
        shown = set(evidence["indexed"]) | set(evidence["listed"])
        reads = evidence["reads"]
        totals["reference_reads"] += sum(r["kind"] == "reference" for r in reads)
        inline = {r["name"] for r in reads if r["kind"] == "method" and r["mode"] == "inline"}
        selected = {r["name"] for r in reads if r["kind"] == "method" and r["mode"] == "tool"} - inline
        totals["shown"] += len(shown)
        totals["inline"] += len(inline)
        totals["selected"] += len(selected)
        if turn not in labels:
            totals["unlabeled"] += 1
            continue
        label = labels[turn]
        if not isinstance(label.get("expected"), list) or not all(isinstance(n, str) for n in label["expected"]):
            raise ValueError("Each review requires an expected list. Use [] for an unrelated turn.")
        expected = set(label["expected"])
        delivered = inline | selected
        totals["labeled"] += 1
        totals["hits"] += len(expected & delivered)
        totals["misses"] += len(expected - delivered)
        totals["irrelevant"] += len(delivered - expected)
        totals["auto_hits"] += len(selected & expected)
        totals["auto_false"] += len(selected - expected)
        if not expected:
            totals["negative"] += 1
            totals["false_positive_turns"] += bool(selected)
        helpful = label.get("helpful", {})
        if not isinstance(helpful, dict) or any(name not in delivered or type(v) is not bool
                                                for name, v in helpful.items()):
            raise ValueError("Helpfulness must be a boolean for each independently reviewed delivery")
        totals["reviewed"] += len(helpful)
        totals["helpful"] += sum(helpful.values())
    return {
        **{key: totals[key] for key in (
            "completed", "failed", "unlabeled", "labeled", "catalog_errors", "denied", "shown", "inline",
            "selected", "reference_reads", "hits", "misses", "irrelevant", "auto_hits", "auto_false",
            "negative", "false_positive_turns", "reviewed", "helpful", "estimated_tokens", "usage_samples",
            "turn_input_tokens",
        )},
        "unmatched_labels": len(set(labels) - seen),
        "recall": ratio(totals["hits"], totals["hits"] + totals["misses"]),
        "auto_precision": ratio(totals["auto_hits"], totals["auto_hits"] + totals["auto_false"]),
        "false_positive_rate": ratio(totals["false_positive_turns"], totals["negative"]),
        "helpful_rate": ratio(totals["helpful"], totals["reviewed"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path, help="Project JSONL event export or JSONL reply payloads")
    parser.add_argument("--labels", type=Path, help="Independent JSON review keyed by turn_id")
    args = parser.parse_args()
    labels = json.loads(args.labels.read_text(encoding="utf-8")) if args.labels else {}
    with args.events.open(encoding="utf-8") as stream:
        print(json.dumps(score((json.loads(line) for line in stream if line.strip()), labels), indent=2))
