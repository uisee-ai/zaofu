"""Validate and persist canonical Task inputs for Workflow intake."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_request_acceptance import (
    TaskWorkflowInputCoverageError,
    assert_task_workflow_input_coverage,
    task_workflow_input_contract_digest,
    task_workflow_input_contract_text,
)


@dataclass(frozen=True)
class MaterializedTaskInput:
    source_refs: dict[str, str]
    contract_ref: str
    contract_digest: str


def _main_prd_markdown(state_dir: Path, ref: str, digest: str) -> str:
    document = hydrate_sidecar_ref(
        state_dir, {"ref": ref, "sha256": digest.removeprefix("sha256:"), "content_type": "application/json"},
        purpose="workflow-main-agent-prd-reader", actor="workflow-intake",
    ).payload
    if not isinstance(document, dict) or document.get("schema_version") != "main-bot-prd.v1":
        raise TaskWorkflowInputCoverageError("Main Agent PRD document is invalid")
    body = document.get("body")
    markdown = body.get("markdown") if isinstance(body, dict) else None
    if not isinstance(markdown, str) or not markdown.strip():
        raise TaskWorkflowInputCoverageError("Main Agent PRD Markdown is unavailable")
    return markdown


def materialize_prd_reader_source(
    *, state_dir: Path, workflow_dir: Path, input_contract: Mapping[str, Any],
    config: Any, origin: dict[str, Any], source_ref: str, refs: dict[str, str],
) -> str:
    """Resolve inline Main Agent PRDs from the approval, never from the caller's file path."""
    from zf.core.events.factory import event_log_from_project
    from zf.core.task.store import TaskStore
    from zf.runtime.prd_review import APPROVED
    from zf.runtime.task_workflow_plans import task_workflow_binding_digest

    ref = str(input_contract.get("source_ref") or "")
    if ref.startswith(("webchat:", "task:")):
        from zf.runtime.issue_handoff import issue_reader

        task = TaskStore(state_dir / "kanban.json").get(str(input_contract.get("task_id") or ""))
        if task and (task.contract.handoff_snapshot_ref or task.contract.fix_of):
            if (source_ref != ref or task.contract.source_ref != ref
                    or task_workflow_binding_digest(task) != input_contract.get("task_contract_digest")):
                raise TaskWorkflowInputCoverageError("IssueFlow source changed")
            path = workflow_dir / "issue-handoff.md"
            atomic_write_text(path, issue_reader(state_dir, task))
            return str(path)
    if not ref.startswith("artifacts/main-bot-prd/"):
        return materialize_channel_prd_reader_source(
            state_dir=state_dir, workflow_dir=workflow_dir, input_contract=input_contract,
        )
    task_id = str(input_contract.get("task_id") or "")
    task = TaskStore(state_dir / "kanban.json").get(task_id)
    approval = next((e.payload for e in reversed(event_log_from_project(state_dir, config=config).read_all())
                     if e.type == APPROVED and e.origin in {"", "kernel"} and e.task_id == task_id), None)
    if (not task or not approval or source_ref != ref or approval.get("source_path")
            or approval.get("artifact_ref") != ref or not approval.get("artifact_digest")
            or task.contract.source_ref != ref or task.contract.product_contract_ref != ref
            or task_workflow_binding_digest(task) != input_contract.get("task_contract_digest")
            or (origin.get("surface") == "kanban_agent" and (
                approval["project_id"] != origin["project_id"] or approval["thread_id"] != origin["thread_key"]
                or approval["conversation_id"] != origin["conversation_id"]))):
        raise TaskWorkflowInputCoverageError("Main Agent PRD does not match the approved task and origin")
    digest = approval["artifact_digest"]
    markdown = _main_prd_markdown(state_dir, ref, digest)
    path = workflow_dir / "main-agent-prd-source.md"
    atomic_write_text(path, markdown)
    refs["main_agent_prd_digest"] = digest
    return str(path)


