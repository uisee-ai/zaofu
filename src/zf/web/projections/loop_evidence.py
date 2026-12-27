"""Small, allowlisted links from a Loop projection to canonical trace records."""
from __future__ import annotations

from collections import Counter
from typing import Any

from zf.core.events import ZfEvent
from zf.runtime.run_scope import event_run_id, run_aliases
from zf.web.projections.trace_identity import event_trace_id, wire_trace_id


def _ref(seq: int, event: ZfEvent) -> dict:
    return {"seq": seq, "id": event.id, "type": event.type, "ts": event.ts,
            "trace_id": wire_trace_id(event_trace_id(event))[0]}


def _task(event: ZfEvent) -> str:
    return str(event.task_id or event.payload.get("task_id") or "")


def attach_loop_evidence(view: dict[str, Any], rows: list[tuple[int, ZfEvent]]) -> None:
    """Resolve identities before emitting hyperlinks. Never infer revisions from names."""
    timeline = view.get("timeline")
    run = view.get("run", {}).get("run_id")
    if not timeline or not run:
        return
    aliases = run_aliases(event for _, event in rows)
    scoped = {seq: event for seq, event in rows if event_run_id(event, aliases=aliases) == run}
    occurrences = Counter(event.id for event in scoped.values())
    ids = {e.id: (seq, e) for seq, e in scoped.items() if e.id and occurrences[e.id] == 1}
    starts = [(seq, e) for seq, e in scoped.items() if e.type == "run.goal.started"]
    goal = {}
    if starts:
        start, first = starts[-1]
        goal["start"] = _ref(start, first)
        for seq, e in scoped.items():
            if seq > start and e.type == "run.goal.completed":
                goal["end"] = _ref(seq, e)
                break

    revisions: dict[str, dict[str, dict]] = {}
    for seq, e in scoped.items():
        if e.type == "task.superseded" and e.origin == "kernel" and _task(e):
            ref = e.payload.get("superseded_by_task_map_ref")
            if isinstance(ref, str) and ref:
                revisions.setdefault(ref, {})[_task(e)] = _ref(seq, e)
    plans = []
    admitted = [(seq, e) for seq, e in rows if e.type == "task_map.admitted" and e.origin == "kernel"]
    references = Counter(str(e.payload.get("task_map_ref")) for _, e in admitted)
    for seq, e in admitted:
        ref = e.payload.get("task_map_ref")
        digest = e.payload.get("task_map_digest")
        tasks = e.payload.get("task_ids")
        if not (isinstance(ref, str) and ref and isinstance(digest, str) and len(digest) == 64
                and all(c in "0123456789abcdef" for c in digest.lower())
                and isinstance(tasks, list) and tasks and all(isinstance(t, str) and t for t in tasks)):
            continue
        links = {k: v for k, v in revisions.get(ref, {}).items() if v["seq"] <= seq and references[ref] == 1}
        if seq not in scoped and (not links or event_run_id(e, aliases=aliases)):
            continue
        plans.append({**_ref(seq, e), "tasks": list(dict.fromkeys(tasks)),
                      "replaces": links, "digest": digest})

    # A stage summary can also come from a sidecar. Link only an exact,
    # unambiguous observation, never a task nearest to its timestamp.
    by_stage = {s["id"]: s["last_ts"] for s in view["stages"]}
    candidates: dict[str, list[int]] = {}
    for seq, event in scoped.items():
        stage = event.payload.get("stage_id")
        if isinstance(stage, str) and event.ts and by_stage.get(stage) == event.ts:
            candidates.setdefault(stage, []).append(seq)
    for stage in view["stages"]:
        matches = candidates.get(stage["id"], [])
        if len(matches) == 1:
            seq = matches[0]
            event = scoped[seq]
            if event.id in ids:
                stage["observation"] = _ref(seq, event)

    refs: dict[int, dict] = {}
    for condition in view["run"]["promise"]["chain"]:
        seq = condition.get("seq")
        if seq in scoped:
            refs[seq] = _ref(seq, scoped[seq])
    for chain in view["subscriber_chains"]:
        for seq in (chain["seq"], chain["result_seq"]):
            if seq in scoped:
                event = scoped[seq]
                refs[seq] = _ref(seq, event)
                cause = ids.get(event.causation_id)
                if cause and cause[0] < seq:
                    refs[seq]["cause"] = _ref(*cause)

    for task in timeline["tasks"]:
        for signal in task.get("signals", []):
            event = scoped.get(signal["seq"])
            if event and event.id in ids and event.type == signal["type"] and _task(event) == task["id"]:
                signal["id"] = event.id
                signal["trace_id"] = wire_trace_id(event_trace_id(event))[0]
        for attempt in task["attempts"]:
            terminal = attempt.get("terminal") or {}
            seq = terminal.get("seq")
            event = scoped.get(seq)
            if not event or occurrences[event.id] != 1 or _task(event) != task["id"]:
                continue
            if event.payload.get("attempt_id") != attempt.get("attempt_id") or event.type != terminal.get("type"):
                continue
            ref = _ref(seq, event)
            failure = event.payload.get("failure_class")
            if isinstance(failure, str) and failure.isidentifier() and len(failure) <= 80:
                ref["failure_class"] = failure
            source_id = event.payload.get("source_event_id") or event.causation_id
            source = ids.get(source_id) if isinstance(source_id, str) else None
            if source and source[0] < seq and _task(source[1]) == task["id"]:
                ref["cause"] = _ref(*source)
            refs[seq] = ref
    timeline["evidence"] = {"refs": refs, "plans": plans, "goal": goal}
