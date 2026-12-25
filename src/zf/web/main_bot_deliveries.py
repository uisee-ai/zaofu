"""Read-only, replayable delivery facts bound to the accepted Main Agent thread."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from zf.core.events import ZfEvent
from zf.core.security.redaction import redact_text
from zf.runtime.call_result_envelope import CALL_RESULT_ENVELOPE_SCHEMA, validate_call_result_envelope
from zf.runtime.candidate_continuation import authorized_manifest
from zf.runtime.goal_completion_receipt import build_goal_completion_receipt
from zf.runtime.goal_dossier import build_goal_dossier
from zf.runtime.goal_dossier_delivery import owner_summary_from_goal_dossier
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_pipeline_contexts import latest_task_pipeline_generation_context
from zf.runtime.task_pipeline_failure_accounting import is_semantic_failure
from zf.runtime.thread_pipeline_retry import thread_runs
from zf.runtime.workflow_operation import OPERATION_EVENT_TYPES, reduce_workflow_operations
from zf.runtime.workflow_origin import workflow_origin_from_request
from zf.runtime.workflow_requests import hydrate_workflow_requirement
from zf.web.agent_runtime_db import digest_json
from zf.web.main_bot_candidate_preview import PreviewError, changed_files, preview_bundle, root_status
from zf.web.main_bot_run_status import _operation


def _text(value: Any) -> str:
    return redact_text(value)[:500] if isinstance(value, str) else ""


def _event_run(event: ZfEvent) -> str:
    return str(event.payload.get("workflow_run_id") or event.payload.get("run_id") or event.correlation_id or "")


def _bindings(events: list[ZfEvent], project: str, selected: str) -> dict[str, dict]:
    # A task, model message or caller-supplied thread ID can never assign a Run.
    threads = set()
    for event in events:
        if event.type != "workflow.invoke.accepted" or event.origin != "kernel":
            continue
        try:
            origin = workflow_origin_from_request(event.payload)
        except ValueError:
            continue
        thread = origin["thread_key"]
        if origin["project_id"] == project and thread and (not selected or selected == thread):
            threads.add(thread)
    return {run: {**binding, "thread_id": thread} for thread in threads
            for run, binding in thread_runs(events, project, thread).items()}


def _continuations(ctx, log, events: list[ZfEvent], bindings: dict) -> dict[str, str]:
    """Only an authorized immutable receipt establishes a parent-child relationship."""
    children = {}
    for event in events:
        if event.origin != "kernel" or event.type != "workflow.invoke.requested":
            continue
        ref = event.payload.get("candidate_continuation_ref")
        if not ref or not isinstance(ref, dict):
            continue
        child = _event_run(event)
        try:
            receipt = authorized_manifest(SimpleNamespace(event_log=log, state_dir=ctx.state_dir), ref, child)
            parent = receipt["manifest"]["source_run_id"]
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if parent in bindings and (child not in bindings or bindings[child]["thread_id"] == bindings[parent]["thread_id"]):
            children[parent] = child
    return children


def _result(state, ref: dict, run: str, target: str, generation: str) -> tuple[dict, list[str]]:
    """A current admitted result normally points at an envelope, not the report itself."""
    if not ref.get("sha256"):
        raise ValueError("evidence digest missing")
    source = hydrate_sidecar_ref(state, ref).payload
    if not isinstance(source, dict):
        raise ValueError("invalid completion evidence")
    paths = [ref["ref"]]
    if source.get("schema_version") == CALL_RESULT_ENVELOPE_SCHEMA:
        if validate_call_result_envelope(source) or source["execution"]["status"] != "completed":
            raise ValueError("invalid completion envelope")
        identity = source["identity"]
        if (identity.get("workflow_run_id") != run or identity.get("target_commit") not in (None, "", target)
                or identity.get("task_map_generation") not in (None, "", generation)):
            raise ValueError("envelope identity mismatch")
        control = source["control_result"]
        source = hydrate_sidecar_ref(state, control).payload
        paths.append(control["ref"])
    if not isinstance(source, dict) or source.get("workflow_run_id") != run:
        raise ValueError("evidence identity mismatch")
    if source.get("task_map_generation") not in (None, "", generation):
        raise ValueError("evidence generation mismatch")
    if ref["kind"] != "goal_claim_set" and (
        source.get("target_commit") != target or source.get("verdict") != "passed"
        or source.get("execution_status", "completed") != "completed"
    ):
        raise ValueError("evidence does not verify the target")
    return source, paths


def _complete(ctx, events: list[ZfEvent], project: str, row: dict, terminal: ZfEvent) -> dict | None:
    """Recompute the kernel's receipt and dossier checks, including stale evidence."""
    run = row["run_id"]
    if terminal.origin != "kernel" or terminal.type != "run.goal.completed":
        raise ValueError("no kernel goal completion")
    receipt = build_goal_completion_receipt(events, run_id=run, generated_at=terminal.ts, project_id=project)
    if (receipt["workflow_run_id"] != run or receipt["terminal"]["event_id"] != terminal.id
            or any(ref and ref.get("origin") != "kernel" for ref in receipt["event_refs"].values())):
        raise ValueError("untrusted completion scope")
    dossier = build_goal_dossier(ctx.state_dir, run, events=events, project_id=project)
    readiness = dossier["delivery_readiness"]
    row["readiness"] = readiness["status"]
    if readiness["status"] != "ready":
        issues = ", ".join(_text(issue.get("code")) for issue in readiness.get("issues", [])[:4])
        row["reason"] = "交付凭据尚不完整。" + issues
        return None
    summary = owner_summary_from_goal_dossier(dossier, receipt=receipt)
    software = terminal.payload.get("completion_profile") != "artifact_delivery"
    gate, candidate = receipt["completion_gate"], receipt["candidate"]
    target = gate["verified_target_commit"]
    if software and (not target or candidate["head_commit"] != target or gate["target_commit"] != target):
        raise ValueError("candidate identity mismatch")
    sources = []
    for ref in receipt["evidence_refs"]:
        if ref["kind"] not in {"candidate_verification_result", "goal_closure_result", "goal_claim_set"}:
            continue
        source, paths = _result(ctx.state_dir, ref, run, target, gate["task_map_generation"])
        sources.extend(paths)
        if ref["kind"] == "candidate_verification_result":
            row["verification_summary"] = _text(source.get("summary"))
            gaps = source.get("known_gaps") or source.get("residual_risks")
            if isinstance(gaps, list):
                row["unverified"] = [_text(gap) for gap in gaps[:10] if isinstance(gap, str)]
    row.update(status="completed", verified=software, summary=_text(summary["summary"]),
               task_counts=summary["task_counts"], claim_counts=summary["claim_counts"],
               next_action=_text(summary["next_action"]), evidence_refs=sources, commit=target,
               candidate_event_id=candidate["event_id"], stage="completed")
    if not software:
        row["preview"].update(status="unsupported", reason="此交付没有可运行的静态候选。")
        return None
    row["files"] = [_text(path) for path in changed_files(ctx.project_root, candidate["base_commit"], target)]
    try:
        bundle = preview_bundle(ctx.project_root, ctx.state_dir, target)
    except PreviewError as exc:
        row["preview"].update(status=exc.status, reason=str(exc))
        return None
    row["preview"].update(status="available", entry=bundle["entry"], digest=bundle["digest"])
    return bundle


