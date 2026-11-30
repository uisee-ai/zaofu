"""Give the final Judge the original stage evidence that belongs to its frozen candidate."""

from zf.runtime.call_result_envelope import hydrate_call_result_envelope
from zf.runtime.goal_judge_admissions import JudgeAdmissionError
from zf.runtime.product_acceptance import product_acceptance_binding_from_package
from zf.runtime.product_milestone_frontier import integrated_members
from zf.runtime.product_milestone_review import REQUESTED, prior_reviews
from zf.runtime.product_milestones import acceptance_signature, milestones
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_program_run_binding import admitted_program_sources


def _key(descriptor):
    return descriptor["ref"], descriptor["sha256"]


def _inputs(state, prefix, handoff, freeze, spec, run):
    reviewed = prior_reviews(state, prefix, run)
    members = integrated_members(state, prefix, run)
    frozen = {_key(d) for d in freeze["task_integration_receipt_refs"]}
    events = {e.id: e for e in prefix}
    requests = {_key(e.payload["scope_ref"]): e for e in prefix if e.type == REQUESTED
                and e.actor == "wrc" and e.origin == "kernel" and e.payload.get("workflow_run_id") == run}
    starts = {(e.payload.get("operation_id"), e.payload.get("active_attempt_id")): e for e in prefix
              if e.type == "workflow.operation.started" and e.origin == "kernel" and e.payload.get("workflow_run_id") == run}
    expected = milestones(spec)
    sources, stages = {}, []

    def source(desc, kind):
        if desc.get("access_scope"):
            raise JudgeAdmissionError("Milestone evidence has a restricted access scope")
        key = _key(desc)
        if key not in sources:
            sources[key] = {"source_id": f"milestone-{kind}-{len(sources) + 1}", "kind": kind,
                            "ref": key[0], "sha256": key[1]}
        return sources[key]["source_id"]

    for stage in handoff["milestones"]:
        name = stage["milestone_id"]
        row = expected[name]
        tasks = [members[t] for t in stage["task_ids"]]
        receipts = {_key(t["receipt"]) for t in tasks}
        if (stage["status"] != "verified" or not receipts or not receipts <= frozen
                or receipts != {_key(d) for d in stage["integration_refs"]}):
            raise JudgeAdmissionError("Milestone integrations do not belong to the frozen candidate")
        last = max(tasks, key=lambda t: t["order"])
        seats = {slot["role_instance"]: ids for slot in spec["candidate_reader_assignments"]
                 if (ids := set(slot["journey_ids"]).intersection(row["journey_ids"]))}
        if stage["target_commit"] != last["target"] or not seats or stage["reviews"].keys() != seats.keys():
            raise JudgeAdmissionError("Milestone is missing an assigned independent review on its integrated target")
        integration_sources = [source(t["receipt"], "task_integration_receipt") for t in tasks]
        smoke = [source(d, "rolling_smoke_command_receipt") for t in tasks for d in t["raw"]]
        readers = []
        for role, vote in sorted(stage["reviews"].items()):
            scope = hydrate_sidecar_ref(state, vote["scope_ref"]).payload
            request = requests[_key(vote["scope_ref"])]
            if (vote["status"] != "passed" or reviewed.get(scope["review_key"]) != vote
                    or scope["workflow_run_id"] != run or scope["role"] != role or scope["milestone_id"] != name
                    or set(scope["journey_ids"]) != seats[role] or scope["source_event_id"] != last["event"]
                    or request.causation_id != last["event"] or scope["target_commit"] != last["target"]
                    or vote["target_commit"] != last["target"]
                    or {_key(d) for d in scope["target_evidence"]} != {_key(d) for d in last["raw"]}):
                raise JudgeAdmissionError("Milestone Reader evidence differs from the admitted scope or Git target")
            # A successor Plan may explicitly retain an independently reviewed journey on the same receipts.
            original_spec = hydrate_sidecar_ref(state, scope["spec_ref"]).payload
            if acceptance_signature(original_spec, milestones(original_spec)[name]) != acceptance_signature(spec, row):
                raise JudgeAdmissionError("The final Plan changed this milestone's reviewed acceptance scope")
            env = hydrate_call_result_envelope(state, vote["envelope_ref"])
            operation = env["identity"]
            start = starts.get((operation["operation_id"], operation["attempt_id"]))
            admission = events[vote["source_event_id"]]
            readers.append({"role": role, "verdict": vote["status"], "journey_ids": scope["journey_ids"],
                            "operation_id": operation["operation_id"], "request_event_id": request.id,
                            "requested_at": request.ts, "admission_event_id": admission.id, "admitted_at": admission.ts,
                            **({"started_at": start.ts, "start_event_id": start.id} if start else {}),
                            "report_source": source(env["control_result"], "milestone_review_result")})
        stages.append({"milestone_id": name, "task_ids": stage["task_ids"], "integrated_commit": last["target"],
                       "integration_event": last["event"], "integrated_at": events[last["event"]].ts,
                       "integration_sources": integration_sources, "rolling_smoke_sources": smoke, "readers": readers})
    return stages, list(sources.values())


