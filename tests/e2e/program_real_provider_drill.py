"""Run a real authored proposal in a disposable project, recording only witnessed Reader inputs."""

import argparse
import atexit
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace

from tests.e2e.generic_workflow_complex_support import _RecordingTransport
from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.runtime.artifact_read_ledger import read_attempt_artifact
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.orchestrator import Orchestrator
from zf.runtime.result_submit import (
    SemanticResultSubmitService,
    bind_operation_submit_capability,
    provision_role_submit_credential,
)
from zf.runtime.sidecar_refs import hydrate_sidecar_ref

ROOT = Path(__file__).resolve().parents[2]
RUN_PROVIDER = runpy.run_path(str(ROOT / "scripts/eval-review-skill.py"))["run_one"]


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def own_watcher(state, config):
    from zf.cli.start import _acquire_lock, _release_lock
    from zf.runtime.process_guard import SingleOwnerProcessGuard
    from zf.runtime.workflow_runtime_start import mark_runtime_ready

    path = state / "loop.lock"
    handle = _acquire_lock(path)
    if handle is None:
        raise ValueError("Another watcher owns this disposable project")
    atexit.register(_release_lock, handle, path)
    guard = SingleOwnerProcessGuard(
        state / "processes/watcher.pid.json", component="watcher"
    )
    if not guard.acquire().acquired:
        raise ValueError("Another process owns this disposable watcher")
    atexit.register(guard.release)
    mark_runtime_ready(state, config=config)


def authorize(project, state, writer, preview):
    request, proposal = preview["request"], preview["proposal"]
    service = ControlledActionService(
        state,
        writer,
        config=load_config(project / "zf.yaml"),
        project_root=project,
        actor="isolated-qualification-owner",
        source="cli",
        surface="cli",
    )

    def action(name, body):
        requested = writer.append(
            ZfEvent(
                type="control.action.requested",
                actor=service.actor,
                correlation_id=request["request_id"],
                payload={"action": name, **body},
            )
        )
        result = service.execute(
            action=name, requested_action=name, payload=body, requested=requested
        )
        if not result.get("ok"):
            raise ValueError(
                f"{name} failed: {result.get('error')} {result.get('reason')}"
            )

    common = {
        "proposal_ref": request["proposal_ref"],
        "proposal_digest": proposal["proposal_digest"],
    }
    if proposal["change_mode"] == "config_change":
        action(
            "workflow-config-apply",
            {
                **common,
                "proposal_id": proposal["proposal_id"],
                "validation_result_ref": proposal["validation_result_ref"],
                "approval_ref": "owner:isolated-218-drill",
                "idempotency_key": "isolated-218-apply:" + proposal["proposal_digest"],
            },
        )
    own_watcher(state, load_config(project / "zf.yaml"))
    intake = json.loads(Path(request["workflow_input_manifest_ref"]).read_text())[
        "intake_ref"
    ]
    action(
        "workflow-submit",
        {
            **common,
            "request_id": request["request_id"],
            "intake_ref": intake,
            "kind": "workflow",
            "reason": "Execute approved isolated qualification",
            "allow_missing_env": True,
        },
    )


def witnessed_inputs(state, child, workspace):
    p = child["payload"]
    manifest = hydrate_sidecar_ref(state, p["attempt_source_manifest"]).payload
    reads, pages, content_index = [], {}, []
    for n, row in enumerate(p["required_reads"], 1):
        args = {
            k: row[k]
            for k in ("source_id", "artifact_id", "artifact_sha256", "json_path")
        }
        args.update(
            manifest=manifest,
            role=child["role_instance"],
            actor=child["role_instance"],
            provider="codex",
            purpose="Independent program qualification",
        )
        selection = read_attempt_artifact(state, **args, record=False)
        body = selection["content"]
        # Small pages fit a single tool result; exact body matching detects clipped or missing delivery.
        chunks = []
        for start in range(0, len(body) or 1, 6000):
            part = body[start : start + 6000]
            key = hashlib.sha256(part.encode()).hexdigest()[:16]
            path = "read-" + key + ".txt"
            display = (
                f"[selected evidence {key}]\n"
                + part
                + "\n[end selected evidence "
                + key
                + "]"
            )
            if path not in pages:
                (workspace / path).write_text(display + "\n")
                pages[path] = display
            chunks.append(path)
        reads.append((args, chunks))
        content_index.append(
            {
                "source": row["source_id"],
                "resource": selection["read"]["artifact_ref"],
                "pages": chunks,
            }
        )
    return reads, pages, content_index


