"""Read-only workflow activity for kernel status, the workbench and delivery views."""

from zf.core.events import ZfEvent
from zf.runtime.recovery_case import build_recovery_case_projection
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.task_pipeline_contexts import (
    TASK_PIPELINE_GENERATION_ADMITTED,
    TASK_PIPELINE_GENERATION_SCHEMA,
    admitted_workflow_versions,
    task_pipeline_generation_contexts,
)
from zf.runtime.task_pipeline_failure_accounting import is_semantic_failure
from zf.runtime.workflow_operation import reduce_workflow_operations


def _replaced_readers(events: list[ZfEvent], operations: dict[str, dict], run: str) -> set[str]:
    """Match a dispatched repair to the failed reader in this Run's history."""
    from zf.runtime.discovery_recovery import owner_discovery_retries

    failures = {}
    dispatched = {}
    discovery_retries = owner_discovery_retries(events, run)
    replaced = set()
    for event in events:
        if event.origin != "kernel":
            continue
        data = event.payload
        if event.type == "flow.discovery.requested":
            failure = failures.get(str(event.causation_id or ""))
            if (failure and failure.type == "flow.discovery.failed"
                    and data.get("rework_of") == failure.id
                    and type(data.get("rework_attempt")) is int and data["rework_attempt"] > 0):
                discovery_retries[event.id] = (event, failure)
            continue
        if event.type != "fanout.child.dispatched" and not event.type.endswith(".failed"):
            continue
        stage, fanout = data.get("stage_id"), data.get("fanout_id")
        if not all(isinstance(s, str) and s for s in (stage, fanout)):
            continue
        if event.type.endswith(".failed") and event.type != "fanout.child.failed":
            failures[event.id] = event
        if event.type != "fanout.child.dispatched":
            continue
        slot = tuple(data.get(k) for k in ("task_id", "role_instance", "child_id"))
        operation = data.get("operation_id")
        if not all(isinstance(s, str) and s for s in (*slot, operation)):
            continue
        op = operations.get(operation)
        if (not op or op["operation_type"] != "fanout_reader_child"
                or (op["task_id"], op["role_instance"], op["parent_stage_id"]) != (*slot[:2], stage)):
            continue
        previous = dispatched.get((stage, fanout, slot))
        if previous and _same_reader_rebuild(previous, event, op, operations):
            replaced.add(previous.payload["operation_id"])
        dispatched[stage, fanout, slot] = event
        source = failures.get(str(data.get("stage_replan_generation_source_event_id") or ""))
        retry = discovery_retries.get(str(event.causation_id or ""))
        if retry:
            source = retry[1]
        elif not data.get("stage_replan_generation"):
            continue
        if not source or source.payload["stage_id"] != stage:
            continue
        prior = dispatched.get((stage, source.payload["fanout_id"], slot))
        if not prior or (retry and not _same_discovery_retry(prior, source, retry[0], event, op)):
            continue
        old = prior.payload["operation_id"]
        if old and old != operation:
            replaced.add(old)
    return replaced


def _same_reader_rebuild(previous: ZfEvent, current: ZfEvent, op: dict, operations: dict[str, dict]) -> bool:
    """Retire only the failed call replaced by a fresh delivery in this Reader slot."""
    old, new = previous.payload, current.payload
    prior = operations[old["operation_id"]]
    if (not operation_failed(prior) or previous.id != current.causation_id
            or not old.get("run_id") or new.get("retry_of_run_id") != old["run_id"]
            or not new.get("run_id") or new["run_id"] == old["run_id"]
            or not op.get("started_event_id") or op.get("dispatch_id") != new["run_id"]
            or op.get("parent_operation_id") != old["operation_id"]
            or op["operation_id"] == old["operation_id"]
            or op.get("task_map_generation") != prior.get("task_map_generation")):
        return False
    # The outer attempt can be a transport retry. The nested delivery is
    # bound to the durable operation and the original candidate.
    call, parent = new.get("payload"), old.get("payload")
    if not isinstance(call, dict) or not isinstance(parent, dict):
        return False
    return (call.get("retry_of_operation_id") == old["operation_id"]
            and call.get("target_commit") == parent.get("target_commit")
            and all(item.get("request_hash") and item.get("attempt_id")
                    and item.get("operation_id") == operation["operation_id"]
                    and item.get("request_hash") == operation.get("request_hash")
                    and item.get("attempt_id") == operation.get("active_attempt_id")
                    and item.get("task_map_generation", "") == operation.get("task_map_generation", "")
                    for item, operation in ((call, op), (parent, prior))))