def judge_milestone_evidence(state, events, *, source_event, batch, run, generation, target, plan):
    if not batch or not plan.get("plan_artifact_package_ref"):
        return {}
    try:
        return _resolve(state, events, source_event, batch, run, generation, target, plan)
    except JudgeAdmissionError:
        raise
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise JudgeAdmissionError(f"Invalid milestone evidence in the final candidate's handoff: {exc}") from exc


def _resolve(state, events, source_event, batch, run, generation, target, plan):
    cutoff = next((i for i, e in enumerate(events) if e.id == source_event.id), None)
    before = events[:cutoff + 1] if cutoff is not None else events
    root = admitted_program_sources(before).get(run)
    if not root or not root.payload.get("software_program_ref"):
        return {}
    package = plan["plan_artifact_package_digest"]
    binding = product_acceptance_binding_from_package(
        state, {"ref": plan["plan_artifact_package_ref"], "sha256": package}, validate_ports=False)
    spec = binding.get("spec") or {}
    expected = milestones(spec)
    if not expected:
        return {}
    if cutoff is None:
        raise JudgeAdmissionError("The Judge's milestone evidence needs an admitted source event")
    freeze = next((e.payload for e in before if e.id == batch["candidate_event_id"]
                   and e.origin == "kernel" and e.type == "candidate.ready"), None)
    if (not freeze or freeze.get("workflow_run_id") != run or freeze.get("task_map_generation") != generation
            or freeze.get("target_commit") != target or freeze.get("plan_artifact_package_digest") != package):
        raise JudgeAdmissionError("The milestone proof requires the current frozen candidate and Plan")
    descriptor = freeze.get("freeze_receipt_ref") or {}
    if descriptor.get("kind") != "candidate_freeze_receipt":
        raise JudgeAdmissionError("Missing immutable candidate freeze receipt for the milestone handoff")
    frozen_body = hydrate_sidecar_ref(state, descriptor).payload
    if frozen_body.get("candidate_head_commit") != target or any(
            frozen_body.get(k) != freeze.get(k) for k in
            ("workflow_run_id", "task_map_generation", "plan_artifact_package_digest", "task_integration_receipt_refs")):
        raise JudgeAdmissionError("The candidate's milestone integrations differ from its frozen receipt")
    relevant = [e for e in before if e.actor == "wrc" and e.origin == "kernel" and e.causation_id == root.id
                and e.payload.get("workflow_run_id") == run and e.payload.get("software_program_ref") == root.payload["software_program_ref"]]
    bound = next((e for e in relevant if e.type == "workflow.program.candidate.bound"
                  and e.payload.get("candidate_head") == target and e.payload.get("freeze_receipt_ref") == freeze.get("freeze_receipt_ref")
                  and e.payload.get("generation_ref", {}).get("plan_package_ref", {}).get("sha256") == package
                  and e.payload["generation_ref"].get("task_map_generation") == generation
                  and e.payload["generation_ref"].get("run_contract_digest") == root.payload.get("run_contract_digest")), None)
    if not bound:
        raise JudgeAdmissionError("The final candidate has no matching software-program binding for its milestone evidence")
    prefix = before[:before.index(bound) + 1]
    positions = {e.id for e in prefix}
    for event in reversed(relevant):
        if (event.type != "workflow.program.milestones.updated" or event.payload.get("step_id")
                or event.id not in positions or event.payload.get("status") != "ready"):
            continue
        desc = event.payload["handoff_ref"]
        if desc.get("kind") != "product_milestone_handoff" or desc.get("access_scope"):
            raise JudgeAdmissionError("Invalid milestone handoff for the final Judge")
        handoff = hydrate_sidecar_ref(state, desc).payload
        if handoff.get("generation_ref") != bound.payload["generation_ref"]:
            continue
        if handoff.get("workflow_run_id") != run or handoff.get("status") != "ready" or handoff.get("supplemental_check"):
            raise JudgeAdmissionError("The candidate's milestone handoff is incomplete")
        declared = {m["milestone_id"]: (set(m["task_ids"]), set(m["journey_ids"])) for m in handoff["milestones"]}
        if len(declared) != len(handoff["milestones"]) or declared != {
                name: (set(row["task_ids"]), set(row["journey_ids"])) for name, row in expected.items()}:
            raise JudgeAdmissionError("The verified milestone handoff does not cover the formal Plan")
        stages, inputs = _inputs(state, prefix, handoff, freeze, spec, run)
        return {"handoff_event": event.id, "handoff_digest": desc["sha256"], "candidate_bound_event": bound.id,
                "frozen_candidate": target, "milestones": stages, "read_sources": inputs,
                "scope": "Use the original stage reports, rolling receipts and event times for milestone governance. "
                         "Use the frozen candidate admissions for final product claims."}
    raise JudgeAdmissionError("The frozen candidate lacks a ready milestone handoff for the current Run and Plan")
