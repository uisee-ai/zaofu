"""Project the execution canvas from the same bound tasks, operations and claims as the full workbench."""

from __future__ import annotations

import re
from typing import Any

from zf.runtime.sdlc_graph_timeline import STUDIO_ATTEMPT_EVENTS


_HIDDEN = re.compile(r"heartbeat|observed|worker\.state|shadow|\.sent|\.delivery_claimed")

_OPERATION_KEYS = (
    "operation_id", "workflow_run_id", "task_id", "task_pipeline_stage", "parent_stage_id",
    "compiled_stage_id", "role_instance", "started_at", "finished_at", "semantic_verdict",
    "started_event_id", "last_event_id", "reason",
)


def _pick(row: Any, keys: tuple[str, ...]) -> dict:
    if not isinstance(row, dict):
        return {}
    return {key: row[key] for key in keys if key in row}


def _task(data: dict) -> dict:
    planned = data.get("planned") or {}
    revisions = ("supersedes_task_ids",)
    return {
        **_pick(data, ("task_id", "blocked_by")),
        "actual": _pick(data.get("actual"), ("title", "status", "started_at", "completed_at")),
        "planned": {**_pick(planned, revisions), "payload": _pick(planned.get("payload"), revisions)},
    }


def studio_graph(scope: dict, nodes: dict, edges: dict, timeline: list[dict], versions: list[dict]) -> dict:
    """Keep visible task evidence and operation boundaries. Raw payloads stay behind their event reader."""
    cards = {}
    references = {row["event_id"] for row in versions}
    for key, node in nodes.items():
        data = node["data"]
        if node["kind"] == "task":
            fields = _task(data)
        elif node["kind"] == "operation":
            fields = _pick(data, _OPERATION_KEYS)
            fields["agent_binding"] = _pick(data.get("agent_binding"), ("backend", "model"))
            references.update((data.get("started_event_id"), data.get("last_event_id")))
        elif node["kind"] == "claim":
            fields = {}
        else:
            continue
        cards[key] = {**node, "data": fields}
    links = [edge for edge in edges.values() if edge["relation"] in {"depends_on", "implemented_by"}
             and edge["source"] in cards and edge["target"] in cards]
    # Preserve the original cursor even when the first event belongs to the run.
    # Link the dead letter from the original failure so Studio counts one terminal.
    headers = [row for i, row in enumerate(timeline)
               if not row.get("supplements_failure")
               if not i or row["id"] in references or row["type"] == "task_map.admitted"
               or (row["task_id"] and not _HIDDEN.search(row["type"]))
               or row["type"] in STUDIO_ATTEMPT_EVENTS]
    return {
        "schema_version": "sdlc-workbench-studio.v1", "scope": scope, "nodes": list(cards.values()),
        "edges": links, "timeline": headers, "diagnostics": [], "plans": [], "capabilities": {},
        "versions": [_pick(row, ("ref", "digest", "seq", "event_id", "admitted")) for row in versions],
    }
