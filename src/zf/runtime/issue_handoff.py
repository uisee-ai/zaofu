"""Validate immutable workbench inputs before preparing a reviewable IssueFlow."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.runtime.workflow_run_store import verified_recipe_pin


def _read(state: Path, ref: str, digest: str) -> bytes:
    path = state.resolve() / ref
    if path.resolve() != path or not path.is_file() or not path.is_relative_to(state.resolve()):
        raise ValueError("Missing or unsafe handoff artifact")
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        raise ValueError("Handoff artifact digest mismatch")
    return body


def verify_issue_input(state: Path, task: Task) -> tuple[dict, bytes]:
    contract = task.contract
    if contract.fix_of:
        parent = TaskStore(state / "kanban.json").get(contract.fix_of)
        evidence = contract.evidence_contract
        if (not parent or parent.status != "done"
                or evidence.get("fix_of_run_id", parent.execution_binding.workflow_run_id)
                != parent.execution_binding.workflow_run_id
                or ("fix_of_commit" in evidence and evidence["fix_of_commit"]
                    != (parent.evidence.commit if parent.evidence else ""))):
            raise ValueError("The original delivery changed")
        return {}, b""
    ref = contract.handoff_snapshot_ref
    digest = contract.handoff_context_digest
    key = ref.removeprefix("refs/zf/l1-handoff/")
    artifact = f"artifacts/l1-handoff/{digest}.json"
    if (not ref.startswith("refs/zf/l1-handoff/") or not re.fullmatch(r"[a-f0-9]{16}-[a-f0-9]{32}", key)
            or not re.fullmatch(r"[a-f0-9]{64}", digest) or contract.handoff_artifacts != [artifact]):
        raise ValueError("Invalid handoff context")
    data = json.loads(_read(state, artifact, digest))
    expected = {
        "task_id": task.id, "source_key": contract.source_key, "source_ref": contract.source_ref,
        "affected_files": contract.affected_files, "handoff_snapshot_ref": ref,
    }
    if task.execution_binding.owner == "IssueFlow":
        expected["workflow_run_id"] = task.execution_binding.workflow_run_id
    if not isinstance(data, dict) or any(data.get(k) != value for k, value in expected.items()):
        raise ValueError("Handoff scope no longer matches this task")
    if not data.get("patch_ref") and not contract.affected_files and not data.get("patch_sha256"):
        return data, b""
    patch = f"handoffs/l1-patches/{key}.patch"
    if data.get("patch_ref") != patch or not data.get("patch_sha256"):
        raise ValueError("Invalid handoff patch")
    return data, _read(state, patch, data["patch_sha256"])


def issue_preparation(service: Any, payload: dict) -> dict:
    """The receiver may request review. It cannot replace the source or approve a run."""
    from zf.runtime.workflow_git_readiness import git_read
    from zf.runtime.workflow_prepare import task_preparation_payload

    task_id = str(payload.get("task_id") or "")
    if set(payload) - {"task_id", "prepare_issue_flow", "project_id", "retry_failed", "actor"}:
        raise ValueError("IssueFlow preparation takes only a task ID")
    task = TaskStore(service.state_dir / "kanban.json").get(task_id)
    if (not task or task.status != "ready" or task.execution_binding.owner != "IssueFlow"
            or task.contract.source_mode not in {"bugfix", "feat"}):
        raise ValueError("Select a ready IssueFlow handoff or follow-up")
    pin = verified_recipe_pin(service.state_dir, task.execution_binding.workflow_run_id)
    if not pin or pin.get("workflow_name") != "IssueFlow":
        raise ValueError("Missing IssueFlow recipe")
    try:
        context, patch = verify_issue_input(service.state_dir, task)
    except OSError as exc:
        raise ValueError("Unable to read the approved handoff") from exc
    if context:
        base = git_read(service.project_root, "rev-parse", "--verify", task.contract.handoff_snapshot_ref)
        if base.returncode or base.stdout.strip() != context["base_commit"]:
            raise ValueError("Handoff baseline changed")
    from zf.core.workflow.flow_metadata import flow_metadata_for

    metadata = flow_metadata_for(service.config, "issue")
    pipeline = metadata.get("task_pipeline") or {}
    light = metadata.get("topology") == "light"
    if metadata.get("flow_kind") != "issue" or not (light or pipeline.get("mode") == "blocking"):
        raise ValueError("issue_delivery_route_required")
    # Only a synthetic single slice has an unambiguous writer for a dirty patch.
    if patch and not light:
        raise ValueError("issue_patch_requires_pinned_light_writer")
    from zf.runtime.task_pipeline_reconciler import task_pipeline_any_blocking
    from zf.runtime.workflow_frontier_owner import normal_frontier_owner

    if normal_frontier_owner(service.config) == "wrc" and not task_pipeline_any_blocking(service.config):
        raise ValueError("wrc_requires_blocking_task_pipeline")
    # A patch cannot be restored into the main checkout. Reject it before
    # spending a synthesis call or starting an unfulfillable writer dispatch.
    workdirs = service.config.runtime.workdirs
    if patch and (not workdirs.enabled or workdirs.mode != "worktree"):
        raise ValueError("issue_patch_worktree_required")
    profile = service.config.workflow.orchestration.oa_profile
    oa = next((role for role in service.config.roles if (role.instance_id or role.name) == profile), None)
    backend = oa.backend if oa else service.config.runtime.run_manager.backend
    if not backend:
        raise ValueError("Configure a Workflow preparation provider")
    return task_preparation_payload(service.state_dir, {
        "task_id": task_id, "kind": "issue", "prepare_workflow": True,
        "synthesis_backend": backend, "retry_failed": payload.get("retry_failed") is True,
    })


def issue_reader(state: Path, task: Task) -> str:
    """Give the reader a real, reproducible input while retaining the source identity."""
    context, _ = verify_issue_input(state, task)
    lines = [f"# {task.title}", "", f"Source: {task.contract.source_ref}", f"Task: {task.id}",
             f"Kind: {task.contract.source_mode}"]
    if context:
        lines.extend([f"Base: {context['base_commit']}", f"Context: {task.contract.handoff_context_digest}",
                      "", "## Handoff files", *[f"- {path}" for path in task.contract.affected_files]])
    else:
        evidence = task.contract.evidence_contract
        lines.extend([f"Original run: {evidence.get('fix_of_run_id', '')}",
                      f"Original commit: {evidence.get('fix_of_commit', '')}"])
    return "\n".join(lines) + "\n"


def restore_writer_handoff(state: Path, checkout: str, item: dict) -> None:
    """Restore only a submitted light slice into its clean, kernel-owned writer checkout."""
    import subprocess

    from zf.runtime.light_flow import LIGHT_TASK_SUFFIX
    from zf.runtime.workflow_git_readiness import git_environment, git_read
    from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
    from zf.runtime.workflow_prepare import prepared_task_error
    from zf.runtime.workflow_requests import load_workflow_request

    # Admission flattens source_refs for the prompt. Only the original map
    # retains structured identifiers suitable for binding the approved input.
    refs = (item.get("raw_task") or {}).get("source_refs")
    if not isinstance(refs, dict) or not refs.get("issue_handoff_task"):
        return
    request_id = refs["issue_handoff_request"]
    request = load_workflow_request(state, request_id)
    if (not request or request.get("kind") != "issue" or request.get("status") not in {"submitted", "running"}
            or request.get("run_id") != request_id
            or item["task_id"] != f"{request_id.upper()}-{LIGHT_TASK_SUFFIX}"):
        raise ValueError("Missing IssueFlow run identity")
    manifest = hydrate_request_workflow_input_manifest(state, request)
    binding = manifest.get("task_input_binding") or {}
    if (binding.get("task_id") != refs["issue_handoff_task"]
            or binding.get("task_contract_digest") != refs.get("task_contract_digest")
            or prepared_task_error(state, request)):
        raise ValueError("IssueFlow handoff is not bound to this request")
    task = TaskStore(state / "kanban.json").get(binding["task_id"])
    if not task or not task.contract.handoff_snapshot_ref:
        raise ValueError("IssueFlow handoff task missing")
    context, patch = verify_issue_input(state, task)
    if not patch:
        return
    root = Path(checkout).resolve()
    head = git_read(root, "rev-parse", "--verify", "HEAD")
    baseline = git_read(root, "rev-parse", "--verify", task.contract.handoff_snapshot_ref)
    if (not root.is_relative_to(state.resolve()) or not (root / ".git").is_file()
            or head.returncode or baseline.returncode
            or head.stdout.strip() != context["base_commit"] or baseline.stdout.strip() != context["base_commit"]):
        raise ValueError("IssueFlow writer must use an isolated checkout at the handoff baseline")
    status = git_read(root, "status", "--porcelain", "--untracked-files=all")
    if status.returncode or status.stdout:
        raise ValueError("IssueFlow writer checkout contains other edits")
    result = subprocess.run(["git", "-C", str(root), "apply", "--binary", "--whitespace=nowarn", "-"],
                            input=patch, capture_output=True, timeout=30, env=git_environment())
    if result.returncode:
        raise ValueError("IssueFlow patch does not apply to the writer checkout")


def matches_issue_receiver(state: Path, owner: str, payload: dict) -> bool:
    """Permit only the pinned review to proceed to the normal submission gates."""
    from zf.runtime.workflow_requests import load_workflow_request
    from zf.runtime.workflow_task_binding import project_request_task_id

    request_id = str(payload.get("request_id") or "")
    if not request_id or not payload.get("proposal_digest") or payload.get("task_id") not in (None, "", owner):
        return False
    try:
        request = load_workflow_request(state, request_id)
        return bool(request and request.get("kind") == payload.get("kind") == "issue"
                    and request.get("proposal_digest") == payload["proposal_digest"]
                    and request.get("proposal_ref") == payload.get("proposal_ref")
                    and project_request_task_id(state, request) == owner)
    except (OSError, ValueError):
        return False
