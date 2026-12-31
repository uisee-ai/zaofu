"""Read current task cards without waiting for a complete run evidence projection."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from zf.core.config.project_context import ProjectContext
from zf.core.security.redaction import redact_obj
from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.call_result_envelope import canonical_json_sha256
from zf.runtime.plan_artifact_package import validate_plan_artifact_package_shape
from zf.runtime.plan_output_lineage import package_task_map
from zf.runtime.run_contract import load_run_contract_snapshot
from zf.runtime.sidecar_refs import hydrate_sidecar_ref, sidecar_path
from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
from zf.runtime.workflow_proposal import load_workflow_proposal
from zf.runtime.workflow_requests import load_workflow_request, workflow_request_path
from zf.web.projections.source_cache import fingerprint, task_paths


def _sources(state: Path, request_id: str) -> str:
    archive = state / "kanban" / "archive"
    paths = [*task_paths(state), archive, *archive.glob("*.json"),
             workflow_request_path(state, request_id)]
    # Every component below state is a fixed directory or a direct child.
    if any(path.is_symlink() for path in [state / "workflow-requests", *paths]):
        raise ValueError("Invalid canvas source")
    return fingerprint(state, paths, include_events=False)


def _task_map(context: ProjectContext, request: dict, refs: dict, contracts: dict) -> tuple[dict, dict]:
    state = context.state_dir
    digest = refs["plan_artifact_package_digest"]
    package = hydrate_sidecar_ref(state, {"ref": refs["plan_artifact_package_ref"], "sha256": digest}).payload
    validate_plan_artifact_package_shape(package)
    if (not digest or package["workflow_run_id"] != request["run_id"]
            or package.get("request_id", request["request_id"]) != request["request_id"]
            or package["task_map_generation"] != refs["task_map_generation"]):
        raise ValueError("Unbound task map")
    identity = package["run_contract_ref"], package["run_contract_sha256"]
    if identity not in contracts:
        contracts[identity] = load_run_contract_snapshot(state, {"ref": identity[0], "sha256": identity[1]})
    snapshot = contracts[identity]
    if (snapshot["contract_digest"] != package["run_contract_digest"]
            or snapshot["contract"]["workflow"]["proposal_digest"] != request["proposal_digest"]):
        raise ValueError("Unbound run contract")
    port = next((p for p in [*package["produced"], *package["inherited"]]
                 if p["logical_name"] == "task_map"), None)
    ref = refs["task_map_ref"]
    if not port or not port.get("sha256"):
        raise ValueError("Missing bound task map")
    bound = package_task_map(state, package)
    if ref != port["ref"]:
        # Only the verified port supplies task rows. A fanout copy is valid
        # when it has the same canonical content, even if formatted differently.
        path = sidecar_path(state, ref)
        parts = path.relative_to(state.resolve()).parts
        if (len(parts) != 4 or parts[:2] != ("artifacts", "fanouts")
                or parts[-1] != "task_map.json" or not path.is_file()):
            raise ValueError("Invalid fanout task map")
        limit = 8 * 1024 * 1024
        with path.open("rb") as stream:
            body = stream.read(limit + 1)
        if len(body) > limit or canonical_json_sha256(json.loads(body.decode())) != canonical_json_sha256(bound):
            raise ValueError("Fanout task map mismatch")
    rows = bound["tasks"]
    if not isinstance(rows, list):
        raise ValueError("Invalid task map")
    by_id = {row["task_id"]: row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError("Ambiguous task map")
    return package, by_id


def _revisions(context: ProjectContext, request: dict, tasks: dict[str, Task]) -> dict:
    # A retained task may still point to a previous immutable plan. Follow the
    # package chain so superseded plans cannot reintroduce obsolete edges.
    plans = {}
    contracts = {}
    previous = {}
    owned = {}
    for task in tasks.values():
        evidence = task.contract.evidence_contract
        refs = evidence["source_refs"]
        digest = refs["plan_artifact_package_digest"]
        binding = (refs["plan_artifact_package_ref"], refs["task_map_ref"], refs["task_map_generation"])
        if digest not in plans:
            package, rows = _task_map(context, request, refs, contracts)
            plans[digest] = (binding, rows)
            previous[digest] = package.get("supersedes_package_digest")
        bound, rows = plans[digest]
        if (bound != binding or task.id not in rows
                or evidence.get("workflow_run_id", request["run_id"]) != request["run_id"]):
            raise ValueError("Unbound plan task")
        owned[task.id] = rows[task.id]
    head, = set(plans).difference(previous.values())
    cursor = head
    while cursor in previous:
        cursor = previous.pop(cursor)
    if previous or cursor in plans:
        raise ValueError("Disconnected plan history")
    return {key: owned[key] for key in plans[head][1] if key in owned}


def _links(keys: list, tasks: dict[str, Task], current: str) -> list[str]:
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        raise ValueError("Invalid task references")
    return list(dict.fromkeys(key for key in keys if key in tasks and key != current))


def _bound_tasks(state: Path, request: dict) -> tuple[str, dict[str, Task]]:
    root = request.get("task_id")
    if request.get("workflow_input_manifest_ref"):
        manifest = hydrate_request_workflow_input_manifest(state, request)
        binding = manifest["task_input_binding"]
        if (not binding["task_contract_digest"] or manifest["project_id"] != request["project_id"]
                or manifest["request_revision"] != request["revision"]
                or (root and root != binding["task_id"])):
            raise ValueError("Unbound root input")
        root = binding["task_id"]
    run, request_id, revision = request["run_id"], request["request_id"], request["revision"]
    store = TaskStore(state / "kanban.json")
    # TaskStore.get may rebuild the terminal index. Keep this read pure, prefer
    # reopened active records and defer ambiguous archives to the full graph.
    records = store.list_all_with_archive()
    counts = Counter(t.id for t in records)
    tasks = {t.id: t for t in records if t.id == root or t.execution_binding.workflow_run_id == run}
    duplicates = {key for key in tasks if counts[key] > 1}
    if duplicates:
        active = {t.id: t for t in store.list_all() if t.id in duplicates}
        if active.keys() != duplicates:
            raise ValueError("Ambiguous archived task")
        tasks.update(active)
    parent = tasks.pop(root).execution_binding
    if (not root or parent.request_id != request_id or parent.request_revision != revision
            or parent.workflow_run_id not in ("", run)):
        raise ValueError("Unbound root task")
    for task in tasks.values():
        binding = task.execution_binding
        if (not task.id or binding.workflow_run_id != run or binding.request_id not in ("", request_id)
                or binding.request_revision not in (0, revision)):
            raise ValueError("Unbound child task")
    return root, tasks


def read_task_canvas(context: ProjectContext, project_id: str, request_id: str, *,
                     default_project_id: str = "") -> dict | None:
    """Return only current task state. A missing or unstable binding requires the full graph."""
    state = context.state_dir
    try:
        before = _sources(state, request_id)
        request = load_workflow_request(state, request_id)
        run = request.get("run_id")
        revision = request.get("revision")
        digest = request.get("proposal_digest")
        bound = request.get("project_id")
        if bound != project_id and not (bound == "default" and project_id == default_project_id):
            return None
        if (not project_id or not request_id or not isinstance(run, str) or not run.strip() or not digest
                or request.get("request_id") != request_id
                or request.get("status") not in {"submitted", "running"} or request.get("confirmed") is not True
                or type(revision) is not int or revision < 1 or request.get("proposal_revision") != revision):
            return None
        proposal = load_workflow_proposal(state, request["proposal_ref"])
        if (proposal["request_id"] != request_id or proposal["request_revision"] != revision
                or proposal["proposal_digest"] != digest
                or Path(proposal["project_identity"]["root"]).resolve() != context.project_root.resolve()):
            return None
        root, tasks = _bound_tasks(state, request)
        if not tasks:
            return None
        plan = _revisions(context, request, tasks)
        cards = []
        for key, task in tasks.items():
            row = plan.get(key, {})
            revisions = row.get("supersedes_task_ids", []) + row.get("payload", {}).get("supersedes_task_ids", [])
            if (not all(isinstance(field, str) for field in (key, task.title, task.status))
                    or any(value is not None and not isinstance(value, str)
                           for value in (task.started_at, task.completed_at))):
                return None
            cards.append({
                "id": key, "title": task.title, "status": task.status,
                "started_at": task.started_at, "completed_at": task.completed_at,
                "blocked_by": _links(task.blocked_by, tasks, key),
                "supersedes_task_ids": _links(revisions, tasks, key),
            })
        if before != _sources(state, request_id):
            return None
        return redact_obj({"schema_version": "workflow-task-canvas.v1", "project_id": project_id,
                           "request_id": request_id, "run_id": run, "revision": revision,
                           "proposal_digest": digest, "root_task_id": root, "tasks": cards})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