def _same_discovery_retry(prior: ZfEvent, failure: ZfEvent, request: ZfEvent, current: ZfEvent, op: dict) -> bool:
    """Require a dispatched retry of the same frozen candidate and reader slot."""
    data = current.payload
    commit, generation = data.get("target_commit"), data.get("task_map_generation")
    return bool(
        commit and generation and data.get("fanout_id") != prior.payload.get("fanout_id")
        and data.get("rework_of") == request.payload.get("rework_of")
        and data.get("stage_replan_generation") == request.payload.get("stage_replan_generation")
        and data.get("stage_replan_generation_source_event_id") == request.payload.get("stage_replan_generation_source_event_id")
        and data.get("rework_attempt") == request.payload["rework_attempt"]
        and prior.payload.get("target_commit") == commit
        and failure.payload.get("candidate_head_commit") == request.payload.get("candidate_head_commit") == commit
        and all(e.payload.get("task_map_generation") == generation for e in (prior, failure, request))
        and op.get("task_map_generation") == generation and op.get("started_event_id")
        and op.get("active_attempt_id") and op["active_attempt_id"] == data.get("attempt_id")
    )


def _reworked_reviews(events: list[ZfEvent], operations: dict[str, dict], indexes: dict[str, int]) -> set[str]:
    """A dispatched implementation consumes the preceding generation's review feedback."""
    def slot(op: dict, generation: int) -> tuple:
        return op["task_id"], op["task_map_generation"], op["pipeline_key"], generation

    dispatched = {}
    for event in events:
        if event.type != "task.pipeline.stage.dispatched" or event.origin != "kernel":
            continue
        data = event.payload
        feedback = data.get("rework_feedback")
        if data.get("task_pipeline_stage") != "impl" or not isinstance(feedback, list) or not feedback:
            continue
        impl = operations.get(str(data.get("operation_id") or ""))
        if (not impl or impl["operation_type"] != "task-stage" or not impl["started_event_id"]
                or impl["operation_generation"] < 2
                or not impl["active_attempt_id"] or impl["active_attempt_id"] != data.get("attempt_id")
                or any(not impl[k] or impl[k] != data.get(k) for k in (
                    "task_id", "task_map_generation", "pipeline_key", "operation_generation",
                    "task_pipeline_stage", "role_instance"))):
            continue
        dispatched[slot(impl, impl["operation_generation"])] = indexes[event.id]

    return {
        op["operation_id"] for op in operations.values()
        if (op["task_pipeline_stage"] == "verify"
            or (op["task_pipeline_stage"] == "acceptance_review" and op["semantic_verdict"] == "revise"))
        and op["operation_type"] == "task-stage" and is_semantic_failure(op)
        and 0 <= indexes.get(op["call_result_admitted_event_id"], -1)
        < dispatched.get(slot(op, op["operation_generation"] + 1), -1)
    }


