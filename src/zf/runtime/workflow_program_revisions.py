"""Admit future-only OA revisions against one approved root and immutable prior admissions."""

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program_frontier import project_frontier
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.core.workflow.run_program_stages import stage_definitions
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.recovery_authorization import current_run_grant
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_program_proposal import freeze_program, read_program
from zf.runtime.workflow_operation import reduce_workflow_operations

ADMITTED = "workflow.program.revision.admitted"
DECISION = "workflow.program.revision.decision_requested"
ACTOR = "workflow-revision-admission"


def _root(runtime, events, run_id):
    from zf.runtime.workflow_program_dispatch import require_approved_program
    from zf.runtime.artifact_delivery_result import load_bound_run_contract
    from zf.runtime.workflow_program_run_binding import admitted_program_sources

    source = admitted_program_sources(events).get(run_id)
    if not source:
        raise RunProgramError("No submitted root Run for this program revision")
    _, grant_error = current_run_grant(runtime.config, events, run_id)
    if grant_error:
        raise RunProgramError(grant_error)
    if source.payload.get("software_program_ref"):
        from zf.runtime.software_program_revisions import revision_root

        return revision_root(runtime, events, source)
    approved = require_approved_program(runtime, source.payload, run_id, events)
    control = approved.get("program_control") or {}
    if control.get("revision_mode") != "bounded":
        raise RunProgramError("This Run was approved with a frozen program")
    workflow = load_bound_run_contract(runtime.state_dir, source.payload)["workflow"]
    proposal = hydrate_sidecar_ref(runtime.state_dir, workflow["proposal_ref"]).payload
    short = hydrate_sidecar_ref(
        runtime.state_dir, proposal["short_flow_spec_ref"]
    ).payload
    request = {
        "request_id": proposal["request_id"],
        "revision": proposal["request_revision"],
        "requirement_spec_digest": proposal["requirement_spec_digest"],
    }
    frozen = read_program(runtime.state_dir, short["program_ref"], request=request)
    if frozen["ir"] != control["ir"]:
        raise RunProgramError("Root program and registered controller differ")
    return source, approved, frozen, request


def active_revision(state_dir, events, run_id, control, contract_digest):
    if control.get("revision_mode") != "bounded":
        return control
    current = control
    for event in events:
        p = event.payload or {}
        if (
            event.type != ADMITTED
            or event.origin != "kernel"
            or event.actor != ACTOR
            or p.get("workflow_run_id") != run_id
        ):
            continue
        if (
            p.get("parent") != current["ir"]["compiled_sha256"]
            or p.get("contract_digest") != contract_digest
        ):
            raise RunProgramError("Invalid program revision lineage")
        record = hydrate_sidecar_ref(state_dir, p["revision_ref"]).payload
        if (
            any(
                record.get(k) != p.get(k)
                for k in ("parent", "successor", "contract_digest", "workflow_run_id")
            )
            or record["control"]["ir"]["compiled_sha256"] != p["successor"]
        ):
            raise RunProgramError(
                "Revision does not resolve to its signed Run and parent"
            )
        current = record["control"]
    return current


def _calls(block):
    for item in block:
        if "step" in item:
            yield item["step"], item
        for branch in ("body", "then", "else"):
            yield from _calls(item.get(branch, []))


def _approved_structure(instructions, steps):
    """Project the original control edges and data bindings out of an additive revision."""
    structure = []
    for ins in instructions:
        if "step" in ins and ins["step"] not in steps:
            continue
        entry = dict(ins)
        original = steps.get(ins.get("step"))
        if original and ins["kind"] == "agent":
            old = original.get("inputs", {}).get("list", [])
            new = ins.get("inputs", {}).get("list", [])
            if "inputs" in original and new[: len(old)] == old:
                entry["inputs"] = original["inputs"]
        for branch in ("then", "else", "body"):
            if branch in entry:
                entry[branch] = _approved_structure(entry[branch], steps)
        structure.append(entry)
    return structure


def lookup_step(control, logical):
    instructions = dict(_calls(control["ir"]["instructions"]))
    item = instructions[logical]
    return {
        "instruction": item,
        "request": control["request"],
        "source_sha256": control["ir"]["source_sha256"],
        "compiled_sha256": control.get("step_versions", {}).get(
            logical, control["ir"]["compiled_sha256"]
        ),
        "result_schema": control["ir"]["contract"]["outputs"][item["output"]],
    }