def carry_verified_reads(state, child, directory, prior):
    """Recover the same role attempt's configuration pages from its witnessed earlier sessions."""
    reads, pages, _ = witnessed_inputs(state, child, directory / "project")
    missing = set(prior["missing_pages"])
    if any(
        missing.intersection(names)
        and params["source_id"]
        not in {"approved-config-full", "critical-user-and-config"}
        for params, names in reads
    ):
        return False
    previous = []
    for audit_path in sorted(
        directory.parent.glob(child["operation_id"] + "-*/audit.json")
    ):
        audit = json.loads(audit_path.read_text())
        trace_path = audit_path.parent / "trace.jsonl"
        if (
            audit_path.parent == directory
            or audit["operation_id"] != prior["operation_id"]
            or audit["role"] != prior["role"]
            or audit["attempt_id"] != prior["attempt_id"]
            or audit["trace_sha256"]
            != hashlib.sha256(trace_path.read_bytes()).hexdigest()
        ):
            continue
        trace = [json.loads(line) for line in trace_path.read_text().splitlines()]
        output = [
            e["item"]["aggregated_output"]
            for e in trace
            if e.get("type") == "item.completed"
            and e["item"].get("type") == "command_execution"
            and e["item"].get("exit_code") == 0
        ]
        recovered = {
            name for name in missing if any(pages[name] in text for text in output)
        }
        if recovered:
            previous.append(
                {"source_trace": audit["trace_sha256"], "pages": sorted(recovered)}
            )
            missing -= recovered
    if missing:
        return False
    prior["inherited_configuration_pages"] = previous
    dump(directory / "audit.json", prior)
    return True


def provider_schema(output_schema, scratch, verify):
    from tests.e2e.generic_workflow_real_provider_drill import _shape_schema

    text = {"type": "string"}

    def obj(fields):
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": fields,
            "required": list(fields),
        }

    def array(shape):
        return {"type": "array", "items": shape}

    def close(schema):
        if schema["type"] == "object":
            return obj({k: close(v) for k, v in schema["properties"].items()})
        if schema["type"] == "array":
            return {**schema, "items": close(schema["items"])}
        return schema

    fields = {"summary": text, "outputs": obj({"result": close(output_schema)})}
    if verify:
        fields.update(
            schema_version=_shape_schema(scratch["schema_version"], pin=True),
            artifacts=_shape_schema(scratch["artifacts"], pin=True),
            verdict={"type": "string", "enum": ["passed", "rejected", "blocked"]},
            recommended_action={
                "type": "string",
                "enum": ["complete", "gap_plan", "replan", "human", "hold"],
            },
            verification_evidence_refs=array(text),
            open_gap_refs=array(text),
            goal_coverage=array(
                obj(
                    {
                        "goal_claim_id": text,
                        "status": {
                            "type": "string",
                            "enum": ["closed", "open", "blocked"],
                        },
                        "supporting_artifact_refs": array(text),
                    }
                )
            ),
        )
    else:
        fields.update(
            status=text,
            recommendation=text,
            findings=array(obj({"message": text})),
            evidence_refs=array(text),
        )
    return obj(fields)