def _replaced_readers(events: list[ZfEvent], operations: dict[str, dict], run: str) -> set[str]:
    """Match a dispatched repair to the failed reader in this Run's history."""
    from zf.web.projections.discovery_recovery import owner_discovery_retries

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


def _current_operations(events: list[ZfEvent], run: str, indexes: dict[str, int]) -> list[dict]:
    """Reduce each Run separately so an operation ID cannot cross thread boundaries."""
    # A request receipt is not an executing attempt. Do not synthesize progress
    # from elapsed time or from an obsolete operation generation.
    context = latest_task_pipeline_generation_context(events, workflow_run_id=run) or {}
    current = context.get("task_map_generation")
    reduced = reduce_workflow_operations(events, workflow_run_id=run)
    replaced = _replaced_readers(events, reduced, run)
    replaced.update(_reworked_reviews(events, reduced, indexes))
    pipeline = {}
    writers = {}
    others = []
    # The operation reducer preserves first request order. Retrying a failed
    # batch creates a new fanout ID, but retains the writer's task and stage.
    # A late terminal event from the old attempt must not win by timestamp.
    for op in reduced.values():
        if op["operation_id"] in replaced:
            continue
        if current and op["task_map_generation"] and op["task_map_generation"] != current:
            continue
        if op["operation_type"] == "fanout_writer_child" and not op["task_pipeline_stage"]:
            slot = (op["parent_stage_id"], op["task_id"], op["role_instance"], op["task_map_generation"])
            if all(slot):
                writers[slot] = op
                continue
        if not op["task_pipeline_stage"]:
            others.append(op)
            continue
        if current and op["task_map_generation"] != current:
            continue
        key = (op["task_id"], op["task_pipeline_stage"])
        if key not in pipeline or op["operation_generation"] >= pipeline[key]["operation_generation"]:
            pipeline[key] = op
    operations = [*pipeline.values(), *writers.values(), *others]
    # A shadow decision can settle after a writer starts. Keep the live
    # delivery attempt visible even while an auxiliary review is running.
    operations.sort(key=lambda op: (
        op["status"] == "running" and op["operation_type"] != "orchestrator_agent_semantic",
        op["status"] == "running",
        indexes.get(op.get("last_event_id"), -1),
    ), reverse=True)
    return operations