def _decision(runtime, source, request, parent, feedback, reason, draft_digest):
    from zf.runtime.workflow_requests import load_workflow_request
    from zf.runtime.workflow_origin import workflow_origin_from_request
    from zf.runtime.workflow_program_decisions import return_to_origin

    origin = workflow_origin_from_request(
        load_workflow_request(runtime.state_dir, request["request_id"])
    )
    run = source.payload["workflow_run_id"]
    token = digest([run, parent, draft_digest, reason])[:32]
    identity = "evt-program-owner-" + token
    events = runtime.event_log.read_all()
    event = next((e for e in events if e.id == identity), None)
    if event is None:
        event = runtime.event_writer.append(
            ZfEvent(
                id=identity,
                type=DECISION,
                actor=ACTOR,
                origin="kernel",
                causation_id=source.id,
                correlation_id=run,
                payload={
                    "workflow_run_id": run,
                    "request_id": request["request_id"],
                    "request_revision": request["revision"],
                    "parent": parent,
                    "draft_digest": draft_digest,
                    "reason": reason,
                    "feedback": feedback,
                    "decision_token": token,
                    "origin_binding": origin,
                    "next_owner": "request_owner",
                },
            )
        )
    return_to_origin(runtime, event)
    return {"status": "needs_decision", **event.payload}


def admit_revision(runtime, *, run_id, parent, feedback, draft):
    """The caller obtains the draft from the OA's bounded, read-only provider operation."""
    from zf.runtime.workflow_program_frontier import _history

    with locked_path(
        runtime.state_dir / "locks" / ("program-frontier-" + digest(run_id)[:24])
    ):
        events = runtime.event_log.read_all()
        source, approved, root, request = _root(runtime, events, run_id)
        if source.payload.get("software_program_ref"):
            from zf.runtime.software_program_revisions import admit

            return admit(
                runtime, events, source, root, request, parent, feedback, draft
            )
        contract_digest = source.payload["generic_workflow_contract_digest"]
        current = active_revision(
            runtime.state_dir,
            events,
            run_id,
            approved["program_control"],
            contract_digest,
        )
        if parent != current["ir"]["compiled_sha256"]:
            raise RunProgramError("Program revision parent is stale")
        if any(
            e.type == "workflow.program.returned"
            and e.origin == "kernel"
            and e.payload.get("workflow_run_id") == run_id
            for e in events
        ):
            raise RunProgramError("A returned program cannot be revised")
        if (
            not isinstance(draft, dict)
            or set(draft) != {"source", "roles", "impact"}
            or draft["impact"]
            not in {
                "within_contract",
                "change_goal",
                "weaken_acceptance",
                "expand_effect",
            }
        ):
            raise RunProgramError(
                "OA must return source, role bindings and the impact on the approved contract"
            )
        draft_digest = digest(draft)

        def decide(reason):
            return _decision(
                runtime, source, request, parent, feedback, reason, draft_digest
            )

        if draft["impact"] != "within_contract":
            return decide(draft["impact"])
        try:
            ref = freeze_program(
                {**root["draft"], "source": draft["source"], "roles": draft["roles"]},
                policy=root["policy"],
                request=request,
                completion={
                    "id": "artifact_delivery",
                    "required_artifacts": root["required_artifacts"],
                },
                roles=root["policy"]["reader_roles"],
                state_dir=runtime.state_dir,
            )
            child = read_program(runtime.state_dir, ref, request=request)
            graph, _, child_control = stage_definitions(child)
        except (KeyError, ValueError, TypeError) as exc:
            return decide(str(exc))
        successor = child["ir"]["compiled_sha256"]
        if successor == parent:
            if current["roles"] != draft["roles"]:
                return decide(
                    "Role changes require a distinct compiled program and authority review"
                )
            return {"status": "unchanged", "parent": parent}
        if any(
            e.type == ADMITTED
            and e.payload.get("workflow_run_id") == run_id
            and e.payload.get("parent") == successor
            for e in events
        ):
            return decide(
                "A superseded program cannot be reactivated by its old approval"
            )
        before, after = (
            dict(_calls(current["ir"]["instructions"])),
            dict(_calls(child["ir"]["instructions"])),
        )
        original = dict(_calls(root["ir"]["instructions"]))
        if not set(before) <= set(after):
            return decide(
                "Removing an approved check requires the original request owner"
            )
        if (
            _approved_structure(child["ir"]["instructions"], before)
            != current["ir"]["instructions"]
        ):
            return decide(
                "Changing an approved instruction or control edge requires owner review"
            )
        if any(
            after[k].get("bind") in {i.get("bind") for i in before.values()}
            for k in set(after) - set(before)
        ):
            return decide("A supplemental check cannot rebind an approved result")
        if child["ir"]["max_operations"] > root["ir"]["contract"]["max_operations"]:
            return decide("Program exceeds the approved operation limit")
        delivered = set(graph["completionProfile"]["requiredArtifacts"])
        native_outputs = set(approved["completion_profile"]["required_artifacts"])
        if delivered != native_outputs:
            return decide("The delivery ports changed")

        changed = {
            k
            for k in before
            if before[k] != after[k] or current["roles"].get(k) != draft["roles"].get(k)
        }
        if any(current["roles"].get(k) != draft["roles"].get(k) for k in before):
            return decide(
                "Changing a registered role for an approved step requires owner review"
            )
        issued = {
            e.payload.get("program_logical_step") or e.payload.get("stage_id")
            for e in events
            if e.type
            in {"workflow.program.step.ready", "runtime.action.attempt.started"}
            and e.origin == "kernel"
            and e.payload.get("workflow_run_id") == run_id
        }
        if issued & changed:
            return decide(
                "A started operation requires an explicit supplemental check or rework"
            )
        operations = reduce_workflow_operations(events, workflow_run_id=run_id)
        unresolved = [
            op["operation_id"]
            for op in operations.values()
            if op.get("operation_type") == "host.probe"
            and op.get("status") not in {"settled", "requested"}
        ]
        if unresolved:
            return decide(
                "Reconcile the original host operation before revision: "
                + ", ".join(sorted(unresolved))
            )
        aliases = {}
        for step, role in draft["roles"].items():
            matches = [
                k
                for k, ins in original.items()
                if root["draft"]["roles"].get(k) == role
                and ins["capability"] == after[step]["capability"]
            ]
            if not matches:
                return decide(
                    "The step requests an execution seat outside the approved Run"
                )
            aliases[step] = step if step in matches else matches[0]
        versions = {
            k: current.get("step_versions", {}).get(k, parent)
            if k in before and k not in changed
            else successor
            for k in after
        }
        child_control.update(
            revision_mode="bounded", step_versions=versions, stage_aliases=aliases
        )
        records = _history(runtime, events, run_id, current, contract_digest)
        try:
            frontier = project_frontier(
                child["ir"],
                child_control["request"],
                run_id=run_id,
                admissions=records.values(),
                step_versions=versions,
            )
        except ValueError as exc:
            return decide("Previously admitted work cannot be inherited: " + str(exc))
        ready = {c["invocation_key"]: c["input_digest"] for c in frontier["ready"]}
        for event in events:
            p = event.payload
            if (
                event.type == "workflow.program.step.ready"
                and event.origin == "kernel"
                and p.get("workflow_run_id") == run_id
                and p.get("program_invocation_key") not in records
                and ready.get(p["program_invocation_key"]) != p["program_input_digest"]
            ):
                return decide(
                    "An in-flight operation would change identity or dependencies"
                )
        evidence = {key: row["result_ref"] for key, row in records.items()}
        return persist_revision(
            runtime,
            source,
            contract_digest,
            parent,
            successor,
            feedback,
            draft_digest,
            child_control,
            sorted(changed | (set(after) - set(before))),
            evidence,
            ref,
        )


