"""Prove a reader's exact plan admission incident has recovered."""
from zf.core.events.model import ZfEvent
from zf.runtime.plan_artifact_package import (
    admitted_plan_artifact_package_for_generation,
    reduce_plan_artifact_packages,
)


def admitted_discovery_gap(
    events: list[ZfEvent], source: ZfEvent, trigger: ZfEvent | None = None,
) -> ZfEvent | None:
    """Recognize a gap admitted before an automatic retry of the same discovery failure."""
    data = source.payload
    run, head = data.get("workflow_run_id"), data.get("candidate_head_commit")
    epoch = data.get("stage_replan_generation")
    if (source.type != "flow.discovery.failed" or source.origin != "kernel" or not run
            or not epoch or not head or not data.get("task_map_generation")):
        return None
    if trigger and (trigger.type != "flow.discovery.requested" or trigger.origin != "kernel"
                    or trigger.causation_id != source.id or trigger.payload.get("rework_of") != source.id
                    or trigger.payload.get("stage_replan_generation") != epoch
                    or trigger.payload.get("candidate_head_commit") != head
                    or trigger.payload.get("workflow_run_id") != run):
        return None

    trusted = [e for e in events if e.origin == "kernel"]
    gaps, maps, admissions = set(), {}, {}
    seen = False
    for event in trusted:
        if trigger and event.id == trigger.id:
            break
        if event.id == source.id:
            seen = True
            continue
        if not seen:
            continue
        p = event.payload
        if event.type == "task_map.admitted" and p.get("workflow_run_id", run) == run:
            ready = maps.get(str(p.get("trigger_event_id")))
            if (ready and p.get("schema_version") == "task-map.admission.v1"
                    and all(p.get(k) and p[k] == ready.payload.get(k) for k in ("task_map_digest", "task_map_ref"))):
                admissions[event.id] = (event, ready)
            continue
        if p.get("workflow_run_id") != run:
            continue
        if (event.type == "flow.gap_plan.ready" and event.causation_id == source.id
                and p.get("source_event_id") == source.id and p.get("source") == "flow_discovery_bridge"
                and p.get("candidate_head_commit") == head and p.get("task_map_generation") == data["task_map_generation"]
                and p.get("stage_replan_generation", epoch) == epoch):
            gaps.add(event.id)
        elif (event.type == "task_map.ready" and str(p.get("source_event_id")) in gaps
              and p.get("source") == "gap_plan_bridge" and p.get("gap_event_type") == "flow.gap_plan.ready"
              and p.get("candidate_head_commit") == head and p.get("resume_scope") == "gap_tasks_only"
              and p.get("supersedes_task_map_generation") == data["task_map_generation"]):
            maps[event.id] = event
        elif (event.type == "task.pipeline.generation.admitted" and p.get("schema_version") == "task-pipeline-generation.v1"
              and str(p.get("task_map_admitted_event_id")) in admissions):
            admitted, ready = admissions[str(p["task_map_admitted_event_id"])]
            keys = ("task_map_generation", "task_map_ref", "task_map_digest")
            if p.get("trigger_event_id") != ready.id or not all(p.get(k) and p[k] == ready.payload.get(k) for k in keys):
                continue
            if trigger and not all(p.get(k) and trigger.payload.get(k) == p[k] for k in
                                   (*keys, "plan_artifact_package_ref", "plan_artifact_package_digest")):
                continue
            package = admitted_plan_artifact_package_for_generation(
                reduce_plan_artifact_packages(trusted, workflow_run_id=run), task_map_generation=p["task_map_generation"])
            if (package and p.get("plan_artifact_package_ref") and p.get("plan_artifact_package_digest")
                    and package.get("package_ref") == p.get("plan_artifact_package_ref")
                    and package.get("package_digest") == p.get("plan_artifact_package_digest")):
                return admitted
    return None


def recovered_plan_admission(
    events: list[ZfEvent], *, source: ZfEvent, trigger: ZfEvent, workflow_run_id: str,
) -> ZfEvent | None:
    incident = str(trigger.payload.get('plan_admission_incident_id') or '')
    digest = str(source.payload.get('task_map_digest') or '')
    ref = str(source.payload.get('task_map_ref') or '')
    if (not incident or not ref or not digest or source.type != 'task_map.ready'
            or source.origin != 'kernel'):
        return None
    trusted = [event for event in events if event.origin == 'kernel']
    projection = None
    for admitted in trusted:
        p = admitted.payload
        if (admitted.type != 'task_map.admitted'
                or p.get('schema_version') != 'task-map.admission.v1'
                or p.get('plan_admission_incident_id') != incident
                or p.get('trigger_event_id') != source.id
                or p.get('task_map_ref') != ref or p.get('task_map_digest') != digest):
            continue
        for generation in trusted:
            g = generation.payload
            if (generation.type != 'task.pipeline.generation.admitted'
                    or g.get('schema_version') != 'task-pipeline-generation.v1'
                    or g.get('workflow_run_id') != workflow_run_id
                    or g.get('task_map_admitted_event_id') != admitted.id
                    or g.get('trigger_event_id') != source.id
                    or not all(g.get(key) for key in ('task_map_generation',
                              'plan_artifact_package_ref', 'plan_artifact_package_digest'))):
                continue
            # Writer/WRC admission can precede a later package rejection. Only
            # the package reducer can prove a subsequent valid readmission.
            if projection is None:
                projection = reduce_plan_artifact_packages(trusted, workflow_run_id=workflow_run_id)
            package = admitted_plan_artifact_package_for_generation(
                projection, task_map_generation=str(g.get('task_map_generation') or ''))
            if (package and package.get('package_ref') == g.get('plan_artifact_package_ref')
                    and package.get('package_digest') == g.get('plan_artifact_package_digest')):
                return admitted
    return None