def ask_reader(state, child, directory, args, source=None, correction=None):
    p, role = child["payload"], child["role_instance"]
    bound = hydrate_sidecar_ref(state, p["program_step_ref"]).payload
    scratch = json.loads((state / p["result_scratch_ref"]).read_text())
    workspace = directory / "project"
    workspace.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    fixtures = []
    if source:
        (workspace / source.name).write_bytes(source.read_bytes())
        fixtures.append(source.name)
        preview = json.loads(args.preview.read_text())
        versions = preview["artifacts"]["run_program"]["draft"]["inputs"].get(
            "versions", []
        )
        for version in versions:
            if (
                not isinstance(version, str)
                or len(version) not in {40, 64}
                or any(c not in "0123456789abcdef" for c in version)
            ):
                raise ValueError("Invalid approved fixture target")
            pin = workspace / (version + "-" + source.name)
            pin.write_bytes(
                subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(source.parent),
                        "show",
                        version + ":" + source.name,
                    ]
                )
            )
            fixtures.append(pin.name)
    reads, pages, index = witnessed_inputs(state, child, workspace)
    prompt = (
        "You are the independently assigned ZaoFu Reader. Evaluate the real evidence and return one bare JSON "
        "object. You may only read the supplied files. For each listed read-*.txt page issue a separate cat command "
        "with its exact file name. Parallel calls are fine. The complete labeled page in the tool result proves "
        "delivery. Identical pages can be read once. Consult the supplied project fixture when relevant. "
        "Produce your own conclusion. Keep the identity and artifact descriptors in the template. Replace placeholders. "
        "Return outputs.result with every field of the assignment's exact output schema. Cite exact raw host receipt "
        "refs from the evidence in evidence_refs, or in verification_evidence_refs for the final verifier. "
        "For a final verifier provide goal_coverage for the actual claim IDs with status closed/open/blocked and "
        "supporting_artifact_refs from the allowed artifact descriptors. Choose verdict passed/rejected/blocked on "
        "the evidence. Cite unresolved gaps. Do not manufacture facts.\n"
        + json.dumps(
            {
                "role": role,
                "task": bound["task"],
                "inputs": bound["inputs"],
                "output_schema": bound["output_schema"],
                "allowed_evidence": bound["evidence"],
                "template": scratch,
                "required_reads": index,
                "project_fixtures": fixtures,
            },
            ensure_ascii=False,
        )
    )
    prompt += (
        "\nReturn the whole template at top level. Keep findings empty unless an actual issue merits a finding "
        "with a nonempty message. The typed artifact belongs in outputs.result. Host citations must also be a "
        "top-level JSON array of literal ref strings in evidence_refs or verification_evidence_refs as applicable."
    )
    if bound["capability"] == "agent.verify":
        prompt += (
            "\nOnly use the final delivered artifacts listed in the template, literal raw host receipt refs and "
            "admitted input result refs as verification_evidence_refs. Only the final artifact refs may support "
            "goal_coverage. For passed choose recommended_action complete; for rejected gap_plan or replan; "
            "for blocked human or hold. Use actual assessed gaps, not a default positive verdict."
        )
    if correction:
        prompt += (
            "\nReview the previous attempt and correct its diagnosed issues: "
            + json.dumps(correction)
        )
    if p.get("goal_claim_set_ref"):
        prompt += "\nGoal claims: " + (state / p["goal_claim_set_ref"]).read_text()
    schema = None
    if args.structured_correction:
        schema = workspace / "response-schema.json"
        dump(
            schema,
            provider_schema(
                bound["output_schema"], scratch, bound["capability"] == "agent.verify"
            ),
        )
    result = RUN_PROVIDER(
        directory,
        prompt,
        SimpleNamespace(
            model="gpt-6-luna",
            auth_file=Path.home() / ".codex/auth.json",
            docker_image=args.image,
            timeout=240,
            reasoning_effort="low",
            output_schema=schema,
        ),
    )
    trace = [
        json.loads(line)
        for line in (directory / "trace.jsonl").read_text().splitlines()
    ]
    outputs = [
        e["item"]["aggregated_output"]
        for e in trace
        if e.get("type") == "item.completed"
        and e["item"].get("type") == "command_execution"
        and e["item"].get("exit_code") == 0
    ]
    seen = {
        name
        for name, expected in pages.items()
        if any(expected in output for output in outputs)
    }
    audit = {
        "stage": bound["stage_id"],
        "operation_id": child["operation_id"],
        "attempt_id": bound["attempt_id"],
        "role": role,
        "model": "gpt-6-luna",
        "structured_output": bool(schema),
        "required_pages": len(pages),
        "observed_pages": len(seen),
        "missing_pages": sorted(set(pages) - seen),
        "usage": result["usage"],
        "seconds": result["seconds"],
        "trace_sha256": result["trace_sha256"],
        "changed_paths": result["changed_paths"],
        "admitted": False,
    }
    dump(directory / "audit.json", audit)
    for params, chunks in reads:
        if set(chunks) <= seen:
            read_attempt_artifact(state, **params)
    if (
        result["changed_paths"]
        or not result["turn_completed"]
        or len(pages) != len(seen)
        and not carry_verified_reads(state, child, directory, audit)
    ):
        raise ValueError(
            f"{role}: evidence delivery incomplete; see {directory}/audit.json"
        )
    try:
        answer = parse_answer(result["answers"][-1])
    except (ValueError, IndexError) as exc:
        dump(
            directory / "audit.json",
            {**audit, "submission_error": f"Invalid JSON response: {exc}"},
        )
        raise
    return answer, audit