def persist_revision(
    runtime,
    source,
    contract_digest,
    parent,
    successor,
    feedback,
    draft_digest,
    child_control,
    changed_steps,
    evidence,
    ref=None,
):
    run_id = source.payload["workflow_run_id"]
    payload = {
        "workflow_run_id": run_id,
        "contract_digest": contract_digest,
        "parent": parent,
        "successor": successor,
        "draft_digest": draft_digest,
    }
    record = {
        **payload,
        "schema_version": "workflow-program-revision.v1",
        "feedback": feedback,
        "draft_digest": draft_digest,
        "changed_steps": changed_steps,
        "inherited_evidence": evidence,
        **({"frozen_program_ref": ref} if ref else {}),
        "control": child_control,
    }
    descriptor = write_immutable_json_sidecar(
        runtime.state_dir,
        record,
        root="workflow/program/revisions",
        kind="program_revision",
        schema_version=record["schema_version"],
        created_by=ACTOR,
    )
    runtime.event_writer.append(
        ZfEvent(
            type=ADMITTED,
            actor=ACTOR,
            origin="kernel",
            causation_id=source.id,
            correlation_id=run_id,
            payload={
                **payload,
                "revision_ref": descriptor,
                "changed_steps": record["changed_steps"],
                "inherited_evidence": evidence,
            },
        )
    )
    return {"status": "admitted", **payload, "revision_ref": descriptor}