def _accepted_objective(ctx, accepted: ZfEvent) -> str:
    """Only use the requirement revision bound by the kernel at submission."""
    payload = accepted.payload
    if not payload.get("requirement_spec_ref"):
        return _text(payload.get("objective"))
    try:
        bound = {**payload, "revision": payload.get("request_revision")}
        return _text(hydrate_workflow_requirement(ctx.state_dir, bound).get("objective"))
    except (ValueError, TypeError, OSError):
        return ""


def _attempt_history(events: list[ZfEvent]) -> list[dict]:
    """Show the original kernel receipts, including operations no longer in the live generation."""
    history = []
    attempts: dict[str, str] = {}
    for event in events:
        if event.origin != "kernel" or event.type not in OPERATION_EVENT_TYPES:
            continue
        payload = event.payload
        key = payload.get("operation_id")
        phase = event.type.removeprefix("workflow.operation.")
        if not isinstance(key, str) or not key:
            continue
        attempt = _text(payload.get("active_attempt_id") or payload.get("attempt_id"))
        if phase in ("started", "retry_started"):
            attempts[key] = attempt
        elif phase in ("requested", "reserved"):
            continue
        history.append({
            "operation_id": _text(key), "event_id": event.id, "ts": event.ts, "state": phase,
            "task_id": _text(event.task_id or payload.get("task_id")),
            "attempt_id": attempt or attempts.get(key, ""), "reason": _text(payload.get("reason")),
        })
    return history[-48:]


def _inline_progress(row: dict, operations: list[dict], events: list[ZfEvent], indexes: dict[str, int]) -> None:
    """Only show actual operation transitions, never planned or inferred steps."""
    steps = []
    roles = set()
    # A blocked projection can still have independent active workers on a running Run.
    active = row.pop("_run_active", False)
    for op in operations:
        event_id = op["last_event_id"]
        status = op["status"]
        if status == "superseded" or any(events[indexes[eid]].origin != "kernel" for eid in op["source_event_ids"]):
            continue
        if not active and status in {"running", "reserved", "requested"}:
            continue
        role = _text(op["role_instance"])
        if op["operation_id"] == row["operation_id"]:
            if row["operation_status"] == "repair_requested":
                status = "repair_requested"
                event_id = row["progress_event_id"]
            elif row["status"] == "blocked" and status == "settled":
                status = "blocked"
        if status == "running" and role and op["active_attempt_id"] and (op["started_event_id"] or op["retry_count"]):
            roles.add(role)
        steps.append({
            "operation_id": op["operation_id"], "event_id": event_id,
            "task_id": _text(op["task_id"]), "role": role, "status": status,
            "stage": _text(op["task_pipeline_stage"] or op["operation_type"]),
            "attempt_id": _text(op.get("active_attempt_id")), "reason": _text(op.get("reason")),
            "generation": op.get("operation_generation"),
        })
    steps.sort(key=lambda step: indexes[step["event_id"]])
    row.update(steps=steps[-24:], steps_total=len(steps), active_roles=sorted(roles))


