"""Workflow run recipe version pinning & atomic recipe update store (Design 219 §3.2).

Guarantees two invariants:
1. Updating a project workflow recipe validates atomically and rolls back on
   invalid schema/content, keeping the previous valid version intact.
2. In-flight ``WorkflowRun`` instances and follow-ups launched against them
   stay pinned to the immutable recipe snapshot captured at start time
   (``<state_dir>/workflow-runs/<run_id>/recipe.pin.json``).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from zf.core.state.atomic_io import atomic_write_text

RECIPE_PIN_SCHEMA = "workflow-recipe-pin.v1"


def _canonical_digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _pin_path(state_dir: Path, workflow_run_id: str) -> Path:
    safe_id = "".join(c if c.isalnum() or c in "-_." else "_" for c in str(workflow_run_id))
    return Path(state_dir) / "workflow-runs" / safe_id / "recipe.pin.json"


def pin_workflow_run_recipe(
    state_dir: Path,
    *,
    workflow_run_id: str,
    workflow_name: str,
    recipe_version: str,
    recipe_payload: dict[str, Any],
    source_path: str = "",
) -> dict[str, Any]:
    """Persist an immutable recipe version pin for ``workflow_run_id``.

    Idempotent: if the run already has a pin, returns the existing pin without
    mutating it so in-flight runs never drift when newer recipes land.
    """
    path = _pin_path(state_dir, workflow_run_id)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    record = {
        "schema_version": RECIPE_PIN_SCHEMA,
        "workflow_run_id": workflow_run_id,
        "workflow_name": workflow_name,
        "recipe_version": recipe_version,
        "recipe_digest": _canonical_digest(recipe_payload),
        "source_path": source_path,
        "pinned_at": datetime.now(timezone.utc).isoformat(),
        "recipe": dict(recipe_payload),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def load_pinned_recipe(state_dir: Path, workflow_run_id: str) -> dict[str, Any] | None:
    """Load the pinned recipe snapshot for an in-flight or historical run."""
    path = _pin_path(state_dir, workflow_run_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def verified_recipe_pin(state_dir: Path, run_id: str) -> dict[str, Any] | None:
    """Distinguish legacy runs without a pin from corrupt or aliased pins."""
    if not run_id:
        return None
    if run_id in {".", ".."}:
        raise ValueError("Invalid run ID")
    if not _pin_path(state_dir, run_id).exists():
        return None
    pin = load_pinned_recipe(state_dir, run_id)
    if (not pin or pin.get("workflow_run_id") != run_id or pin.get("schema_version") != RECIPE_PIN_SCHEMA
            or not isinstance(pin.get("recipe"), dict) or not pin["recipe"] or not pin.get("recipe_version")
            or _canonical_digest(pin["recipe"]) != pin.get("recipe_digest")):
        raise ValueError("Invalid workflow recipe pin")
    return pin


def validate_and_apply_recipe_update(
    recipe_path: Path,
    candidate_recipe: dict[str, Any],
) -> dict[str, Any]:
    """Atomically validate and write a workflow recipe, preserving prior valid file on failure."""
    if not isinstance(candidate_recipe, dict):
        raise ValueError("workflow recipe must be a JSON object")
    name = str(candidate_recipe.get("name") or "").strip()
    version = str(candidate_recipe.get("version") or "").strip()
    stages = candidate_recipe.get("stages")
    if not name or not version:
        raise ValueError("workflow recipe requires non-empty 'name' and 'version'")
    if not isinstance(stages, list) or not stages:
        raise ValueError("workflow recipe requires a non-empty 'stages' list")
    for idx, stage in enumerate(stages):
        if not isinstance(stage, dict) or not str(stage.get("id") or "").strip():
            raise ValueError(f"workflow recipe stage[{idx}] requires non-empty 'id'")

    previous_digest = ""
    if recipe_path.exists():
        try:
            previous_digest = _canonical_digest(json.loads(recipe_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            previous_digest = ""

    recipe_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(recipe_path, json.dumps(candidate_recipe, ensure_ascii=False, indent=2) + "\n")
    return {
        "ok": True,
        "name": name,
        "version": version,
        "digest": _canonical_digest(candidate_recipe),
        "previous_digest": previous_digest,
        "path": str(recipe_path),
    }


__all__ = [
    "RECIPE_PIN_SCHEMA",
    "load_pinned_recipe",
    "pin_workflow_run_recipe",
    "validate_and_apply_recipe_update",
]
