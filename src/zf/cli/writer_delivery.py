"""Worker-local, explicit contract checks and optional ordinary implementation submit."""
from __future__ import annotations

from fnmatch import fnmatchcase
import hashlib
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
from typing import Any

from zf.core.security.redaction import redact_text
from zf.runtime.input_delivery_contract import pinned_delivery_policy
from zf.runtime.input_delivery_preflight import preflight_required_reads
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.impl_self_check import completion_payload_template
from zf.runtime.task_contract_snapshot import descriptor_from_payload, hydrate_task_contract_snapshot
from zf.runtime.writer_delivery_plan import delivery_plan, local_argv
from zf.runtime.work_record import authorize_work_record


def _environment():
    # Same worker sandbox. No submission credentials or Git directory overrides.
    return {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TMPDIR", "TZ", "SYSTEMROOT")
            if k in os.environ}


def _revision(workdir, base, branch, contract):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=workdir, env=_environment(),
                                       stderr=subprocess.DEVNULL, timeout=10).decode()

    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", base or ""):
        raise ValueError("missing pinned Git base")
    if (Path(git("rev-parse", "--show-toplevel").strip()).resolve() != workdir
            or not branch or git("branch", "--show-current").strip() != branch
            or git("status", "--porcelain", "--untracked-files=normal")):
        raise ValueError("deliver requires the clean assigned Git worktree and branch")
    head = git("rev-parse", "HEAD").strip()
    git("merge-base", "--is-ancestor", base, head)
    paths = git("diff", "--name-only", "--no-renames", "-z", base, head, "--").strip("\0").split("\0")

    def matches(path, scopes):
        return any(path == x or path.startswith(x.rstrip("/") + "/")
                   or (x.endswith("/**") and path.startswith(x[:-2]))
                   or x in ("*", "**") for x in scopes if x)

    if not all(paths) or any(not matches(p, contract["allowed_paths"])
                             or matches(p, contract.get("protected_paths", []))
                             or any(fnmatchcase(p, glob) for glob in contract.get("protected_paths", []))
                             for p in paths):
        raise ValueError("empty or unsupported change scope; review the diff and use the scratch path")
    return head, paths


