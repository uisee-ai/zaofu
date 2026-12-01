"""Rebind an approved OA PRD draft to a new isolated preview for a paired experiment."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from uuid import uuid4

from zf.cli.flow import build_flow_intake, build_flow_submit_preview
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.workflow_program_proposal import review_program
from zf.runtime.workflow_program_run_binding import admitted_program_sources
from zf.runtime.workflow_requests import (
    hydrate_workflow_requirement,
    load_workflow_request,
    revise_workflow_request,
)
from zf.runtime.workflow_synthesis import run_workflow_synthesis
from zf.runtime.workflow_synthesis_recovery import read_synthesis_candidate


def prepare(original, approved_id, destination, baseline, arm):
    cfg = load_config(original / "zf.yaml")
    origin_state = original / cfg.project.state_dir
    root = admitted_program_sources(
        EventLog(origin_state / "events.jsonl").read_all()
    ).get(approved_id)
    request = load_workflow_request(origin_state, approved_id)
    if not root or request.get("kind") != "prd":
        raise ValueError(
            "The original PRD must have a Run with a kernel-approved source"
        )
    program = review_program(origin_state, request)
    if root.payload.get("software_program_ref") != program["reference"]:
        raise ValueError(
            "The current request no longer matches the originally approved program"
        )
    requirement = hydrate_workflow_requirement(origin_state, request)
    if requirement.get("clarification_answers") or requirement.get(
        "task_input_binding"
    ):
        raise ValueError(
            "This paired fixture expects a self-contained document without additional intake bindings"
        )
    relative = (
        Path(requirement["source_ref"]).resolve(strict=True).relative_to(original)
    )
    if (
        destination.exists()
        or Path(tempfile.gettempdir()).resolve() not in destination.parents
        or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", baseline)
    ):
        raise ValueError("Use a new temporary project and a full initial commit")
    subprocess.run(
        [
            "git",
            "clone",
            "--local",
            "--no-hardlinks",
            "--no-checkout",
            "-q",
            "--",
            str(original),
            str(destination),
        ],
        check=True,
    )
    subprocess.run(
        [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-C",
            str(destination),
            "checkout",
            "-q",
            "-b",
            "evaluation-" + arm,
            baseline,
        ],
        check=True,
    )
    source = (destination / relative).resolve(strict=True)
    if (
        not source.is_relative_to(destination)
        or not source.is_file()
        or source.read_bytes() != (original / relative).read_bytes()
    ):
        raise ValueError(
            "The baseline document differs from the approved experiment input"
        )
    config = load_config(destination / "zf.yaml")
    state = (destination / config.project.state_dir).resolve()
    if state == destination or not state.is_relative_to(destination) or state.exists():
        raise ValueError(
            "The paired preview requires a fresh project-local state directory"
        )
    state.mkdir(parents=True)
    os.chdir(destination)
    writer = EventWriter(EventLog(state / "events.jsonl"))
    rid = "qualification-prd-" + uuid4().hex[:14]
    intake = build_flow_intake(
        kind="prd",
        source_ref=str(source),
        target_root=".",
        objective=requirement["objective"],
        source="cli",
        backend="codex",
        scope=tuple(requirement.get("scope", [])),
        constraints=tuple(requirement.get("constraints", [])),
        acceptance=tuple(requirement.get("acceptance", [])),
        project_id=destination.name,
        request_id=rid,
        project_root=destination,
        output=destination / "docs" / "intake.md",
    )
    current = revise_workflow_request(
        state,
        Path(intake["workflow_input_manifest_ref"]),
        actor="qualification-owner",
        confirm=True,
        writer=writer,
    )
    candidate = read_synthesis_candidate(
        origin_state, request["synthesis_ref"], request
    )
    candidate.update(
        request_id=rid,
        request_revision=current["revision"],
        requirement_ref=current["requirement_spec_ref"],
        requirement_digest=current["requirement_spec_digest"],
    )

    class OfflineAuthor:
        def run_turn(self, **kwargs):
            raise RuntimeError(
                "A paired preview must reuse its admitted source without provider calls"
            )

    result = run_workflow_synthesis(
        state_dir=state,
        writer=writer,
        project_root=destination,
        config=config,
        request_id=rid,
        actor="qualification-owner",
        candidate_result=candidate,
        agent=OfflineAuthor(),
        operation_context={
            "author_program": True,
            "allow_program_revision": arm == "revisable",
        },
    )
    preview = build_flow_submit_preview(
        config_path=destination / "zf.yaml",
        intake_path=Path(intake["intake_ref"]),
        flow_kind="prd",
        allow_missing_env=True,
        synthesis_result_ref=result.result_ref,
    )
    frozen = review_program(state, load_workflow_request(state, rid))
    if (
        preview["proposal"]["approval_status"] != "approvable"
        or frozen["ir"] != program["ir"]
        or frozen["controller_digest"] != program["controller_digest"]
        or frozen["completion_profile"] != program["completion_profile"]
        or bool(frozen.get("revision_policy")) != (arm == "revisable")
    ):
        raise ValueError(
            "Paired proposal failed its authority, source program or completion-contract comparison"
        )
    if any(
        e.type
        in {
            "workflow.invoke.requested",
            "run.admission.admitted",
            "task.dispatched",
            "fanout.child.dispatched",
        }
        for e in writer.event_log.read_all()
    ):
        raise RuntimeError("Dry qualification unexpectedly dispatched work")
    return {
        "case": "paired_prd_preview",
        "request_id": rid,
        "original_request_id": approved_id,
        "baseline_commit": baseline,
        "prd_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "compiled_sha256": frozen["ir"]["compiled_sha256"],
        "controller_digest": frozen["controller_digest"],
        "arm": arm,
        "revision_policy": frozen.get("revision_policy", {"revision_mode": "frozen"}),
        "approval_status": preview["proposal"]["approval_status"],
        "proposal_ref": preview["proposal_ref"],
        "provider_turns": 0,
        "admitted_runs": 0,
        "business_dispatches": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--request", required=True)
    parser.add_argument("--destination", required=True, type=Path)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--arm", choices=("frozen", "revisable"), required=True)
    p = parser.parse_args()
    print(
        json.dumps(
            prepare(
                p.original.resolve(strict=True),
                p.request,
                p.destination.resolve(),
                p.baseline,
                p.arm,
            ),
            indent=2,
        )
    )