def _in_progress(ctx, log, events, project, row, operations, indexes) -> None:
    rows = [_operation(ctx, log, project, row["thread_id"], events, op, {}) for op in operations]
    row["files"] = list(dict.fromkeys(f for worker in rows for f in worker["files"]))[:50]
    row["commit"] = next((w["commit"] for w in rows if w["commit"] and w["verdict"] == "passed"), "")
    row["evidence_refs"] = [w["evidence_ref"] for w in rows if w["evidence_ref"]][:25]
    if not rows:
        if row["status"] == "running":
            row.update(stage="accepted", operation_status="accepted")
        return
    latest = rows[0]
    row.update(operation_task_id=latest["task_id"], stage=latest["stage"], role=latest["role"], operation_status=latest["status"],
               attempt_id=latest["attempt_id"], operation_id=latest["operation_id"],
               progress_event_id=latest["event_id"])
    if row["status"] != "running":
        return
    if latest.get("retry", {}).get("status") == "already_requested":
        row.update(stage="retry_requested", operation_status="requested",
                   progress_event_id=latest["retry"]["event_id"])
        return
    worker = next((w for w in rows if (w["failed"] or w["status"] == "suspended")
                   and w.get("retry", {}).get("status") != "already_requested"), None)
    if not worker and latest["status"] == "running":
        op = operations[0]
        # A correction is part of this attempt. Ignore late requests for an older binding.
        for event in reversed(events[indexes.get(latest["event_id"], -1) + 1:]):
            payload = event.payload
            if (event.origin != "kernel" or _event_run(event) != row["run_id"]
                    or payload.get("operation_id") != latest["operation_id"]
                    or not op.get("request_hash") or payload.get("request_hash") != op["request_hash"]):
                continue
            if event.type == "workflow.call.result.repair.requested":
                count, cap = payload.get("repair_round"), payload.get("repair_cap")
                if type(count) is int and type(cap) is int and 0 < count <= cap:
                    row.update(operation_status="repair_requested", progress_event_id=event.id,
                               repair_round=count, repair_cap=cap)
                break
            if event.type.startswith("workflow.call.result."):
                break
    if worker:
        reason = worker.get("blocked") or worker["reason"]
        row.update(status="blocked", reason=_text(reason), role=worker["role"], stage=worker["stage"],
                   operation_task_id=worker["task_id"], operation_verdict=_text(worker["verdict"]),
                   operation_id=worker["operation_id"], operation_status=worker["status"],
                   attempt_id=worker["attempt_id"], progress_event_id=worker["event_id"])
        retry = worker.get("retry")
        if retry and retry["status"] == "preview":
            row["retry"] = retry
        else:
            row["next_action"] = "请维护者核对原始操作、派发身份与验证材料。"


