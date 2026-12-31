"""Audit isolated local ship scenarios. No provider calls or state changes."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import time

from zf.autoresearch.failure_signals import detect_completion_without_gate
from zf.core.config.project_context import resolve_project_context
from zf.core.events import ZfEvent
from zf.core.events.factory import event_log_from_project
from zf.runtime.run_scope import events_for_run

WINDOW = 600


def same_delivery_tree(project: Path, candidate: str, delivered: str, branch: str) -> bool:
    if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha) for sha in (candidate, delivered)):
        return False

    def git(*args):
        return subprocess.run(["git", "--no-optional-locks", "-C", str(project), *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    try:
        git("merge-base", "--is-ancestor", delivered, "refs/heads/" + branch)
        return git("rev-parse", candidate + "^{tree}") == git("rev-parse", delivered + "^{tree}")
    except subprocess.CalledProcessError:
        return False


def check_run(events: list[ZfEvent], start: ZfEvent, project: Path, branch: str) -> dict:
    """Expect exactly one verified delivery and its parent receipt per invocation."""
    run = start.payload.get("workflow_run_id") or start.payload.get("run_id")
    task = start.task_id
    scoped = events_for_run(events, run_id=run, include_legacy_single_run=False)
    rows = [e for e in scoped if e.origin == "kernel" and e.task_id in (None, "", task)]
    moves = [e for e in rows if e.task_id == task and e.type == "task.status_changed" and e.payload.get("to") == "done"]
    proof = [e for e in rows if e.task_id == task and e.type == "task.done.evidence"]
    counts = Counter(e.type for e in rows)
    kinds = ["workflow.invoke.accepted", "test.passed", "judge.passed", "run.delivery.requested",
             "ship.completed", "run.delivery.settled", "run.goal.completed"]
    light = start.payload.get("topology") == "light"
    kinds.append("run.delivery.approved" if light else "plan.approved")
    issues = [f"{kind}={counts[kind]}" for kind in kinds if counts[kind] != 1]
    if len(moves) != 1 or len(proof) != 1 or not task:
        issues.append("parent_receipt_count")
    result = dict(run=run, task=task, topology=start.payload.get("topology"), issues=issues)
    if issues:
        return result

    by_type = {e.type: e for e in rows}
    goal = by_type["run.goal.completed"]
    request, ship, settled = (by_type[k] for k in ("run.delivery.requested", "ship.completed", "run.delivery.settled"))
    candidate = goal.payload.get("target_commit") or ""
    final = ship.payload.get("final_commit") or ""
    if not (request.payload.get("claim_id") == goal.payload.get("claim_id") == settled.payload.get("claim_id")
            and request.payload.get("delivery_operation_id")
            and request.payload["delivery_operation_id"] == settled.payload.get("delivery_operation_id")
            and candidate == request.payload.get("target_commit") == settled.payload.get("target_commit")
            and candidate == ship.payload.get("source_commit") and ship.payload.get("target_branch") == branch):
        issues.append("delivery_binding")
    if light:
        approval = by_type["run.delivery.approved"]
        if not (approval.actor == "web" and approval.payload.get("branch") == branch
                and approval.payload.get("claim_id") == request.payload.get("claim_id")
                and approval.payload.get("target_commit") == candidate
                and request.payload.get("delivery_approval_event_id") == approval.id
                and goal.payload.get("delivery_approval_event_id") == approval.id):
            issues.append("delivery_approval")
    if not same_delivery_tree(project, candidate, final, branch):
        issues.append("delivery_tree")
    move, receipt = moves[0], proof[0]
    if not (move.causation_id == goal.id and receipt.causation_id == move.id
            and goal.id in receipt.payload.get("evidence_refs", [])
            and all(e.payload.get("trigger_event_id") == goal.id and e.payload.get("source") == "workflow_run_terminal"
                    for e in (move, receipt))):
        issues.append("receipt_links")
    if any(e.type in {"fanout.child.dispatched", "task.pipeline.stage.dispatched", "worker.respawned"}
           for e in scoped[scoped.index(goal) + 1:]):
        issues.append("post_terminal_dispatch")
    return dict(result, candidate=candidate, delivered=final, goal=goal.id, move=move.id,
                receipt=receipt.id, terminal_at=receipt.ts, approval=by_type[kinds[-1]].id)


def audit(events: list[ZfEvent], project: Path, state_dir: Path, branch: str, expected: int) -> dict:
    starts = [e for e in events if e.type == "workflow.invoke.accepted" and e.origin == "kernel"]
    runs = [check_run(events, start, project, branch) for start in starts]
    issues = []
    if len(runs) != expected:
        issues.append("invocation_count")
    if any(e.type == "event.malformed" for e in events):
        issues.append("malformed_log")
    alerts = [dict(id=e.id, severity=e.payload.get("severity"), ts=e.ts,
                   kind=str(e.payload.get("fingerprint", "")).removeprefix("failure:").split(":")[0])
              for e in events if e.type == "runtime.attention.needed"]
    if any(row["kind"] == "completion_without_gate" for row in alerts):
        issues.append("recorded_gate_alert")
    signals = detect_completion_without_gate(events, state_dir=state_dir)
    if signals:
        issues.append("replayed_gate_alert")
    if any(r["issues"] for r in runs):
        issues.append("run_evidence")
    return dict(runs=runs, issues=issues, alerts=alerts,
                replayed_moves=[i for signal in signals for i in signal.event_ids])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--branch", default="dev")
    parser.add_argument("--runs", type=int, choices=range(1, 101), default=1, metavar="N")
    parser.add_argument("--watch", action="store_true", help="Observe for ten minutes after the final receipt")
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args()
    project = args.project.resolve()
    ctx = resolve_project_context(cwd=project, require_config=True)
    if ctx.project_root != project or not (ctx.state_dir / "events.jsonl").is_file():
        parser.error("expected an initialized project root with an existing event log")
    log = event_log_from_project(ctx.state_dir, config=ctx.config)
    start = time.monotonic()
    since = None
    previous = []
    try:
        while True:
            events = list(log.read_all_readonly())
            report = audit(events, project, ctx.state_dir, args.branch, args.runs)
            now = time.monotonic()
            if previous and [e.id for e in events[:len(previous)]] != previous:
                report["issues"].append("ledger_changed")
            previous = [e.id for e in events]
            ready = len(report["runs"]) >= args.runs and all(r.get("receipt") for r in report["runs"])
            if ready and since is None:
                since = now
            elapsed = int(now - since) if since is not None else 0
            if (not args.watch or elapsed >= WINDOW or now - start >= args.timeout
                    or "ledger_changed" in report["issues"]):
                if args.watch and elapsed < WINDOW:
                    report["issues"].append("incomplete_window")
                print(json.dumps(dict(report, mode="live" if args.watch else "replay", observed_seconds=elapsed,
                                      checked_at=datetime.now(timezone.utc).isoformat()), indent=2))
                return int(bool(report["issues"]))
            time.sleep(10)
    finally:
        log.close()


if __name__ == "__main__":
    raise SystemExit(main())
