"""Resolve user-originated invocations through the kernel admission that accepted them."""


def admitted_program_sources(events):
    invocations = {e.id: e for e in events if e.type == "workflow.invoke.requested"}
    roots = {}
    for event in events:
        if (
            event.type != "run.admission.admitted"
            or event.origin != "kernel"
            or event.actor != "orchestrator"
        ):
            continue
        p = event.payload
        run = p.get("workflow_run_id")
        source = invocations.get(p.get("source_event_id"))
        if (
            run
            and source
            and source.id == event.causation_id
            and source.payload.get("workflow_run_id") == run
            and p.get("run_contract_digest")
            and source.payload.get("run_contract_digest") == p["run_contract_digest"]
        ):
            roots[run] = source
    return roots
