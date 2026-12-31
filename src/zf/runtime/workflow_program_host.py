"""Fulfil a frozen host.probe via the project's preauthorized container runner."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile
from types import SimpleNamespace

from zf.core.config.host_verification import host_policy_snapshot
from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.host_verification import verify_in_container
from zf.runtime.recovery_authorization import current_run_grant
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.task_host_manifest import dependency_digest, source_files
from zf.runtime.verification_commands import command_digest
from zf.runtime.workflow_operation import WorkflowOperationService, load_workflow_operation, stable_operation_id


def _authorize(runtime, payload, step, spec, policy, run_id, events):
    if (not policy.enabled or digest(host_policy_snapshot(policy)) != step["host_policy_digest"]
            or spec.get("command") not in policy.commands):
        raise RunProgramError("host.probe command or frozen policy is not authorized")
    request = step["request"]
    targets = request.get("versions", [])
    if not isinstance(targets, list):
        targets = []
    version = spec.get("version")
    if (not isinstance(version, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", version)
            or version not in [*targets, request.get("target_commit")]):
        raise RunProgramError("host.probe requires an immutable version named by the approved request")
    from zf.runtime.workflow_program_dispatch import require_approved_program
    require_approved_program(runtime, payload, run_id, events)
    _, error = current_run_grant(runtime.config, events, run_id)
    from zf.runtime.run_continuation import blocking_decisions_for_action
    from zf.runtime.run_manager import _pending_human_decisions
    if error or blocking_decisions_for_action(_pending_human_decisions(events), {"workflow_run_id":run_id}, events=events):
        raise RunProgramError(error or "host.probe is waiting for the Run owner")


def _capture(runtime, spec, policy, identity):
    target = spec["version"]
    # Read a detached copy of the approved commit. All product commands run in the policy container.
    with tempfile.TemporaryDirectory(prefix="zf-run-program-target-") as temporary:
        root = Path(temporary) / "project"
        env = {"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_TERMINAL_PROMPT": "0"}
        for args in (["clone", "--quiet", "--local", "--no-hardlinks", "--no-checkout", "--",
                      str(Path(runtime.project_root).resolve()), str(root)],
                     ["-C", str(root), "checkout", "--quiet", "--detach", target]):
            subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, *args], env=env, check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
        service = SimpleNamespace(state_dir=runtime.state_dir, config=runtime.config, actor="workflow-host")
        command = spec["command"]
        manifest = {"head":target, "files":source_files(root), "dependency_digest":dependency_digest(service, root),
                    "command":{"command":command, "command_id":spec["probe_id"], "timeout_seconds":policy.timeout_seconds,
                               "command_digest":command_digest(command)}, "identity":identity}
        manifest["manifest_digest"] = digest(manifest)
        result, output = verify_in_container(service, root, manifest, policy)
    return write_immutable_json_sidecar(runtime.state_dir,
        {"schema_version":"program-host-receipt.v1", **identity, "manifest_digest":manifest["manifest_digest"],
         "execution":result, "output":output}, root="workflow/program/host-receipts", kind="program_host_receipt",
         schema_version="program-host-receipt.v1", created_by="workflow-host")


def fulfil(runtime, payload, *, run_id, step, call, arguments):
    spec = arguments[0] if isinstance(arguments, list) and len(arguments) == 1 else arguments
    if (not isinstance(spec, dict) or set(spec) != {"version", "command", "probe_id"}
            or not isinstance(spec["probe_id"], str) or not 1 <= len(spec["probe_id"]) <= 128):
        raise RunProgramError("host.probe needs one version, command and stable probe_id")
    policy = runtime.config.runtime.host_verification
    op = stable_operation_id(workflow_run_id=run_id, parent_stage_id=call["step"], operation_type="host.probe",
                             operation_key=call.get("invocation_key") or digest([step["compiled_sha256"], spec["probe_id"]]))
    attempt = op + "-1"
    with locked_path(runtime.state_dir / "locks" / "preauthorized-container-probe"):
        events = runtime.event_log.read_all()
        _authorize(runtime, payload, step, spec, policy, run_id, events)
        identity = {"workflow_run_id":run_id, "operation_id":op, "attempt_id":attempt,
                    "compiled_sha256":step["compiled_sha256"], "stage_id":call["step"],
                    "target_commit":spec["version"], "approval_ref":policy.approval_ref,
                    **({k:call[k] for k in ("invocation_key","input_digest")} | {"contract_digest":payload["generic_workflow_contract_digest"]}
                       if call.get("invocation_key") else {})}
        service = WorkflowOperationService(state_dir=runtime.state_dir, event_log=runtime.event_log,
                                           event_writer=runtime.event_writer)
        prepared = service.ensure_operation(workflow_run_id=run_id, operation_id=op, operation_type="host.probe",
                 parent_stage_id=call["step"], role_instance="workflow-host", active_attempt_id=attempt,
                 request={**identity, "arguments":spec, "policy_digest":step["host_policy_digest"]})
        if prepared.status == "divergent":
            raise RunProgramError("host.probe arguments changed for the same member")
        binding = {"operation_id":op, "request_hash":prepared.request_hash, "workflow_run_id":run_id}
        recorded = next((e.payload["receipt_ref"] for e in events if e.type == "runtime.action.attempt.completed"
                         and e.origin == "kernel" and e.actor == "workflow-host" and e.payload.get("operation_id") == op
                         and e.payload.get("request_hash") == prepared.request_hash), None)
        if recorded:
            descriptor = recorded
        else:
            op_status = load_workflow_operation(runtime.event_log, op)["status"]
            if op_status != "requested":
                raise RunProgramError("host.probe has an unresolved prior attempt; reconcile the original operation")
            used = sum(e.type == "runtime.action.attempt.started" and e.payload.get("workflow_run_id") == run_id
                       and e.payload.get("approval_ref") == policy.approval_ref for e in events)
            if used >= policy.max_executions_per_run:
                raise RunProgramError("preauthorized host.probe budget exhausted")
            service.mark_started(**binding, active_attempt_id=attempt, dispatch_id=attempt, role_instance="workflow-host")
            fact = {**identity, "request_hash":prepared.request_hash, "action":"workflow-program-probe"}
            runtime.event_writer.append(ZfEvent(type="runtime.action.attempt.started", origin="kernel", actor="workflow-host",
                                                correlation_id=run_id, payload=fact))
            try:
                descriptor = _capture(runtime, spec, policy, {**identity, "request_hash":prepared.request_hash})
            except (OSError, subprocess.SubprocessError) as exc:
                raise RunProgramError("host capture interrupted; reconcile the original operation") from exc
            runtime.event_writer.append(ZfEvent(type="runtime.action.attempt.completed", origin="kernel", actor="workflow-host",
                    correlation_id=run_id, payload={**fact, "receipt_ref":descriptor}))
        receipt = hydrate_sidecar_ref(runtime.state_dir, descriptor).payload
        if any(receipt.get(k) != v for k,v in {**identity,"request_hash":prepared.request_hash}.items()):
            raise RunProgramError("host receipt is bound to another operation, attempt or target")
        service.settle(**binding, admitted_call_result_ref=descriptor)
        execution = receipt["execution"]
        if (not execution.get("source_stable") or execution.get("evidence_status") != "collected"
                or execution.get("output_truncated")):
            raise RunProgramError("incomplete host evidence requires reconciliation")
        return {"receipt":descriptor["ref"]}, descriptor
