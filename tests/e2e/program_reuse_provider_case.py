"""Rebind the real held-out CLI comparison to two commits with identical public interfaces."""

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile

import yaml

from zf.cli.flow import build_flow_intake
from zf.cli.workflow_prepare import request_preview
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.writer import EventWriter
from zf.runtime.workflow_program_proposal import DRAFT_REF, review_program
from zf.runtime.workflow_requests import load_workflow_request, revise_workflow_request
from zf.runtime.workflow_synthesis import run_workflow_synthesis


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--request", required=True)
    p.add_argument("--destination", type=Path, required=True)
    p.add_argument("--preview", type=Path, required=True)
    args = p.parse_args()
    src, dst = args.original.resolve(strict=True), args.destination.resolve()
    output = args.preview.resolve()
    if dst.exists() or Path(tempfile.gettempdir()).resolve() not in dst.parents:
        p.error("Use a new disposable project under the temporary directory")
    config = load_config(src / "zf.yaml")
    old_state = src / config.project.state_dir
    request = load_workflow_request(old_state, args.request)
    program = review_program(old_state, request)
    original = EventLog(old_state / "events.jsonl")
    if not any(
        e.payload.get("workflow_run_id") == request["run_id"] and e.origin == "kernel"
        for e in original.query(type="run.goal.completed")
    ):
        raise ValueError("Reuse fixture requires the original approved delivery")
    draft = copy.deepcopy(program["draft"])
    target = draft["inputs"]["candidate_probe"]["version"]
    subprocess.run(
        ["git", "clone", "-q", "--local", "--no-hardlinks", "--", str(src), str(dst)],
        check=True,
    )
    git(dst, "checkout", "--quiet", "-b", "qualification-stable", target)
    git(dst, "config", "user.name", "Qualification Fixture")
    git(dst, "config", "user.email", "fixture@example.test")
    (dst / "CHANGELOG.txt").write_text("Document the existing public CLI.\n")
    git(dst, "add", "--", "CHANGELOG.txt")
    git(
        dst,
        "-c",
        "user.name=Qualification Fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "-qm",
        "Document stable CLI",
    )
    versions = [target, git(dst, "rev-parse", "HEAD")]
    docs = [
        d
        for d in yaml.safe_load_all((src / "zf.yaml").read_text())
        if d.get("kind") != "Workflow"
    ]
    (dst / "zf.yaml").write_text(yaml.safe_dump_all(docs, sort_keys=False))
    os.chdir(dst)
    state = dst / config.project.state_dir
    state.mkdir()
    writer = EventWriter(EventLog(state / "events.jsonl"))
    goal = (
        "Compare the public CLI manifest at "
        + versions[0]
        + " and "
        + versions[1]
        + ". Use the approved node cli.mjs "
        "--manifest probe on each commit, independently review every actual difference, skip per-change reviews for "
        "zero differences, and independently verify the report and original evidence."
    )
    rid = "qualification-cli-stable-" + versions[1][:12]
    intake = build_flow_intake(
        kind="workflow",
        objective=goal,
        project_id=dst.name,
        request_id=rid,
        backend="codex",
        output=dst / "docs/intake.md",
        acceptance=["Deliver the independently verified comparison"],
    )
    current = revise_workflow_request(
        state,
        Path(intake["workflow_input_manifest_ref"]),
        actor="qualification-owner",
        confirm=True,
        writer=writer,
    )
    inputs = draft["inputs"]
    inputs.update(
        versions=versions,
        request_id=rid,
        request_revision=current["revision"],
        objective=goal,
        requirement_digest=current["requirement_spec_digest"],
        requirement_ref=current["requirement_spec_ref"],
        project_root=str(dst),
    )
    for index, key in enumerate(("baseline_probe", "candidate_probe")):
        inputs[key]["version"] = versions[index]
    result = {
        "schema_version": "workflow-synthesis-result.v2",
        "request_id": rid,
        "request_revision": current["revision"],
        "requirement_ref": current["requirement_spec_ref"],
        "requirement_digest": current["requirement_spec_digest"],
        "selected_flow_family": "Workflow",
        "short_flow_spec": {
            "flow_family": "Workflow",
            "intent": "artifact_delivery",
            "program_ref": DRAFT_REF,
        },
        "decision_rationale": "Run the previously accepted comparison against newly bound commits.",
        "requested_roles": sorted(set(draft["roles"].values())),
        "requested_skills": [],
        "requested_profiles": [],
        "assumptions": [],
        "open_questions": [],
        "risk_hints": [],
        "completion_profile": {
            "id": "artifact_delivery",
            "required_artifacts": program["required_artifacts"],
        },
        "returned_program": draft,
    }
    op = run_workflow_synthesis(
        state_dir=state,
        writer=writer,
        project_root=dst,
        config=load_config(dst / "zf.yaml"),
        request_id=rid,
        actor="qualification-owner",
        candidate_result=result,
        operation_context={
            "author_program": True,
            "config_ref": str(dst / "zf.yaml"),
            "intake_ref": str(intake["intake_ref"]),
            "materialize_proposal": True,
            "allow_missing_env": True,
        },
    )
    from zf.runtime.workflow_synthesis_proposal import build_synthesis_proposal

    preview = build_synthesis_proposal(
        state_dir=state,
        result=op.result,
        result_ref=op.result_ref,
        actor="qualification-owner",
        operation_context={
            "config_ref": str(dst / "zf.yaml"),
            "intake_ref": str(intake["intake_ref"]),
            "allow_missing_env": True,
        },
    )
    assert preview["status"] in {"GO", "WARN"}, preview["blockers"]
    body = request_preview(
        state, rid, project_root=dst, config=load_config(dst / "zf.yaml")
    )
    assert body["artifacts"]["run_program"]["ir"] == program["ir"]
    body.update(
        request_id=rid,
        qualification_source={
            "request": request["request_id"],
            "compiled_sha256": program["ir"]["compiled_sha256"],
        },
    )
    output.write_text(json.dumps(body))
    print(rid, program["ir"]["compiled_sha256"], flush=True)


if __name__ == "__main__":
    main()