def _run(workdir: Path, command: str, timeout: int) -> dict[str, Any]:
    """Run an explicitly named argv locally. Never interpret shell expressions."""
    argv = local_argv(command)
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(argv, cwd=workdir, env=_environment(), stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise ValueError("local check timed out; no submission") from None
        log.seek(0)
        data = log.read(65537)
        if len(data) > 65536:
            raise ValueError("check output exceeds 64 KiB; retain full evidence via the scratch path")
    output = data.decode("utf-8", errors="replace")
    return dict(exit_code=code, output=redact_text(output), output_sha256=hashlib.sha256(data).hexdigest())


def check_delivery(service, *, operation_id, role, credential,
                   commands, accepted, summary, submit):
    """Capture observations only. The existing admission service owns all transitions."""
    operation, request = service.authorize_running_operation(
        operation_id, role_instance=role, credential=credential)
    identity = request.get("result_identity") or {}
    if (operation.get("operation_type") != "fanout_writer_child"
            or request.get("output_profile_id") != "implementation"
            or request.get("task_pipeline_stage") or request.get("output_profile_revision") != "1"
            or summary.strip() in {"", "SUMMARY"} or len(summary) > 1024 or redact_text(summary) != summary):
        raise ValueError("requires an implementation writer and a bounded non-sensitive summary")
    binding, _, workdir = authorize_work_record(service, operation_id, role, credential)
    if workdir != Path.cwd().resolve():
        raise ValueError("run deliver from the assigned worktree root")
    descriptor = descriptor_from_payload(identity)
    if descriptor["sha256"] != request.get("contract_snapshot_digest"):
        raise ValueError("pinned contract digest mismatch")
    contract = hydrate_task_contract_snapshot(service.state_dir, descriptor, expected={
        k: identity[k] for k in ("task_id", "workflow_run_id", "contract_revision", "task_map_generation")})
    if (contract.get("rework_items") or contract.get("rework_feedback") or identity.get("rework_attempt")
            or contract.get("base_commit") != identity.get("base_commit")):
        raise ValueError("rework or base mismatch; use the original scratch path")
    events = service.event_log.read_all()
    dispatch = next((e.payload for e in reversed(events) if e.type == "fanout.child.dispatched"
                    and e.origin == "kernel" and e.payload.get("operation_id") == operation_id
                    and e.payload.get("dispatch_id") == binding["dispatch_id"]), None)
    if not dispatch or dispatch.get("rework_attempt") or dispatch.get("rework_feedback"):
        raise ValueError("rework requires the original scratch path")
    policy = pinned_delivery_policy(service.state_dir, events, operation, None)
    if not policy:
        raise ValueError("missing pinned input policy; use the original scratch path")
    issues = preflight_required_reads(service.state_dir, policy)
    if issues:
        raise ValueError(f"finish the required reads before delivery: {issues[0]['message']}")

    def revision():
        return _revision(workdir, identity["base_commit"], dispatch.get("source_branch"), contract)

    head, paths = revision()
    check = completion_payload_template(
        contract_snapshot=contract, task_item={**identity, "attempt_id": binding["attempt_id"]},
        task_id=binding["task_id"], run_id=binding["dispatch_id"], child_id=request["child_id"],
        commit=head)["impl_self_check"]
    receipts, criteria = check["command_receipts"], check["acceptance_results"]
    ordered, required = delivery_plan(contract, check)
    if commands != [s["command"] for s in ordered]:
        raise ValueError("supply every implementation command exactly in contract order")
    if sorted(accepted) != sorted(required):
        raise ValueError("explicit acceptance must match every command-backed local criterion; otherwise use scratch")

    def recheck():
        current, _, _ = authorize_work_record(service, operation_id, role, credential)
        if current != binding or revision() != (head, paths):
            raise ValueError("writer identity or revision changed; no submission")

    evidence = []
    for spec, receipt in zip(ordered, receipts, strict=True):
        recheck()
        outcome = _run(workdir, spec["command"], spec["timeout_seconds"])
        recheck()
        ref = write_immutable_json_sidecar(
            service.state_dir, {**outcome, "binding": binding, "command_id": spec["command_id"],
                                "command": spec["command"], "command_digest": spec["command_digest"],
                                "target_commit": head, "contract_snapshot_digest": descriptor["sha256"],
                                "claim": "worker_self_check"},
            root="worker-command-evidence", kind="worker_command_evidence",
            schema_version="worker-command-evidence.v1", created_by=role)
        evidence.append(ref)
        if outcome["exit_code"]:
            raise ValueError(f"{spec['command_id']} exited {outcome['exit_code']}; no submission. Evidence {ref['ref']}")
        receipt["evidence_refs"] = [ref["ref"]]
    refs = {row["receipt_id"]: row["evidence_refs"][0] for row in receipts}
    for row in criteria:
        row["evidence_refs"] = [refs[rid] for rid in row["command_receipt_ids"]]
    check["evidence_refs"] = list(refs.values())
    result = dict(schema_version="implementation-result.v1", execution_status="completed", verdict="passed",
                  changed_files=paths, target_commit=head, summary=summary, known_gaps=[],
                  evidence_refs=check["evidence_refs"], self_check=check)
    recheck()
    report = dict(status="checked", target_commit=head, changed_files=paths, evidence=evidence,
                  command_receipts=receipts, acceptance_results=criteria)
    if submit:
        submitted = service.submit(operation_id=operation_id, role_instance=role,
                                   credential=credential, semantic_result=result)
        report.update(status="admitted", canonical_event_id=submitted.canonical_event_id)
    return report