def parse_answer(message):
    answer = message.strip()
    if answer.startswith("```") and answer.endswith("```"):
        answer = answer.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return json.loads(answer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--preview", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument(
        "--observe-wait-at", help="Hold this real Reader result across two WRC ticks"
    )
    parser.add_argument(
        "--restart-after",
        help="Recreate the watcher after this Reader's admitted result",
    )
    parser.add_argument("--image", required=True)
    parser.add_argument(
        "--structured-correction",
        action="store_true",
        help="Evaluate the native JSON Schema transport separately",
    )
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    if Path(tempfile.gettempdir()).resolve() not in project.parents:
        parser.error(
            "qualification requires a disposable project under the temporary directory"
        )
    source = (project / args.source).resolve(strict=True) if args.source else None
    if source and (
        source.parent != project or not source.is_file() or source.name.startswith(".")
    ):
        parser.error("source must be a public fixture in the project root")
    args.evidence = args.evidence.resolve()
    args.evidence.mkdir(parents=True, exist_ok=True)
    args.preview = args.preview.resolve()
    preview = json.loads(args.preview.read_text())
    os.chdir(project)
    config_path = project / "zf.yaml"
    state = project / load_config(config_path).project.state_dir
    writer = EventWriter(EventLog(state / "events.jsonl"))
    credentials = {
        role: provision_role_submit_credential(state, role, rotate=False)
        for role in set(preview["artifacts"]["run_program"]["draft"]["roles"].values())
    }
    existing = writer.event_log.query(type="workflow.invoke.requested")
    if not existing:
        authorize(project, state, writer, preview)
    else:
        own_watcher(state, load_config(config_path))
    (invoke,) = writer.event_log.query(type="workflow.invoke.requested")
    assert invoke.payload["request_id"] == preview["request_id"]
    runtime = Orchestrator(
        state, load_config(config_path), _RecordingTransport(), project_root=project
    )
    submit = SemanticResultSubmitService(
        state_dir=state, event_log=writer.event_log, event_writer=writer
    )
    if not writer.event_log.query(type="run.admission.admitted"):
        runtime._on_workflow_invoke_requested(invoke)
    cursor = 0
    for _ in range(60):
        events = writer.event_log.read_all()
        batch, cursor = events[cursor:], len(events)
        runtime.run_once(events=batch)
        runtime._reconcile_reader_fanout_triggers()
        for manifest_path in sorted((state / "fanouts").glob("*/manifest.json")):
            manifest = json.loads(manifest_path.read_text())
            if manifest.get("status") in {
                "completed",
                "failed",
                "cancelled",
                "timed_out",
            }:
                continue
            for child in manifest["children"]:
                if not child["payload"].get("program_step_ref"):
                    continue
                op = child["operation_id"]
                from zf.runtime.workflow_operation import load_workflow_operation

                active = load_workflow_operation(writer.event_log, op)
                if active["status"] != "running":
                    continue
                assert (
                    active["role_instance"] == child["role_instance"]
                    and active["active_attempt_id"] == child["attempt_id"]
                )
                key = credentials[child["role_instance"]].read_text().strip()
                try:
                    submit.authorize_running_operation(
                        operation_id=op,
                        role_instance=child["role_instance"],
                        credential=key,
                    )
                except ValueError as exc:
                    if getattr(exc, "code", None) != "capability_unbound":
                        raise
                    # Restore the role transport handoff for this live, kernel-owned lease only.
                    bind_operation_submit_capability(
                        state,
                        operation_id=op,
                        role_instance=child["role_instance"],
                        attempt_id=child["attempt_id"],
                        lease_id=active["lease_id"],
                    )
                if (
                    manifest["stage_id"] == args.observe_wait_at
                    and not (args.evidence / "missing-result.json").exists()
                ):
                    count = len(writer.event_log.query(type="fanout.child.dispatched"))
                    host = len(
                        writer.event_log.query(
                            type="runtime.action.attempt.started", actor="workflow-host"
                        )
                    )
                    for _ in range(2):
                        runtime.run_once(events=[])
                    assert not writer.event_log.query(type="run.goal.completed")
                    assert (
                        len(writer.event_log.query(type="fanout.child.dispatched"))
                        == count
                    )
                    assert (
                        len(
                            writer.event_log.query(
                                type="runtime.action.attempt.started",
                                actor="workflow-host",
                            )
                        )
                        == host
                    )
                    dump(
                        args.evidence / "missing-result.json",
                        {
                            "stage": manifest["stage_id"],
                            "operation_id": op,
                            "attempt_id": child["attempt_id"],
                            "dispatches": count,
                            "host_operations": host,
                            "terminal_receipts": 0,
                        },
                    )
                directories = sorted(args.evidence.glob(op + "-*"))
                directory = args.evidence / (op + "-" + str(1 + len(directories)))
                cached = directories[-1] / "audit.json" if directories else None
                if cached and cached.exists():
                    prior = json.loads(cached.read_text())
                    if (
                        not prior["admitted"]
                        and prior["operation_id"] == op
                        and prior["attempt_id"] == child["attempt_id"]
                        and not prior.get("submission_error")
                        and not prior["changed_paths"]
                        and (
                            not prior["missing_pages"]
                            or carry_verified_reads(state, child, cached.parent, prior)
                        )
                    ):
                        directory = cached.parent
                if directory.exists():
                    audit = json.loads((directory / "audit.json").read_text())
                    assert (
                        audit["trace_sha256"]
                        == hashlib.sha256(
                            (directory / "trace.jsonl").read_bytes()
                        ).hexdigest()
                    )
                    try:
                        answer = parse_answer(
                            json.loads((directory / "result.json").read_text())[
                                "answers"
                            ][-1]
                        )
                    except ValueError as exc:
                        dump(
                            directory / "audit.json",
                            {
                                **audit,
                                "submission_error": f"Invalid JSON response: {exc}",
                            },
                        )
                        continue
                else:
                    structured_used = sum(
                        json.loads(p.read_text()).get("structured_output", False)
                        for d in directories
                        if (p := d / "audit.json").is_file()
                    )
                    if (args.structured_correction and structured_used >= 2) or (
                        not args.structured_correction and len(directories) >= 3
                    ):
                        raise ValueError(
                            "Isolated provider correction budget exhausted for " + op
                        )
                    repairs = [
                        e.payload.get("issues", [])
                        for e in writer.event_log.query(
                            type="workflow.call.result.repair.requested"
                        )
                        if e.payload.get("operation_id") == op
                    ]
                    correction = (
                        {
                            "error": prior.get("submission_error"),
                            "previously_missing_pages": prior["missing_pages"],
                            "issues": repairs[-1]
                            if repairs
                            else prior.get("issues", []),
                            "previous": json.loads(
                                (cached.parent / "result.json").read_text()
                            )["answers"][-1],
                        }
                        if cached and cached.exists()
                        else None
                    )
                    answer, audit = ask_reader(
                        state, child, directory, args, source, correction
                    )
                try:
                    submit.submit(
                        operation_id=op,
                        semantic_result=answer,
                        role_instance=child["role_instance"],
                        credential=key,
                    )
                except ValueError as exc:
                    dump(
                        directory / "audit.json",
                        {
                            **audit,
                            "submission_error": str(exc),
                            "issues": getattr(exc, "details", {}).get("issues", []),
                        },
                    )
                    print("correction", audit["stage"], str(exc), flush=True)
                    continue
                dump(directory / "audit.json", {**audit, "admitted": True})
                print("admitted", audit["stage"], audit["observed_pages"], flush=True)
                if (
                    audit["stage"] == args.restart_after
                    and not (args.evidence / "restart.json").exists()
                ):
                    runtime = Orchestrator(
                        state,
                        load_config(config_path),
                        _RecordingTransport(),
                        project_root=project,
                    )
                    dump(
                        args.evidence / "restart.json",
                        {
                            "stage": audit["stage"],
                            "admitted_operation": op,
                            "workflow_run_id": invoke.payload["workflow_run_id"],
                            "cursor": cursor,
                        },
                    )
        if writer.event_log.query(type="run.goal.completed"):
            done = writer.event_log.query(type="run.goal.completed")
            print("completed", invoke.payload["workflow_run_id"], len(done), flush=True)
            return
    raise ValueError(
        "No formal completion; inspect the Run's waiting or recovery reason"
    )


if __name__ == "__main__":
    main()