def _task_generations(events: list[ZfEvent], run: str, indexes: dict[str, int]) -> dict[str, str] | None:
    """Keep independently admitted Tasks across partial replans in this Run."""
    admissions = []
    retired = {}
    for event in events:
        if event.origin != "kernel":
            continue
        data = event.payload
        if event.type == TASK_PIPELINE_GENERATION_ADMITTED:
            if data.get("workflow_run_id") != run or not data.get("task_map_generation"):
                continue
            tasks = data.get("task_ids")
            if (data.get("schema_version") != TASK_PIPELINE_GENERATION_SCHEMA
                    or not isinstance(tasks, list) or not tasks):
                # An unscoped legacy admission fences the whole Run.
                admissions.clear()
            else:
                admissions.append(event)
        elif event.type == "task.status_changed" and data.get("source") == "plan_completion_reuse":
            admissions.append(event)
        elif event.type in {"task.done", "task.cancelled"} or (
            event.type == "task.superseded" and data.get("status") == "cancelled"
        ):
            task = event.task_id or data.get("task_id")
            retired[task, data.get("task_map_generation") or ""] = indexes[event.id]

    contexts = task_pipeline_generation_contexts(admissions)
    if not contexts:
        return None
    generations = {}
    for task, context in contexts.items():
        generation = context["task_map_generation"]
        terminal = max(retired.get((task, generation), -1), retired.get((task, ""), -1))
        if not context.get("completion_reuse_ref") and terminal < indexes[context["generation_admitted_event_id"]]:
            generations[task] = generation
    return generations


def _current_operations(events: list[ZfEvent], run: str, indexes: dict[str, int], current: str) -> list[dict]:
    """Reduce each Run separately so an operation ID cannot cross thread boundaries."""
    # A request receipt is not an executing attempt. Do not synthesize progress
    # from elapsed time or from an obsolete operation generation.
    reduced = reduce_workflow_operations(events, workflow_run_id=run)
    replaced = _replaced_readers(events, reduced, run)
    replaced.update(_reworked_reviews(events, reduced, indexes))
    generations = _task_generations(events, run, indexes) if current else None
    pipeline = {}
    writers = {}
    others = []
    # The operation reducer preserves first request order. Retrying a failed
    # batch creates a new fanout ID, but retains the writer's task and stage.
    # A late terminal event from the old attempt must not win by timestamp.
    for op in reduced.values():
        if op["operation_id"] in replaced:
            continue
        if op["task_pipeline_stage"]:
            expected = current if generations is None else generations.get(op["task_id"])
            # Keep settled steps of the current map in delivery history.
            if op["status"] == "settled" and expected is None:
                expected = current
            if current and op["task_map_generation"] != expected:
                continue
        elif current and op["task_map_generation"] and op["task_map_generation"] != current:
            continue
        if op["operation_type"] == "fanout_writer_child" and not op["task_pipeline_stage"]:
            slot = (op["parent_stage_id"], op["task_id"], op["role_instance"], op["task_map_generation"])
            if all(slot):
                writers[slot] = op
                continue
        if not op["task_pipeline_stage"]:
            others.append(op)
            continue
        key = (op["task_id"], op["task_pipeline_stage"])
        if key not in pipeline or op["operation_generation"] >= pipeline[key]["operation_generation"]:
            pipeline[key] = op
    # Filter after choosing the newest operation so a superseded attempt
    # cannot make an older operation for the same stage visible again.
    superseded = {
        (event.task_id or event.payload.get("task_id"), event.payload.get("operation_id"), event.payload["attempt_id"])
        for event in events if event.origin == "kernel" and event.type == "task.attempt.superseded"
        and event.payload.get("attempt_id")
    }
    operations = [
        op for op in pipeline.values()
        if op["status"] != "running" or (op["task_id"], op["operation_id"], op["active_attempt_id"]) not in superseded
    ]
    operations.extend(writers.values())
    operations.extend(others)
    # A shadow decision can settle after a writer starts. Keep the live
    # delivery attempt visible even while an auxiliary review is running.
    operations.sort(key=lambda op: (
        op["status"] == "running" and op["operation_type"] != "orchestrator_agent_semantic",
        op["status"] == "running",
        indexes.get(op.get("last_event_id"), -1),
    ), reverse=True)
    return operations


def operation_failed(op: dict) -> bool:
    if op["status"] in {"superseded", "cancelled"}:
        return False
    return op["status"] in {"failed", "blocked", "interrupted"} or op["semantic_verdict"] in {
        "failed", "blocked", "rejected", "abstained", "reject", "revise",
    }


