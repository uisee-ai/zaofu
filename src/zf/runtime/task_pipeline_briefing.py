"""Compact worker briefing renderer for Task Pipeline stage operations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from zf.core.config.schema import RoleConfig
from zf.runtime.verification_commands import verification_command_required_for_stage
from zf.runtime.task_doc import task_doc_path, task_source_path, task_progress_path


def write_task_pipeline_briefing(
    runtime: Any,
    *,
    role: RoleConfig,
    task: Any,
    stage: str,
    workspace: Any,
    contract_snapshot: Mapping[str, Any],
    payload: dict[str, Any],
    prepared: Any,
) -> Path:
    from zf.runtime.cli_command import zf_cli_cmd
    from zf.runtime.stage_execution_card import (
        BOOLEAN_AUTHORIZATION_GUIDANCE,
        compact_stage_context,
        prepare_profiled_stage_result,
        prepare_writer_execution_card,
    )

    result_lines: list[str]
    commit = ""
    if stage == "impl":
        from zf.runtime.impl_self_check import completion_payload_template
        from zf.runtime.reader_evidence_environment import implementation_browser_guidance
        from zf.runtime.implementation_commit import published_retry_commit

        publication_error = ""
        if payload.get("rework_feedback"):
            try:
                commit = published_retry_commit(runtime.state_dir, payload, runtime.event_log.read_all())
            except (KeyError, OSError, ValueError) as exc:
                publication_error = str(exc)
        completion = {
            **payload,
            "source_commit": commit or "<HEAD commit>",
            "files_touched": [],
            "evidence_refs": ["<durable implementation evidence ref>"],
            **completion_payload_template(
                contract_snapshot=contract_snapshot,
                task_item=payload,
                task_id=str(task.id),
                run_id=str(payload.get("workflow_run_id") or ""),
                child_id=prepared.operation_id,
                commit=commit or "<HEAD commit>",
            ),
        }
        command, _, display, result_lines = prepare_writer_execution_card(
            state_dir=Path(runtime.state_dir),
            task_item=payload,
            task_payload=payload,
            completion_payload=completion,
            run_id=str(payload.get("workflow_run_id") or ""),
            cli_command=zf_cli_cmd(),
            completion_command="",
            blocked_command="",
        )
        stage_instructions = [
            (f"Reassess published commit {commit} as the Impl author. Check the result against the original "
             "requirements, including any prescribed order, input domain and explicit exclusions."
             if commit else "Implement only the admitted Task Contract in this Task Workspace."),
            "Rework code paths do not remove required evidence outputs already "
            "authorized by the admitted contract. Refresh those outputs for the "
            "current result; evidence requirements never authorize out-of-scope writes. "
            "Resolve an explicit write prohibition before proceeding.",
            ("Confirm the assigned target and workspace HEAD match the publication. If they differ, report the "
             "observed hashes. On the exact commit, use the original evidence and run the required self-checks. "
             "If the contract is satisfied, submit this attempt's result for that commit without another code change."
             if commit else "Commit task changes with explicit pathspecs before submission."),
            "Set target_commit and every self-check target to the exact HEAD.",
            "Do not update candidate/main refs or runtime truth directly.",
        ]
        stage_instructions.extend(implementation_browser_guidance(role, getattr(runtime, "config", None)))
        publication = getattr(getattr(getattr(runtime, "config", None), "runtime", None), "task_publication", None)
        if publication and publication.enabled and not commit and not publication_error:
            stage_instructions.append(
                "If the implementation delta is ready but the sandbox denies Git publication, preserve the "
                "unstaged changes and submit the blocked result with failure_class=host_publication_required, "
                "target_commit from git rev-parse HEAD (full hash), and changed_files listing the entire delta "
                "including untracked files. Cite the denial. Never bypass Git protections. The kernel checks "
                "the exact authorized paths and budget. Other blockers do not request publication."
            )
        if commit and payload.get("task_handoff_ref"):
            stage_instructions.append(
                "Inspect task-handoff.host_execution_evidence_reads before repeating any sandbox-limited "
                "self-check. Cite the receipt and output for each matching command and exact published commit, "
                "including the observed exit code. Run any uncovered checks. A host receipt supplies execution "
                "evidence only. Assess the result yourself."
            )
        if publication_error:
            stage_instructions.append(f"Host publication evidence is unavailable: {publication_error}. "
                                      "Report a blocker if this prevents validating the result.")
        if payload.get("worker_model_planner"):
            stage_instructions.append(f"Use `{zf_cli_cmd()} artifact worker-plan --attempt {payload['attempt_id']} "
                "--reason initial --input SOURCE ARTIFACT SELECTOR` with the frozen goal and constraints. Carry the "
                "plan back into this workspace. Return on two repeated failures, interface deviation or design choice "
                "with bound receipt selectors and --reason repeated_failure, interface_deviation or design_choice. "
                "If unavailable continue with your assigned model. Scope, budget and independent Verify still apply.")
    elif stage == "verify":
        verification_owner = str(
            contract_snapshot.get("verification_owner") or "task_verify"
        )
        success_payload = {
            "verification_result": verification_result_template(
                contract_snapshot
            )
        }
        command, result_lines = prepare_profiled_stage_result(
            state_dir=Path(runtime.state_dir),
            child_payload=payload,
            success_payload=success_payload,
            run_id=str(payload.get("workflow_run_id") or ""),
            cli_command=zf_cli_cmd(),
        )
        display = compact_stage_context(payload)
        # The template already routes frozen-only and later obligations with
        # the same predicate used to validate a submitted verdict.
        requirements = success_payload["verification_result"]["requirement_results"]
        here = [r["acceptance_id"] for r in requirements if r["status"] != "not_applicable"]
        later = [r["acceptance_id"] for r in requirements if r["status"] == "not_applicable"]
        stage_instructions = [
            "Independently verify only this Task Contract against target_commit.",
            "Do not edit product files or substitute another branch/HEAD.",
            f"Run only checks owned by this task's {verification_owner} layer; "
            "a command produced by another Task or owned by another layer is "
            "retained evidence and must not be rerun by this stage.",
            "Adjudicate here: " + (", ".join(here) or "none"),
            "Defer as not_applicable: " + (", ".join(later) or "none"),
            "Use retained target_commit receipts for earlier checks such as impl_self_check. "
            "Reject missing or failing evidence for required rows. Leave deferred rows to their owners. "
            "A test command selecting zero tests supplies no passing evidence.",
            "Attach durable evidence to every result adjudicated by this stage.",
            "For a product gap, submit verdict=rejected with exact rework_items.",
            "Rework allowed_scope must cover the fix and its required evidence "
            "updates within the admitted contract; do not omit outputs or expand "
            "the contract's write authority.",
        ]
        from zf.runtime.execution_preflight import reader_execution_route
        from zf.runtime.reader_evidence_environment import reader_environment_guidance

        stage_instructions.extend(reader_environment_guidance(role, getattr(runtime, "config", None)))
        stage_instructions.extend(reader_execution_route(
            getattr(runtime, "config", None), contract_snapshot, payload, candidate=False,
        ))
        if payload.get("external_evidence_bindings"):
            stage_instructions.append(
                "Before running a command that references an external evidence "
                "environment variable, export the exact env/value binding in "
                "Compact Execution Context; do not recompute or replace it."
            )
    else:
        success_payload = {
            "integration_acceptance_result": (
                integration_acceptance_result_template(payload)
            )
        }
        command, result_lines = prepare_profiled_stage_result(
            state_dir=Path(runtime.state_dir),
            child_payload=payload,
            success_payload=success_payload,
            run_id=str(payload.get("workflow_run_id") or ""),
            cli_command=zf_cli_cmd(),
        )
        display = compact_stage_context(payload)
        stage_instructions = [
            "Read the exact admitted Task Contract, target, and Task Verify result.",
            "Do not run product tests, edit code, or mutate Task/Candidate/runtime truth.",
            "Evaluate only residual integration risk; this is not global Goal closure.",
            "Use exactly admit, revise, replan, or block with the typed evidence requested.",
        ]

    if not command.strip():
        raise ValueError(
            f"Task Pipeline {stage} requires a semantic result submit command"
        )

    from zf.runtime.artifact_read_ledger import render_attempt_source_briefing

    controlled_inputs = render_attempt_source_briefing(
        payload,
        state_dir=Path(runtime.state_dir),
    ).strip()
    heartbeat = (
        f"{zf_cli_cmd()} emit worker.heartbeat --task {task.id} "
        f"--actor {role.instance_id} --payload "
        f"'{{\"instance_id\":\"{role.instance_id}\","
        f"\"current_task_id\":\"{task.id}\",\"state\":\"busy\","
        "\"last_action_ts\":\"<ISO8601 UTC>\"}'"
    )
    budget_command = f"{zf_cli_cmd()} cost --operation {prepared.operation_id} --json"
    state_dir = Path(runtime.state_dir).resolve()
    # These exact values are already delivered in the header/envelope. Keep
    # distinct values (including unexpected mismatches) visible for diagnosis.
    target_commit = payload.get("target_commit") or commit
    if stage == "impl" and not target_commit:
        target_lines = [
            f"- workspace_base_commit: `{workspace.base_commit}`",
            "- Result target_commit: record the actual workspace HEAD at submission and bind self-checks to that commit.",
        ]
    else:
        target_commit = target_commit or workspace.base_commit
        target_lines = [f"- target_commit: `{target_commit}`"]
    delivered = {
        "task_id": str(task.id), "operation_id": prepared.operation_id,
        "dispatch_id": payload.get("dispatch_id") or "",
        "attempt_id": payload.get("attempt_id") or "",
        "operation_generation": payload["operation_generation"],
        "placement_epoch": payload["placement_epoch"],
        "workdir": str(workspace.project_path),
        "target_commit": target_commit,
        "instruction": _task_instruction(task),
    }
    display = {
        key: value for key, value in display.items()
        if key not in delivered or delivered[key] != value
    }
    lines = [
        f"Active task: {task.id}",
        "",
        f"# Task Pipeline {stage.title()}",
        "",
        f"- task_id: `{task.id}`",
        f"- operation_id: `{prepared.operation_id}`",
        f"- dispatch_id: `{payload.get('dispatch_id') or ''}`",
        f"- attempt_id: `{payload.get('attempt_id') or ''}`",
        f"- operation_generation: `{payload['operation_generation']}`",
        f"- placement_epoch: `{payload['placement_epoch']}`",
        f"- workdir: `{workspace.project_path}`",
        *target_lines,
        f"- skills: `{', '.join(role.skills) or 'none'}`",
        "",
        "## Read Order (authoritative)",
        "",
        *([
            "1. Consume this stage card once. Before bulk input reads, load "
            f"`{state_dir / 'instructions' / f'{role.instance_id}.md'}` and its "
            "configured auto-injected skills unless already retained in the current context.",
            "2. Follow those retrieval methods to complete the exact Controlled Artifact Inputs "
            "reads and consume every required body. These pin the contract, target and required "
            "sources; role methods do not waive required reads or admission checks.",
            "3. Do not reread task/source/progress projections or unchanged skills to "
            "reconstruct fields already consumed. Read an exact source only if context is missing.",
            "4. Report task_context_stale on identity disagreement; never substitute "
            "another contract/target. Kernel admission rechecks this operation's identity.",
            f"Diagnostic projections (read only if needed): `{task_doc_path(state_dir, task.id)}`, "
            f"`{task_source_path(state_dir, task.id)}`, `{task_progress_path(state_dir, task.id)}`.",
        ] if stage == "verify" else [
        f"1. Read the kernel-managed task document `{task_doc_path(state_dir, task.id)}`.",
        f"2. Read semantic source `{task_source_path(state_dir, task.id)}` and "
        f"progress `{task_progress_path(state_dir, task.id)}`.",
        "3. Match the task document's dispatch and contract revision to this "
        "briefing and Compact Execution Context; report task_context_stale on disagreement.",
        "4. Complete the exact Controlled Artifact Inputs reads below before work; "
        "reading task.md does not replace the required artifact read ledger.",
        ]),
        "Keep kernel projections read-only and submit only this operation's "
        "typed result through the Output Contract below.",
        "",
        "## Critical Constraints and Recovery",
        "",
        "Keep the critical-* required sources available: original user messages and "
        "answers, approved Flow configuration, plus the current contract and rework "
        "feedback. Approved configuration takes precedence over earlier configuration "
        "preferences. Summaries cannot replace these full sources. After compaction "
        "or resume, re-read their current versions before continuing. Recover older "
        "evidence through its exact ref/digest; a version mismatch requires the full "
        "authoritative source or an explicit unavailable report, never a guessed summary.",
        "",
        "## Budget and Continuation",
        "",
        "Read operation headroom before work, then with each heartbeat:",
        "```bash",
        budget_command,
        "```",
        "Use the configured tool permissions. If this diagnostic is unavailable, "
        "record that limitation and continue; the kernel budget guard remains active.",
        "Budget includes fresh input, cached input and output across all turns. "
        "A low context-window ratio does not imply sufficient operation budget. "
        "Unknown pricing is not free usage; usage samples are not model calls.",
        "During long work, update authorized notes or declared result scratch "
        "after a completed evidence group, phase change, or new unresolved finding, "
        "even when no budget is configured. Preserve current identity, contract/source "
        "digests, HEAD and dirty paths, decisions, open acceptance/rework items, "
        "exact command results, full evidence refs, and next action through the "
        "existing role-authorized format. Do not add scratch fields or write outside "
        "the role's authority. Record evidence as it becomes available instead of "
        "reconstructing it from broad history queries at handoff.",
        "Budget warning levels 50 and 80 are additional reminders to refresh this "
        "record, not prerequisites. This is recovery guidance, not a new required "
        "artifact or completion gate. Required source reads and admission gates "
        "remain unchanged. Checkpointing does not complete or pause an attempt; "
        "continue required work within the existing gates and limits.",
        "",
        "## Stage Contract",
        "",
        *[f"- {item}" for item in stage_instructions],
        "",
        f"Task instruction: {_task_instruction(task)}",
        "",
        *result_lines,
        "Success command:",
        "```bash",
        command,
        "```",
        "",
    ]
    if stage in {"impl", "verify"}:
        lines.extend([BOOLEAN_AUTHORIZATION_GUIDANCE, ""])
    assignment = payload.get("orchestration_assignment") or {}
    if stage == "verify" and assignment.get("verification_scope"):
        scope = assignment["verification_scope"]
        lines.extend(["## OA Verification Assignment", f"Work unit: {assignment['work_unit_id']}",
                      "Acceptance: " + ", ".join(scope["acceptance_ids"]),
                      "Required evidence: " + ", ".join(scope["required_evidence"]), ""])
    if stage == "verify" and assignment.get("specialists"):
        lines.extend(["## Independent specialist results",
                      "Read these admitted task inputs before signing your own verdict:",
                      *["- specialist-" + entry["obligation_id"] + ": " + entry["question"]
                        for entry in assignment["specialists"]], ""])
    if controlled_inputs:
        lines.extend([controlled_inputs, ""])
    from zf.runtime.mailbox_briefing import run_board_hint
    board = run_board_hint(getattr(runtime, "config", None), state_dir, payload)
    if board:
        lines.extend([board, ""])
    if payload.get("candidate_repair_feedback_ref"):
        lines.extend(["## Candidate repair evidence",
            "Read the required candidate-repair-feedback source. "
            + ("Reproduce its specific counterexamples on the frozen base and retain RED/GREEN evidence."
               if stage == "impl" else "Independently repeat its counterexamples against the exact implementation target."),
            "Keep the current Task contract and allowed paths.", ""])
    if payload.get("task_handoff_ref"):
        digest = payload["task_handoff_ref"]["sha256"]
        lines.extend(["## Handoff receipt", "Read the complete task-handoff required input, then acknowledge its exact version:",
            f"`{zf_cli_cmd()} artifact handoff-accept --operation {prepared.operation_id} --digest {digest}`",
            "Receipt confirms this handoff was received. Current task authority and independent result gates still apply.", ""])
    feedback = payload.get("rework_feedback")
    if feedback:
        lines.extend([
            "## Rework Feedback",
            "",
            ("The publication receipt resolves the Git publication issue. Check each separate product finding "
             "on the exact published commit with its original reproducer. For a violation, record the frozen requirement, input, "
             "actual result and evidence, then request the existing repair route. Record extra-domain proposals "
             "for the Owner separately; they cannot become acceptance or block this handoff without approval."
             if commit else
             "After the current required reads, reproduce these failures first. "
             "Inspect affected code and its callers; retain all acceptance criteria "
             "and run their required checks before handoff. Do not repeat global "
             "repository/skill discovery solely because this is a new attempt."),
            "Current required reads are still mandatory. Use this attempt's Controlled Artifact Inputs. "
            "Use existing receipts to locate remaining selections. "
            "Prior receipts and continuation summaries cannot replace current "
            "source bodies. Keep the prior session/history and full evidence "
            "available for recovery; do not discard them to lower token usage.",
            "",
            "```json",
            json.dumps(feedback, ensure_ascii=False, indent=2),
            "```",
            "",
        ])
    lines.extend([
        *_render_worker_execution_envelope(payload),
        "## Compact Execution Context",
        "",
        "Exact duplicate fields are in the dispatch header and Task instruction above.",
        "",
        "```json",
        json.dumps(display, ensure_ascii=False, indent=2, sort_keys=True),
        "```",
        "",
        "## Periodic Heartbeat (required)",
        "",
        "Approximately every 60 seconds, or before a long tool call, run:",
        "```bash",
        heartbeat,
        budget_command,
        "```",
        "",
        "## Recursion Guard (required)",
        "",
        "Do not dispatch same-role sub-tasks. Do not mutate canonical runtime "
        "state directly. Submit only this operation's typed result; candidate "
        "integration and Task terminal state are Kernel-owned.",
        "",
    ])
    briefing_path = (
        Path(runtime.state_dir)
        / "briefings"
        / "task-pipeline"
        / str(payload.get("workflow_run_id") or "run")
        / str(task.id)
        / f"{stage}-g{payload['operation_generation']}-p{payload['placement_epoch']}.md"
    )
    from zf.runtime.briefing_metrics import write_briefing_with_metrics

    write_briefing_with_metrics(
        briefing_path,
        "\n".join(lines),
        state_dir=Path(runtime.state_dir),
        stage=stage,
        role=role.instance_id,
        payload=payload,
        declared_skills=role.skills,
    )
    return briefing_path


def _render_worker_execution_envelope(payload: Mapping[str, Any]) -> list[str]:
    envelope = payload.get("worker_execution_envelope")
    if not isinstance(envelope, Mapping):
        return []
    from zf.runtime.worker_execution_envelope import normalize_worker_execution_envelope

    normalized = normalize_worker_execution_envelope(envelope)
    return [
        "## Worker Execution Envelope",
        "",
        "The following dispatch snapshot is immutable for this operation. Do not",
        "replace its role, target, profile, result contract, or lifecycle state.",
        "",
        "```json",
        json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True),
        "```",
        "",
    ]


def verification_result_template(
    contract_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    verification_owner = str(
        contract_snapshot.get("verification_owner") or "task_verify"
    )
    commands = {
        str(item.get("command_id") or ""): item
        for item in contract_snapshot.get("verification_commands") or []
        if isinstance(item, Mapping) and str(item.get("command_id") or "")
        and verification_command_required_for_stage(
            item,
            verification_owner=verification_owner,
            task_id=str(contract_snapshot.get("task_id") or ""),
        )
    }
    probes = [
        {
            "probe_id": f"verify-{command_id}",
            "command_id": command_id,
            "command": str(item.get("command") or ""),
            "command_digest": str(item.get("command_digest") or ""),
            "target_commit": "<exact target_commit from Stage Context>",
            "status": "passed",
            "exit_code": 0,
            "evidence_refs": ["<durable exact command output or event ref>"],
        }
        for command_id, item in commands.items()
    ]
    if not probes:
        probes = [{
            "probe_id": "independent-task-verify",
            "status": "passed",
            "evidence_refs": ["<durable command/test evidence ref>"],
        }]
    return {
        "schema_version": "verification-result.v1",
        "execution_status": "completed",
        "verdict": "passed",
        "verification_owner": verification_owner,
        "verification_tier": str(
            contract_snapshot.get("verification_tier") or "runtime"
        ),
        "reused_command_receipt_ids": [],
        "probe_receipts": probes,
        "rework_items": [],
        **({"recovery_obligation_results": [{
            "finding_id": row["finding_id"], "status": "pending",
            "rationale": "<independent disposition of retained finding>", "evidence_refs": [],
        } for row in contract_snapshot["candidate_recovery_obligations"]]}
            if contract_snapshot.get("candidate_recovery_obligations") else {}),
        "evidence_refs": ["<durable verification report ref>"],
        "requirement_results": [
            _verification_requirement_template(
                item,
                verification_owner=verification_owner,
                commands=commands,
            )
            for item in contract_snapshot.get("acceptance_criteria") or []
            if isinstance(item, Mapping)
        ],
    }


def _verification_requirement_template(
    criterion: Mapping[str, Any],
    *,
    verification_owner: str,
    commands: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    criterion_owner = str(
        criterion.get("verification_owner") or "task_verify"
    )
    from zf.runtime.verification_commands import acceptance_required_for_stage

    owned_here = acceptance_required_for_stage(criterion, verification_owner=verification_owner)
    return {
        "acceptance_id": str(criterion.get("acceptance_id") or ""),
        "status": "passed" if owned_here else "not_applicable",
        "verification_owner": criterion_owner,
        "verification_tier": str(
            criterion.get("verification_tier") or "runtime"
        ),
        "evidence_refs": (
            ["<durable AC evidence ref>"] if owned_here else []
        ),
        "findings": [],
        "reproduction_commands": (
            [
                str(commands[command_id].get("command") or "")
                for command_id in criterion.get("verification_command_ids") or []
                if command_id in commands
            ]
            if owned_here
            else []
        ),
    }


def integration_acceptance_result_template(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "task-integration-acceptance-result.v1",
        "execution_status": "completed",
        "verdict": "admit",
        "summary": "<bounded integration-risk assessment>",
        "evidence_refs": [
            str(payload.get("verification_result_ref") or "")
        ],
        "finding_refs": [],
        "feedback_refs": [],
        "feedback": [],
        "delta_intent": {},
        "blocker": {},
        "residual_risks": [],
    }


def _task_instruction(task: Any) -> str:
    contract = getattr(task, "contract", None)
    return str(
        getattr(contract, "behavior", "")
        or getattr(task, "title", "")
        or f"Complete Task {task.id}"
    ).strip()


__all__ = [
    "integration_acceptance_result_template",
    "verification_result_template",
    "write_task_pipeline_briefing",
]
