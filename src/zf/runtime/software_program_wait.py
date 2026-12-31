"""WRC observes an approved software program without acquiring a second writer frontier."""

from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program_schema import digest
from zf.runtime.artifact_delivery_result import load_bound_run_contract
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.software_program_proposal import read_software_program
from zf.runtime.workflow_program_pipeline import (
    PipelineBindingError,
    await_task_pipeline,
    plan_generation,
)


def _invocations(events):
    from zf.runtime.workflow_program_run_binding import admitted_program_sources

    return {
        run: source
        for run, source in admitted_program_sources(events).items()
        if source.payload.get("software_program_ref")
    }


def _program(runtime, source, events):
    run_id = source.payload["workflow_run_id"]
    entry = build_run_admission_projection(events).runs.get(run_id)
    if not entry or entry.status != "running":
        return None
    admitted = next((e for e in events if e.id == entry.admitted_event_id), None)
    if (
        not admitted
        or admitted.origin != "kernel"
        or admitted.actor != "orchestrator"
        or admitted.payload.get("run_contract_digest")
        != source.payload.get("run_contract_digest")
    ):
        raise PipelineBindingError(
            "Active software program lacks its approved root Run binding"
        )
    return approved_software_program(runtime.state_dir, source)


def approved_software_program(state, source):
    """Read the immutable program through its admitted invocation and proposal."""
    contract = load_bound_run_contract(state, source.payload)
    workflow = contract["workflow"]
    ref = workflow.get("software_program_ref")
    if (
        not ref
        or ref != source.payload.get("software_program_ref")
        or workflow.get("completion_profile") != "software_delivery"
        or workflow["proposal_digest"] != source.payload["workflow_generation"]
    ):
        raise PipelineBindingError("Software program and approved Run contract differ")
    proposal = hydrate_sidecar_ref(state, workflow["proposal_ref"]).payload
    return read_software_program(
        state,
        ref,
        request_id=proposal["request_id"],
        revision=proposal["request_revision"],
        requirement_digest=proposal["requirement_spec_digest"],
    )


def _emit(runtime, events, source, kind, body):
    run_id = source.payload["workflow_run_id"]
    payload = {
        "workflow_run_id": run_id,
        "software_program_ref": source.payload["software_program_ref"],
        **body,
    }
    identity = "evt-software-program-" + digest([kind, payload])[:32]
    if not any(e.id == identity for e in events):
        runtime.event_writer.append(
            ZfEvent(
                id=identity,
                type=kind,
                actor="wrc",
                origin="kernel",
                causation_id=source.id,
                correlation_id=run_id,
                payload=payload,
            )
        )


def _resolve(runtime, source, events):
    program = _program(runtime, source, events)
    if not program:
        return {}
    run_id = source.payload["workflow_run_id"]
    current = plan_generation(
        runtime.state_dir,
        events,
        run_id,
        contract_digest=source.payload["run_contract_digest"],
    )
    if current is None:
        return {
            "status": "waiting",
            "next_owner": "planner",
            "reason": "plan_generation_pending",
        }
    from zf.runtime.software_program_revisions import root_control
    from zf.runtime.workflow_program_revisions import active_revision

    control = active_revision(
        runtime.state_dir,
        events,
        run_id,
        root_control(program),
        source.payload["run_contract_digest"],
    )
    stages = control["ir"]["instructions"]
    _emit(
        runtime,
        events,
        source,
        "workflow.program.plan.bound",
        {"step_id": stages[0]["step"], "generation_ref": current},
    )
    from zf.runtime.product_milestone_frontier import handoff

    milestones = handoff(runtime, source, events, current)
    verified = {
        m["milestone_id"]
        for m in milestones.get("milestones", [])
        if m["status"] == "verified"
    }
    for check in stages[1:-2]:
        name = check["inputs"]["list"][1]["literal"]
        if name not in {m["milestone_id"] for m in milestones.get("milestones", [])}:
            raise PipelineBindingError(
                "The approved supplemental milestone is missing from the active Plan"
            )
        if name not in verified:
            break
        receipt = handoff(
            runtime,
            source,
            runtime.event_log.read_all(),
            current,
            supplemental={
                "step_id": check["step"],
                "version": control["check_versions"][check["step"]],
                "milestone_id": name,
            },
        )
        if receipt["status"] != "ready":
            return receipt
    if milestones and milestones["status"] != "ready":
        return milestones
    outcome = await_task_pipeline(
        runtime.state_dir, events, run_id=run_id, generation_ref=current
    )
    if outcome["status"] == "ready":
        _emit(
            runtime,
            events,
            source,
            "workflow.program.candidate.bound",
            {"step_id": stages[-2]["step"], **outcome},
        )
    return outcome


def reconcile(runtime, *, candidate=None, resume_readers=False):
    events = runtime.event_log.read_all()
    sources = _invocations(events)
    if candidate is not None:
        run_id = candidate.payload.get("workflow_run_id")
        source = sources.get(run_id)
        if not source:
            return True
        sources = {run_id: source}
    for run_id, source in sources.items():
        released = None
        with locked_path(
            runtime.state_dir / "locks" / ("program-frontier-" + digest(run_id)[:24])
        ):
            events = runtime.event_log.read_all()
            try:
                outcome = _resolve(runtime, source, events)
                if candidate is not None:
                    return outcome.get("candidate_event_id") == candidate.id
                if resume_readers and outcome.get("candidate_event_id"):
                    released = next(
                        e for e in events if e.id == outcome["candidate_event_id"]
                    )
            except (ValueError, OSError, KeyError, TypeError) as exc:
                _emit(
                    runtime,
                    events,
                    source,
                    "workflow.program.blocked",
                    {"reason": str(exc)},
                )
                if candidate is not None:
                    return False
        # Native dispatch checks the software gate again. Release the per-Run lock first.
        if released is not None:
            stages = {
                s.id
                for s in runtime.config.workflow.stages
                if s.trigger == "candidate.ready"
                and s.topology == "fanout_reader"
                and runtime._fanout_stage_matches_trigger_event(s, released)
            }
            started = {
                e.payload.get("stage_id")
                for e in runtime.event_log.query(type="fanout.started")
                if e.origin == "kernel"
                and e.payload.get("trigger_event_id") == released.id
            }
            if stages - started:
                runtime._maybe_start_reader_fanout(released)
    return True