def verify_main_prd_reader(state_dir: Path, request: dict[str, Any], task: Any) -> None:
    ref = str(task.contract.source_ref or "")
    if not ref.startswith("artifacts/main-bot-prd/"):
        return
    from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest

    manifest = hydrate_request_workflow_input_manifest(state_dir, request)
    refs = manifest.get("source_refs") or {}
    digest = str(refs.get("main_agent_prd_digest") or "")
    reader = Path(str(manifest["workflow_dir"])) / "main-agent-prd-source.md"
    if (not digest or refs.get("task_source_ref") != ref or str(reader) != manifest.get("source_ref")
            or reader.is_symlink() or reader.read_bytes() != _main_prd_markdown(state_dir, ref, digest).encode()):
        raise TaskWorkflowInputCoverageError("Prepared Main Agent PRD was modified. Prepare it again.")


def materialize_channel_prd_reader_source(
    *, state_dir: Path, workflow_dir: Path, input_contract: Mapping[str, Any],
) -> str:
    """Expose the verified canonical PRD body as a project-local reader target."""
    evidence = input_contract.get("evidence_contract")
    if not isinstance(evidence, Mapping) or not str(evidence.get("channel_id") or ""):
        return ""
    ref = str(input_contract.get("source_ref") or "")
    digest = str(evidence.get("channel_prd_digest") or evidence.get("source_digest") or "")
    if not ref or not digest:
        raise ValueError("Channel PRD reader source requires canonical ref and digest")
    document = hydrate_sidecar_ref(
        state_dir, {"ref": ref, "sha256": digest, "content_type": "application/json"},
        purpose="workflow-channel-prd-reader", actor="workflow-intake",
    ).payload
    body = document.get("body") if isinstance(document, dict) else {}
    markdown = body.get("markdown") if isinstance(body, dict) else ""
    if not isinstance(markdown, str) or not markdown.strip():
        raise ValueError("canonical Channel PRD Markdown is unavailable")
    path = workflow_dir / "channel-prd-source.md"
    atomic_write_text(path, markdown.rstrip() + "\n")
    return str(path)


def materialize_task_workflow_input(
    *,
    workflow_dir: Path,
    project_root: Path,
    source_ref: str,
    source_refs: Mapping[str, str],
    artifact_refs: Sequence[Any],
    acceptance: Sequence[str],
    constraints: Sequence[str],
    scope: Sequence[str],
    binding: Mapping[str, Any],
    input_contract: Mapping[str, Any],
) -> MaterializedTaskInput:
    normalized_source_refs = dict(source_refs)
    if binding or input_contract:
        assert_task_workflow_input_coverage(
            binding=binding,
            input_contract=input_contract,
            source_ref=source_ref,
            source_refs=normalized_source_refs,
            artifact_refs=list(artifact_refs),
            acceptance=list(acceptance),
            constraints=list(constraints),
            scope=list(scope),
            project_root=project_root,
        )
    if not input_contract:
        return MaterializedTaskInput(normalized_source_refs, "", "")

    contract_path = workflow_dir / "task-input-contract.json"
    contract_digest = task_workflow_input_contract_digest(input_contract)
    atomic_write_text(
        contract_path,
        task_workflow_input_contract_text(input_contract),
    )
    normalized_source_refs.update({
        "task_input_contract_ref": str(contract_path),
        "task_input_contract_digest": contract_digest,
    })
    return MaterializedTaskInput(
        normalized_source_refs,
        str(contract_path),
        contract_digest,
    )


def dedupe_artifact_refs(values: Sequence[Any]) -> list[Any]:
    out: list[Any] = []
    identities: set[str] = set()
    for value in values:
        normalized = (
            dict(value)
            if isinstance(value, Mapping)
            else str(value or "").strip()
        )
        if normalized in ("", {}):
            continue
        identity = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if identity in identities:
            continue
        identities.add(identity)
        out.append(normalized)
    return out


__all__ = [
    "MaterializedTaskInput",
    "dedupe_artifact_refs",
    "materialize_task_workflow_input",
]
