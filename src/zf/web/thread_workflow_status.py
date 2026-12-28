"""Return bounded, read-only workflow facts for the authenticated Main Agent thread."""

from pathlib import Path

from zf.core.config.project_context import resolve_project_context
from zf.core.events.factory import event_log_from_project
from zf.core.security.redaction import redact_text
from zf.runtime.run_admission import build_run_admission_projection
from zf.runtime.thread_pipeline_retry import thread_runs
from zf.runtime.workflow_activity import project_workflow_activity
from zf.runtime.workflow_owner_wait import run_of


def thread_workflow_status(root: Path, state: Path, project: str, thread: str) -> dict:
    ctx = resolve_project_context(cwd=root, explicit_state_dir=state, load_config_with_explicit=True)
    if ctx.project_root.resolve() != root.resolve() or ctx.state_dir.resolve() != state.resolve():
        raise ValueError("Workflow context changed")
    log = event_log_from_project(state, config=ctx.config)
    try:
        events = list(log.read_all_readonly())
    finally:
        log.close()
    runs = thread_runs(events, project, thread)
    admission = build_run_admission_projection(events)
    rows = []
    for run, binding in list(runs.items())[-8:]:
        activity, _ = project_workflow_activity(events, run, admission=admission)
        item = {"run_id": run, "request_id": binding["request_id"], "phase": activity["phase"],
                "holds": activity.get("owner_waits", [])[:5]}
        rejection = next((e for e in reversed(events) if e.origin in {"kernel", ""} and e.actor == "operator"
                          and e.type == "plan.rejected" and run_of(e) == run), None)
        if rejection:
            item["last_plan_rejection"] = {"event_id": rejection.id,
                "reason": redact_text(str(rejection.payload.get("reason") or ""))[:600]}
        rows.append(item)
    return {"read_only": True, "runs": rows}