def project_workflow_activity(events: list[ZfEvent], run: str, *, admission=None) -> tuple[dict, list[dict]]:
    """Separate dispatch authority from live work, independent blockers and recovery."""
    from zf.runtime.candidate_anchor_owner_wait import CandidateAnchorWaits
    from zf.runtime.workflow_owner_wait import owner_waits
    from zf.runtime.thread_pipeline_retry import _receipt

    scoped = [e for e in events if e.origin in {"kernel", ""} and run
              and (e.payload.get("workflow_run_id") or e.payload.get("run_id") or e.correlation_id) == run]
    entry = (admission or build_run_admission_projection(scoped)).runs.get(run)
    status = entry.status if entry else "unconfirmed"
    indexes = {e.id: i for i, e in enumerate(scoped)}
    generation = admitted_workflow_versions(scoped).get(run, "")
    operations = _current_operations(scoped, run, indexes, generation)
    active, blocked, retry = [], [], []
    if status == "running":
        for op in operations:
            key = op["operation_id"]
            if (operation_failed(op) or op["status"] in {"suspended", "superseded"}):
                if _receipt(scoped, key, op["task_pipeline_stage"]):
                    retry.append(key)
                elif op["status"] != "superseded":
                    blocked.append(key)
            elif (op["status"] == "running" and op["active_attempt_id"]
                  and (op["started_event_id"] or op["retry_count"])
                  and op["operation_type"] != "orchestrator_agent_semantic"
                  and all(scoped[indexes[eid]].origin == "kernel" for eid in op["source_event_ids"])):
                active.append(key)

    # Review submissions are observations. Their matching kernel receipts prove
    # application. Never project a worker-supplied recovery case as authority.
    cases = build_recovery_case_projection(
        e for e in scoped if e.origin == "kernel" or (
            e.type == "orchestrator.semantic.decision.submitted" and not e.payload.get("recovery_case_id"))
    )["cases"]
    # Delivered advice remains auditable until the next controlled action.
    recovering = [c["recovery_case_id"] for c in cases
                  if c["status"] in {"action_planned", "applied", "diagnosing", "verifying"}
                  and not c.get("diagnosis_delivered_event_id")]
    waits = (owner_waits(events, run_id=run, admission=admission)
             if status in {"running", "paused"} and any(
                 e.type in {"human.escalate", "provider.failure.detected"} for e in scoped) else [])
    held = {m["operation_id"] for w in waits for m in w.get("provider", {}).get("members", [])}
    if held:
        active = [key for key in active if key not in held]
        blocked.extend(sorted(held.difference(blocked)))
        for op in operations:
            if op["operation_id"] in held:
                op["provider_wait"] = True
    phase = status
    if status == "running":
        if active:
            phase = "running"
        elif waits:
            phase = "waiting_human"
        elif any(c.get("recovery_status") in {"approved", "executing"}
                 and c["recovery_case_id"] in recovering for c in cases):
            phase = "recovering"
        elif any(e.type == "human.escalate" for e in scoped) and CandidateAnchorWaits(events).run_waiting(run):
            phase = "waiting_human"
        elif recovering or retry:
            phase = "recovering"
        elif blocked:
            phase = "blocked"
        else:
            phase = "waiting"
    if status == "running" and held and not active:
        automatic = all(w.get("provider") and all(
            m["state"] in {"requested", "checking"} or (m["state"] == "waiting" and w["provider"]["auto_retry"])
            for m in w["provider"]["members"]) for w in waits)
        phase = "recovering" if automatic else "waiting_human"
    return {**({"owner_waits": waits} if waits else {}), "phase": phase, "admission": status, "task_map_generation": generation, "active_operation_ids": active,
            "blocked_operation_ids": blocked, "retry_operation_ids": retry,
            "recovery_case_ids": recovering if status == "running" else []}, operations