def delivery_feed(ctx, log, project: str, *, thread: str = "", selected_run: str = "",
                  operator: bool = False) -> tuple[dict, dict | None]:
    """Return immutable card identities and, only for a selected Run, the validated bundle."""
    raw = log.read_all()
    # Identical replay is idempotent. Never resolve conflicting copies by arrival time.
    by_id: dict[str, ZfEvent] = {}
    for event in raw:
        if event.id in by_id and event != by_id[event.id]:
            raise ValueError("conflicting event identity")
        by_id[event.id] = event
    events = list(by_id.values())
    indexes = {event.id: i for i, event in enumerate(events)}
    bindings = _bindings(events, project, thread)
    children = _continuations(ctx, log, events, bindings)
    parents = {child: parent for parent, child in children.items()}
    admission = build_run_admission_projection(events)
    # Legacy operation rows without origin still participate in recovery. Only
    # kernel-authored transitions are eligible for the inline activity view.
    run_events: dict[str, list[ZfEvent]] = {run: [] for run in bindings}
    plans: dict[str, str] = {}
    for event in events:
        run = _event_run(event)
        if (not selected_run and run in run_events and event.origin == "kernel"
                and event.type == "fanout.child.completed" and event.payload.get("role_instance") == "planner"
                and event.payload.get("semantic_verdict") == "passed"):
            report = event.payload.get("report")
            if isinstance(report, dict):
                ref, body = report.get("plan_artifact_ref"), report.get("plan_md")
                if isinstance(ref, str) and ref.startswith("docs/plans/") and isinstance(body, str):
                    plans[ref] = body
        if run in run_events and event.origin in {"kernel", ""}:
            run_events[run].append(event)
    rows = []
    selected_bundle = None
    for run, binding in bindings.items():
        if selected_run and run != selected_run:
            continue
        accepted = by_id[binding["event_id"]]
        entry = admission.runs.get(run)
        terminal = by_id.get(entry.terminal_event_id) if entry and entry.terminal else None
        current = terminal or accepted
        status = entry.status if entry else "unconfirmed"
        row = {
            "id": digest_json([project, binding["thread_id"], run, current.id]),
            "thread_id": binding["thread_id"], "run_id": run, "request_id": binding["request_id"],
            "task_id": accepted.task_id or accepted.payload.get("task_id") or "",
            "event_id": current.id, "ts": current.ts, "stage": "", "operation_status": "",
            "operation_id": "", "attempt_id": "", "progress_event_id": "", "role": "",
            "status": status if status in {"running", "paused", "blocked", "failed", "cancelled"} else "unconfirmed",
            "summary": "", "reason": _text(terminal.payload.get("reason")) if terminal else "",
            "commit": "", "files": [], "verified": False, "verification_summary": "",
            "readiness": "unknown", "unverified": [], "evidence_refs": [], "next_action": "",
            "preview": {"status": "unavailable", "entry": "", "digest": "", "reason": ""},
            "candidate_event_id": "", "parent_run_id": parents.get(run, ""),
            "continuation_run_id": children.get(run, ""), "can_continue": False,
        }
        row["_run_active"] = status == "running"
        row["history"] = _attempt_history(run_events[run])
        row["objective"] = _accepted_objective(ctx, accepted)
        operations = _current_operations(run_events[run], run, indexes)
        if status == "completed":
            try:
                if not terminal:
                    raise ValueError("missing terminal")
                bundle = _complete(ctx, events, project, row, terminal)
                if run == selected_run:
                    selected_bundle = bundle
            except (ValueError, OSError, RuntimeError, KeyError, TypeError):
                row.update(status="unconfirmed", verified=False, readiness="unknown",
                           reason="无法核实同一运行的完成凭据或验证材料，请核对原始记录。")
        else:
            _in_progress(ctx, log, events, project, row, operations, indexes)
            if terminal and terminal.origin == "kernel" and status in {"cancelled", "failed"}:
                candidate = next((event for event in reversed(events[:indexes[terminal.id]])
                                  if event.type == "candidate.ready" and _event_run(event) == run), None)
                if (candidate and candidate.origin == "kernel" and candidate.payload.get("status") == "frozen"
                        and candidate.payload.get("schema_version") == "candidate-freeze-receipt.v1"
                        and not candidate.payload.get("candidate_continuation_ref")):
                    row.update(candidate_event_id=candidate.id, commit=candidate.payload.get("candidate_head_commit", ""),
                               can_continue=operator and run not in children)
        if row["status"] in {"failed", "cancelled"} and not row["continuation_run_id"]:
            if not row["candidate_event_id"]:
                row["next_action"] = "原运行已终止，没有可接续的冻结候选。请负责人核对已有改动，再决定是否新建需求。"
            elif not operator:
                row["next_action"] = "请项目操作员核对冻结候选和接续条件。"
        elif row["status"] == "paused":
            row["next_action"] = "运行已暂停，请负责人核对原运行的暂停原因。"
        _inline_progress(row, operations, events, indexes)
        rows.append(row)
    rows.sort(key=lambda row: indexes[row["event_id"]], reverse=True)
    return {
        "project_id": project, "sequence": len(raw), "items": rows,
        "root": root_status(ctx.project_root, ctx.state_dir, plans=plans) if not selected_run else {},
    }, selected_bundle
