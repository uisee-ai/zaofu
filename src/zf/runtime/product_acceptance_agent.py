"""Evaluate the independent Reader's measurements on the frozen product."""

import json
import math
from pathlib import Path
from urllib.parse import urlsplit

from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
from zf.runtime.product_preview import preview_scope_conflict


def _require(condition, message):
    if not condition:
        raise ValueError("Independent product acceptance requires " + message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _number(value):
    return type(value) in (int, float) and 0 < value < math.inf


def check_policy(spec: dict) -> dict:
    policy = spec.get("independent_checks")
    _require(isinstance(policy, dict), "independent_checks in the admitted spec")
    _require(any(e["entrypoint_id"] == policy.get("entrypoint_id") for e in spec["entrypoints"]),
             "a declared product entrypoint")
    _require(any(j["journey_id"] == policy.get("journey_id") and j.get("mandatory", True)
                 for j in spec["user_journeys"]), "a mandatory journey")
    modules = policy.get("modules")
    _require(isinstance(modules, list) and len(modules) >= 2 and all(map(_text, modules))
             and len(set(modules)) == len(modules), "an ordered cross-module path")
    _require(policy.get("resource_scope") in ("tenant", "process"), "a resource scope")
    _require(_text(policy.get("metric")) and _number(policy.get("p95_budget_ms"))
             and type(policy.get("min_samples")) is int and policy["min_samples"] >= 3,
             "a named latency metric, positive p95 budget and sample minimum")
    if _text(policy.get("browser_url")):
        url = urlsplit(policy["browser_url"])
        _require(url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
                 and _text(policy.get("visible_result")), "a browser URL and final visible result")
    else:
        _require(_text(policy.get("browser_not_applicable")) and not any(
            a.get("observation_kind") in ("dom", "interaction", "visual")
            for j in spec["user_journeys"] for a in j["assertions"]), "agent-browser for UI journeys")
    return policy


def _invocation(events, run: str) -> dict:
    from zf.core.events.model import ZfEvent

    records = (ZfEvent.from_dict(e) if isinstance(e, dict) else e for e in events)
    return next((e.payload for e in records if e.type == "workflow.invoke.accepted"
                 and e.origin == "kernel" and e.payload.get("workflow_run_id") == run), {})


def _check_preview(spec: dict, binding: dict, state_dir: Path | None) -> None:
    from zf.runtime.plan_candidate_commands import bound_container_commands

    commands = bound_container_commands({}, binding, state_dir) if binding and state_dir else []
    if conflict := preview_scope_conflict(spec, container_commands=commands):
        raise ValueError(conflict)


def check_plan_policy(spec: dict, state_dir: Path | None, run: str, *, events=None,
                      boundary_task_map=None) -> None:
    """Bind both producer preflight and package admission to the same confirmed revision."""
    from zf.core.events.log import EventLog
    from zf.runtime.artifact_context_events import artifact_context_events
    from zf.runtime.plan_requirement_amendment import current_owner_amendment
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.workflow_acceptance_budget import approved_budget_ms
    from zf.runtime.workflow_requests import hydrate_workflow_requirement

    policy = check_policy(spec)
    if boundary_task_map is not None:
        from zf.runtime.product_boundary_cases import validate_boundary_plan
        validate_boundary_plan(policy, boundary_task_map)
    if state_dir is None or not run:
        _check_preview(spec, {}, None)
        return
    if events is None:
        events = artifact_context_events(EventLog(state_dir / "events.jsonl"))
    else:
        events = list(events)
    binding = _invocation(events, run)
    if policy.get("browser_url"):
        _check_preview(spec, binding, state_dir)
    amendment = current_owner_amendment(state_dir, run, events=events)
    if amendment:
        requirement = hydrate_sidecar_ref(state_dir, amendment["requirement"]).payload
    else:
        if not binding or not binding.get("requirement_spec_digest"):
            return  # Direct document runs have no versioned Workflow Requirement.
        requirement = hydrate_workflow_requirement(state_dir, {**binding, "revision": binding.get("request_revision")})
    _require(policy["p95_budget_ms"] == approved_budget_ms(requirement),
             "p95_budget_ms equal to the limit in the approved Requirement")


def check_template(spec: dict, operation_id: str, attempt_id: str) -> dict:
    """Expose the exact policy and empty result fields in the attempt's scratch."""
    policy = check_policy(spec)
    body = {
        "operation_id": operation_id, "attempt_id": attempt_id, "journey_id": policy["journey_id"],
        "entrypoint_id": policy["entrypoint_id"],
        "isolation": {"scope": policy["resource_scope"], "principals": [], "resources": [],
                      "owner_access": None, "cross_access": None, "before": None, "live": None,
                      "after_idle": None, "observation": ""},
        "performance": {"metric": policy["metric"], "samples_ms": []},
        "trace": [{"module": module, "trace_id": "", "observation": ""} for module in policy["modules"]],
    }
    if "boundary_cases" in policy:
        body["boundary_results"] = [{"case_id": case["case_id"], "actual": ""}
                                    for case in policy["boundary_cases"]]
    if policy.get("browser_url"):
        body["browser"] = {"runner": "agent-browser", "url": "", "action": "", "visible_text": "",
                           "reloaded": None}
    return body


def validate_independent_checks(report: dict, spec: dict, operation: dict, expected: dict, *,
                                state_dir: Path, events) -> None:
    """Check measured results against Plan-owned constraints and the kernel's active attempt."""
    policy = check_policy(spec)
    events = list(events)
    identity = operation.get("result_identity") or {}
    _require(all(value and value == (identity.get(key) or operation.get(key)) for key, value in expected.items()
                 if key in ("workflow_run_id", "task_map_generation", "candidate_ref", "target_commit")),
             "the dispatched Run, generation and Candidate")
    checks = report.get("independent_checks")
    _require(isinstance(checks, dict) and operation.get("role_instance") == PRODUCT_AGENT
             and checks.get("operation_id") == operation.get("operation_id") and _text(checks.get("operation_id"))
             and checks.get("attempt_id") == operation.get("active_attempt_id") and _text(checks.get("attempt_id")),
             "measurements from this product Reader attempt")
    _require(all(checks.get(k) == policy[k] for k in ("journey_id", "entrypoint_id"))
             and all(j.get("status") == "passed" and all(a.get("status") == "passed"
                     for a in j.get("assertion_results", []))
                     for j in report["journey_results"] if j["journey_id"] == policy["journey_id"]),
             "the planned journey without waived assertions")
    if policy.get("browser_url"):
        _check_preview(spec, _invocation(events, expected["workflow_run_id"]), state_dir)
        browser = checks.get("browser")
        _require(isinstance(browser, dict) and browser.get("runner") == "agent-browser"
                 and browser.get("url") == policy["browser_url"] and browser.get("reloaded") is False
                 and _text(browser.get("action")) and _text(browser.get("visible_text"))
                 and policy["visible_result"] in browser["visible_text"], "the visible browser result before reload")
    isolation = checks.get("isolation")
    _require(isinstance(isolation, dict) and isolation.get("scope") == policy["resource_scope"]
             and isolation.get("owner_access") is True and isolation.get("cross_access") is False
             and _text(isolation.get("observation")), "owner access and denied cross-access")
    for name in ("principals", "resources"):
        pair = isolation.get(name)
        _require(isinstance(pair, list) and len(pair) == 2 and all(map(_text, pair))
                 and pair[0].strip() != pair[1].strip(), "two independent " + name)
    _require(all(type(isolation.get(k)) is int for k in ("before", "live", "after_idle"))
             and 0 <= isolation["before"] == isolation["after_idle"] and isolation["live"] >= isolation["before"] + 2,
             "two live resources and return to baseline after normal idle cleanup")
    perf = checks.get("performance")
    _require(isinstance(perf, dict) and perf.get("metric") == policy["metric"], "the approved metric")
    samples = perf.get("samples_ms")
    _require(isinstance(samples, list) and len(samples) >= policy["min_samples"] and all(map(_number, samples)),
             "finite positive latency samples")
    p95 = sorted(samples)[math.ceil(len(samples) * .95) - 1]
    _require(p95 <= policy["p95_budget_ms"], f"p95 within budget (observed {p95} ms)")
    trace = checks.get("trace")
    _require(isinstance(trace, list) and all(isinstance(row, dict) for row in trace)
             and [row.get("module") for row in trace] == policy["modules"]
             and all(_text(row.get("trace_id")) and _text(row.get("observation")) for row in trace)
             and len({row["trace_id"] for row in trace}) == 1, "one complete cross-module trace")
    journey = next(j for j in report["journey_results"] if j["journey_id"] == policy["journey_id"])
    from zf.runtime.product_boundary_cases import validate_boundary_results
    actions, source = _check_record(state_dir, events, operation, checks, journey)
    validate_boundary_results(policy, checks, actions)
    checks["p95_ms"] = p95
    if policy.get("browser_url"):
        _require(report.get("measurement_source", source) == source,
                 "measurement_source bound to the published Reader observations")
        report["measurement_source"] = source


def bind_measurement_refs(result: dict, report: dict) -> None:
    """Keep shared Verify evidence separate from the Reader's own measurement."""
    current = report["measurement_source"]["work_record_ref"]
    journey_id = report["independent_checks"]["journey_id"]
    other = [
        ref for journey in report["journey_results"] if journey["journey_id"] != journey_id
        for row in (journey, *journey.get("assertion_results", [])) for ref in row.get("evidence_refs", [])
    ]
    direct, supporting = [current], list(result.get("evidence_refs") or [])
    for ref in result.get("e2e_refs") or []:
        refs = direct if ref in other else supporting
        if ref != current and ref not in refs:
            refs.append(ref)
    if current not in supporting:
        supporting.append(current)
    result.update(e2e_refs=direct, evidence_refs=supporting)


def _check_record(state_dir, events, operation, checks, journey):
    """Match the measurements to an authenticated checkpoint from the same Reader lease."""
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    from zf.runtime.work_record import SCHEMA

    def cited(row, ref):
        return any(d.get("ref") == ref.get("ref") and d.get("sha256") == ref.get("sha256")
                   for d in row.get("evidence_refs", []) if isinstance(d, dict))

    # The transport lease is distinct from the durable operation lease. A
    # redispatch of the same call must publish its own fresh observations.
    receipts = events
    dispatch_index = next((i for i in range(len(receipts) - 1, -1, -1)
                           if receipts[i].type == "fanout.child.dispatched" and receipts[i].origin == "kernel"
                           and receipts[i].payload.get("operation_id") == operation.get("operation_id")
                           and receipts[i].payload.get("workflow_run_id") == operation.get("workflow_run_id")), None)
    _require(dispatch_index is not None, "a kernel Reader dispatch")
    dispatch = receipts[dispatch_index].payload
    _require(dispatch.get("role_instance") == PRODUCT_AGENT, "the dispatched product Reader")
    expected = {k: operation.get(k) for k in ("workflow_run_id", "operation_id", "request_hash")}
    expected.update(lease_id=dispatch.get("lease_id"), dispatch_id=dispatch.get("run_id"))
    expected.update(actor=PRODUCT_AGENT, attempt_id=operation.get("active_attempt_id"),
                    record_scope="reader_result_scratch")
    _require(all(expected.values()), "an active Reader lease")
    for event in receipts[dispatch_index + 1:]:
        if (event.type != "worker.work_record.published" or event.origin != "kernel" or event.actor != PRODUCT_AGENT
                or any(event.payload.get(k) != v for k, v in expected.items())):
            continue
        ref = event.payload.get("work_record_ref")
        if not isinstance(ref, dict) or not all(cited(r, ref) for r in [journey, *journey["assertion_results"]]):
            continue
        record = hydrate_sidecar_ref(state_dir, ref).payload
        if (not isinstance(record, dict) or record.get("schema_version") != SCHEMA
                or not isinstance(record.get("binding"), dict)
                or any(record["binding"].get(k) != v for k, v in expected.items())
                or not _text(record.get("report_draft")) or not record.get("completed_actions")):
            continue
        measured = {k: v for k, v in checks.items() if k != "p95_ms"}
        _require(json.loads(record["report_draft"]) == measured, "the exact published observations")
        # Only this published snapshot is the source for the Reader's raw samples.
        # Verify outputs in the same report describe separate executions.
        return record["completed_actions"], {
            "kind": "reader_work_record", "actor": PRODUCT_AGENT,
            "operation_id": expected["operation_id"], "attempt_id": expected["attempt_id"],
            "event_id": event.id, "work_record_ref": {k: ref[k] for k in ("ref", "sha256")},
            "authorizes_execution": False, "claims_status": "worker_report_unverified",
        }
    raise ValueError("Independent product acceptance requires current Reader work-record evidence")
