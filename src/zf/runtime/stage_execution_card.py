"""Compact, ref-backed execution instructions shared by stage briefings."""

from __future__ import annotations

import json
import shlex
import tempfile
from zf.runtime.result_workspace_guidance import result_workspace_guidance

from pathlib import Path
from typing import Any, Mapping

from zf.core.state.atomic_io import atomic_write_text


BOOLEAN_AUTHORIZATION_GUIDANCE = (
    "For a Boolean authorization gate, check the caller and the declared trust boundary. "
    "Require explicit true before accessing protected data. Cover false, missing values, "
    "truthy numbers and strings with tests that detect any premature read. "
    "Preserve explicit alternate contract semantics. Record unspecified input risks separately "
    "from mandatory acceptance results."
)


_CONTEXT_KEYS = (
    "workflow_run_id",
    "goal_id",
    "task_id",
    "fanout_id",
    "stage_id",
    "child_id",
    "run_id",
    "attempt_id",
    "operation_id",
    "task_pipeline_stage",
    "task_pipeline_entry_mode",
    "operation_generation",
    "workspace_generation",
    "placement_epoch",
    "pipeline_key",
    "task_stage_session_binding",
    "contract_revision",
    "task_map_generation",
    "workflow_generation",
    "request_revision",
    "generic_workflow_contract_digest",
    "workflow_intent",
    "workflow_template",
    "completion_profile",
    "goal_claim_set_ref",
    "goal_claim_set_digest",
    "generic_workflow_operation",
    "workflow_dependencies",
    "workflow_input_ports",
    "workflow_output_ports",
    "base_commit",
    "task_ref",
    "target_commit",
    "verification_owner",
    "verification_tier",
    "external_evidence_bindings",
    "risk_class",
    "integration_admission_profile",
    "exact_task_target_commit",
    "verification_result_ref",
    "verification_result_digest",
    "risk_review_timeout_seconds",
    "risk_review_max_turns",
    "risk_review_budget_usd",
    "candidate_ref",
    "source_branch",
    "workdir",
    "lane_id",
    "lane_profile",
    "affinity_tag",
    "scope",
    "expected_output",
    "allowed_paths",
    "protected_paths",
)
_GENERIC_ARTIFACT_CONTEXT_KEYS = (
    "required_delivery_artifacts",
    "input_result_refs",
    "run_contract_ref",
    "run_contract_digest",
)
_FANOUT_DUPLICATE_IDENTITY_KEYS = frozenset({
    "workflow_run_id",
    "task_id",
    "fanout_id",
    "stage_id",
    "child_id",
    "run_id",
    "attempt_id",
    "operation_id",
})
ARTIFACT_DELIVERY_SUBJECT_GUIDANCE = (
    "SUBJECT OF REVIEW: this artifact-delivery profile has no candidate branch. "
    "Verify only the current Run's Controlled Artifact Inputs, declared "
    "`input_result_refs`, and required delivery artifacts. Do not enumerate "
    "`candidate/*`, global runtime artifacts, or evidence from another "
    "`workflow_run_id`; the Kernel rejects unbound verification evidence.",
)
ARTIFACT_DELIVERY_RESULT_GUIDANCE = (
    "Artifact-delivery identity and `input_result_refs` are pinned by the "
    "Kernel. Do not add raw child result files, source manifests, or transcript "
    "refs as stage inputs.",
    "`verification_evidence_refs` may cite only this Run's declared "
    "`input_result_refs`, evidence/control refs carried by those admitted "
    "envelopes, or the immutable refs declared in `artifacts[]`. Evidence from "
    "another Run or from global runtime-state discovery is rejected.",
    "`goal_coverage[].supporting_artifact_refs` may reference only the immutable "
    "refs declared in `artifacts[]`.",
    "Test commands, screenshots, demos, and verification receipts belong in "
    "`verification_evidence_refs`, not in supporting artifact refs unless they "
    "are themselves declared delivery artifacts.",
    "Use the mandatory claim ids from the controlled Goal claim-set input; do "
    "not invent or rename claims.",
    "The Kernel pre-fills `artifacts[]` from immutable producer outputs. Preserve "
    "those descriptors and verify their content; never remove them or replace "
    "them with transcript/raw workdir paths.",
    "Use only verdicts `passed`, `rejected`, or `blocked`. For `rejected`, set "
    "recommended_action to `gap_plan` or `replan`; for `blocked`, use `human` "
    "or `hold`. Never emit verdict `failed` or action `rework`.",
)
_IMMUTABLE_RESULT_FIELDS = frozenset({
    "workflow_run_id", "operation_id", "request_hash", "task_id",
    "fanout_id", "stage_id", "child_id", "run_id", "role_instance",
    "attempt_id", "dispatch_id", "lease_id", "contract_revision",
    "task_map_generation", "base_commit", "task_ref",
    "contract_snapshot_ref", "contract_snapshot_digest",
    "target_snapshot_ref", "target_commit", "target_snapshot_digest",
    "impl_self_check_ref", "impl_self_check_digest",
    "goal_id", "flow_kind", "objective_ref", "goal_claim_set_ref",
    "goal_claim_set_digest", "planning_result_ref", "candidate_ref",
    "closure_fact_ref", "closure_fact_digest", "output_profile_id",
    "product_acceptance_required", "product_acceptance_spec_ref",
    "product_acceptance_spec_digest", "product_acceptance_report_ref",
    "product_acceptance_report_digest", "product_acceptance_verdict",
    "provider_qualification_required", "provider_qualification_status",
    "output_profile_revision",
    "workflow_generation", "request_revision",
    "generic_workflow_contract_digest", "workflow_intent",
    "workflow_template", "completion_profile",
    "required_delivery_artifacts", "verifier_stage_id", "verifier_role",
    "run_contract_ref", "run_contract_digest",
    "input_result_refs",
    "risk_class", "integration_admission_profile",
    "exact_task_target_commit", "verification_result_ref",
    "verification_result_digest", "execution_profile_id",
    "execution_profile_digest", "risk_review_timeout_seconds",
    "risk_review_max_turns", "risk_review_budget_usd",
    "required_read_ledger_ref", "required_read_ledger_digest",
})


PRE_DELIVERY_REVIEW = (
    "At pre-delivery review, verify all candidate behavior and policy now. Defer future "
    "ship.completed, target and push receipts to delivery. Never fail or replan solely "
    "for those, infer shipment, ship or sign for a human."
)


def render_review_subject_lines(
    *,
    candidate_ref: str,
    candidate_head: str,
    candidate_prefix: str,
    subject_pdd_id: str,
    verification_reader: bool,
    artifact_delivery: bool,
    handoff_kind: str = "",
    target_ref: str = "",
    target_commit: str = "",
) -> list[str]:
    if handoff_kind == "task_base_recovery":
        return [
            f"- previous_candidate_ref: `{candidate_ref}`",
            f"- previous_candidate_head_commit: `{candidate_head}`",
            f"- recovery_target_ref: `{target_ref}`",
            f"- recovery_target_commit: `{target_commit}`",
            "",
            "EVALUATE THE RECOVERY TARGET: judge/inspect `target_ref` at "
            "`target_commit` as pinned in Child-Specific Context. This "
            "handoff intentionally recovered to a task base newer than the "
            "last admitted candidate; `candidate_ref` and "
            "`candidate_head_commit` are previous candidate provenance only. "
            "Do not switch the audit to that older candidate.",
            "",
        ]
    if candidate_ref and not artifact_delivery:
        return [
            f"- candidate_ref: `{candidate_ref}`",
            f"- candidate_head_commit: `{candidate_head}`",
            "",
            "EVALUATE THE CANDIDATE at `candidate_head_commit`. "
            "A stale or missing merge destination `target_ref` is no rejection reason.",
            PRE_DELIVERY_REVIEW,
            "",
        ]
    if artifact_delivery:
        return [*ARTIFACT_DELIVERY_SUBJECT_GUIDANCE, ""]
    if not verification_reader:
        return []
    example = (
        f", e.g. `{candidate_prefix}/{subject_pdd_id}`"
        if subject_pdd_id else ""
    )
    return [
        "SUBJECT OF REVIEW: no candidate_ref accompanied this dispatch. If a "
        f"deliverable branch exists (default prefix `{candidate_prefix}/`"
        f"{example}), evaluate THAT branch at its head. `target_ref` is only "
        "the merge DESTINATION after ship; it may be unresolved or empty at "
        "review time and its state MUST NOT be a rejection reason.",
        PRE_DELIVERY_REVIEW,
        "",
    ]


def compact_stage_context(payload: Mapping[str, Any]) -> dict[str, Any]:
    context = {
        key: payload[key]
        for key in _CONTEXT_KEYS
        if payload.get(key) not in (None, "", [], {})
    }
    if (
        str(payload.get("flow_kind") or "").strip().lower() == "workflow"
        and str(payload.get("completion_profile") or "").strip().lower()
        == "artifact_delivery"
    ):
        context.update({
            key: payload[key]
            for key in _GENERIC_ARTIFACT_CONTEXT_KEYS
            if payload.get(key) not in (None, "", [], {})
        })
    instruction = str(
        payload.get("instruction")
        or payload.get("summary")
        or ""
    ).strip()
    if instruction:
        context["instruction"] = instruction
    return context


def compact_fanout_stage_context(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Drop identities already pinned by the fanout header/attempt section."""

    return {
        key: value
        for key, value in compact_stage_context(payload).items()
        if key not in _FANOUT_DUPLICATE_IDENTITY_KEYS
    }


def prepare_result_file_command(
    *,
    state_dir: Path,
    result_scratch_ref: str,
    operation_id: str,
    cli_command: str,
    semantic_template: Mapping[str, Any],
    attempt_id: str = "",
    bound_attempt: str = "",
) -> tuple[str, Path]:
    state_root = Path(state_dir).expanduser().resolve()
    scratch_ref = str(result_scratch_ref or "").strip()
    if not scratch_ref:
        raise ValueError("semantic result submit requires result_scratch_ref")
    scratch = (state_root / scratch_ref).resolve()
    if state_root not in scratch.parents:
        raise ValueError("result_scratch_ref escapes state dir")
    if attempt_id:
        from zf.runtime.result_scratch_attempt import prepare_attempt_scratch

        prepare_attempt_scratch(
            state_dir=state_root, scratch=scratch, operation_id=operation_id,
            attempt_id=attempt_id, template=semantic_template,
        )
    elif not scratch.exists():
        atomic_write_text(
            scratch,
            json.dumps(
                dict(semantic_template),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ) + "\n",
        )
    return render_result_scratch_command(state_root, operation_id, cli_command, bound_attempt=bound_attempt), scratch


def render_result_scratch_command(
    state_dir: Path, operation_id: str, cli_command: str, *, bound_attempt: str = "",
) -> str:
    """Render submission for the signed scratch without creating or editing a draft."""
    from zf.runtime.result_scratch_attempt import dispatch_binding

    cli = " ".join(shlex.quote(part) for part in shlex.split(cli_command) or ["zf"])
    identity = (["--binding", dispatch_binding(operation_id, bound_attempt)] if bound_attempt
                else ["--operation", shlex.quote(operation_id)])
    return " ".join([
        cli,
        "result submit",
        *identity,
        "--state-dir",
        shlex.quote(str(state_dir.resolve())),
        "--scratch",
    ])


def render_result_validate_command(submit_command: str) -> str:
    marker = "result submit"
    if marker not in submit_command:
        raise ValueError("semantic submit command has no result submit action")
    return submit_command.replace(marker, "result validate", 1)


def prepare_fanout_result_guidance(
    *,
    child_payload: Mapping[str, Any],
    has_contract_snapshot: bool,
) -> tuple[list[str], bool, str]:
    semantic_submit = (
        str(child_payload.get("semantic_result_submit_mode") or "") == "blocking"
        and bool(str(child_payload.get("operation_id") or "").strip())
    )
    result_prefix = "" if semantic_submit else "report."
    guidance = [
        "Finding schema: use `severity` = info|low|medium|high|critical, "
        "`path`, `message`, and optional integer `line`.",
        f"`{result_prefix}recommendation` is an enum: use exactly `approve`, "
        "`reject`, `needs_rework`, or `abstain`; never append rationale to "
        f"the enum value, and put rationale in `{result_prefix}summary` or "
        f"`{result_prefix}findings`.",
    ]
    if child_payload.get("output_profile_id") in {"task-verify", "candidate-verify"}:
        guidance.append(BOOLEAN_AUTHORIZATION_GUIDANCE)
    if semantic_submit and str(child_payload.get("output_profile_id") or "") == "plan-synth":
        guidance.extend([
            "Plan Synth status fields are intentionally distinct: top-level "
            "`status` is only `completed` or `failed`; nested `report.status` "
            "is only `passed`, `failed`, `blocked`, or `suspended`. A successful "
            "review therefore uses `status: completed`, `report.status: passed`, "
            "and `recommendation: approve`.",
        ])
    if not semantic_submit:
        guidance.append(
            "`fanout_id`, `stage_id`, `child_id`, `run_id`, `role_instance`, "
            "and `status` must stay as top-level payload fields; do not place "
            "them only inside `report`."
        )
    if has_contract_snapshot:
        verification_prefix = "" if semantic_submit else "verification_result."
        if child_payload.get("candidate_host_evidence_ref"):
            guidance.append(
                "Read candidate-host-execution and its bound fact/media sources. You may consume "
                f"only its receipt_id values in `{verification_prefix}host_execution_receipt_ids` beside verdict, preserving the source "
                "operation's identity. An available host observation has no prefilled local probe row. "
                "These are execution facts, not Impl reusable receipts or "
                "your fresh probe_receipts. Do not repeat a command solely because reusable=false; "
                "that flag governs Impl self-check reuse. Independently judge every required "
                "acceptance criterion and product report; host exit 0 supplies no product verdict."
            )
        guidance.extend([
            "If required input delivery fails, use execution_status=failed, "
            "verdict=abstained, failure_class=reader_execution_failure and durable "
            "diagnostic evidence_refs. An incomplete read can report this technical "
            "failure; it cannot establish a product verdict or passing requirements.",
            f"For `{verification_prefix}requirement_results[].status`, use only "
            "`passed`, `failed`, `blocked`, `waived`, or `not_applicable`; "
            "a `rejected` verdict requires at least one `failed` requirement.",
            "Reuse only listed `reusable_impl_receipts`; record their ids in "
            f"`{verification_prefix}reused_command_receipt_ids`. New canonical "
            "checks in `probe_receipts` must preserve exact `command_id`, `command`, "
            "`command_digest`, and `target_commit`; no substitutions. Passing needs "
            "status=passed, exit_code=0, and durable report/probe evidence refs.",
            "For a rejected or blocked verdict, replace the sample with exact "
            "`rework_items`: classify missing/incomplete/incorrect/unverified/blocked "
            "and state observed gap, required delta, scope, done_when, next gate, "
            "and owner.",
        ])
    return guidance, semantic_submit, result_prefix


def _plan_failure_submission_bound(payload: Mapping[str, Any]) -> bool:
    validation = payload.get("plan_candidate_validation")
    return bool(
        payload.get("semantic_result_submit_mode") == "blocking"
        and payload.get("operation_id")
        and payload.get("output_profile_id") == "workflow-read"
        and isinstance(validation, Mapping) and isinstance(validation.get("manifest"), Mapping)
        and str(payload.get("canonical_failure_event") or "").strip()
    )


def render_fanout_submit_commands(
    *,
    success_command: str,
    failure_command: str,
    semantic_submit: bool,
    child_payload: Mapping[str, Any],
) -> list[str]:
    if semantic_submit:
        label = "Submit this operation's result:" if _plan_failure_submission_bound(child_payload) else "Success command:"
        return [label, "```bash", success_command, "```", ""]
    return [
        "Success command:",
        "```bash",
        success_command,
        "```",
        "",
        "Failure command:",
        "```bash",
        failure_command,
        "```",
        "",
    ]


def _render_plan_candidate_policy(
    validation: Mapping[str, Any],
) -> list[str]:
    """Render the pinned Plan admission limits before candidate authoring."""

    writer_policy = validation.get("writer_policy")
    writer_policy = writer_policy if isinstance(writer_policy, Mapping) else {}
    work_units = writer_policy.get("work_units")
    work_units = work_units if isinstance(work_units, Mapping) else {}
    split_quality = work_units.get("split_quality")
    split_quality = (
        split_quality if isinstance(split_quality, Mapping) else {}
    )
    metadata = validation.get("metadata")
    metadata = metadata if isinstance(metadata, Mapping) else {}
    task_pipeline = metadata.get("task_pipeline")
    task_pipeline = task_pipeline if isinstance(task_pipeline, Mapping) else {}
    candidate = task_pipeline.get("candidate")
    candidate = candidate if isinstance(candidate, Mapping) else {}

    policy_rows: list[str] = []
    from zf.runtime.plan_candidate_owner_review import DIAGNOSIS_FEEDBACK_GUIDANCE, bound_candidate_diagnosis
    from zf.runtime.plan_artifact_package import required_plan_ports

    manifest = validation.get("manifest")
    if isinstance(manifest, Mapping) and bound_candidate_diagnosis(manifest.get("trigger_payload")):
        policy_rows.append("- candidate_diagnosis_only authorizes independent diagnosis and zero Writers. "
                           "Retain findings and source refs. Only a genuine blocking Owner decision warrants an "
                           "owner_review draft for independent Critic review. With no remaining Owner question submit "
                           "candidate_kind=diagnosis_review, execution_status=completed, result_semantics=artifact_production, "
                           "recommendation=abstain, summary, owner_decision_items=[]. "
                           f"{DIAGNOSIS_FEEDBACK_GUIDANCE} Include one finding_results "
                           "row per signed candidate_obligations finding_id: outcome (supported/refuted/unknown), explanation, "
                           "evidence_refs=[control_result_ref.ref]. Clear executable task_map_ref, backlog_ref and plan_ports "
                           "from the draft. For either draft kind use review_draft={markdown: nonempty Markdown text, "
                           "source_index: source-index.v1 object with tasks carrying task_id, source_key, source_ref "
                           "and source_excerpt} in the signed result when files are unavailable. "
                           "Do not write any extra files. Otherwise bind existing plan_artifact_ref + plan_artifact_sha256 "
                           "and source_index_ref + source_index_sha256 instead. Use this operation's result validate "
                           "and result submit commands below.")
        return policy_rows

    ports = required_plan_ports(flow_kind=str(metadata.get("flow_kind") or ""), metadata=metadata)
    authored_ports = list(dict.fromkeys([
        *(name for name in ports if name not in {"goal_claim_set", "planning_result"}),
        "source_index",
    ]))
    policy_rows.append("- required Plan inputs/outputs: " + ", ".join(f"`{name}`" for name in authored_ports))
    policy_rows.append(
        "- Preserve current immutable input refs when already supplied. Author missing outputs "
        "through top-level `plan_ports` or the documented named refs; do not rewrite intake "
        "or copy the full skill-adapter catalog into the result. The Kernel derives "
        "`goal_claim_set` and `planning_result`."
    )
    if "candidate_quality_source" in writer_policy:
        policy_rows.append(
            "- candidate quality source: "
            f"`{writer_policy['candidate_quality_source']}`"
        )
    if "enabled" in work_units:
        policy_rows.append(
            f"- work-unit splitting enabled: `{bool(work_units['enabled'])}`"
        )
    if "mode" in split_quality:
        policy_rows.append(
            f"- split-quality mode: `{split_quality['mode']}`"
        )
    if "max_scope_files" in split_quality:
        policy_rows.append(
            "- maximum scope paths per task: "
            f"`{split_quality['max_scope_files']}` (`0` means unbounded)"
        )
    if "max_acceptance_criteria" in split_quality:
        policy_rows.append(
            "- maximum acceptance criteria per task: "
            f"`{split_quality['max_acceptance_criteria']}` "
            "(`0` means unbounded)"
        )
    if "require_validation_surface" in split_quality:
        policy_rows.append(
            "- validation surface required: "
            f"`{bool(split_quality['require_validation_surface'])}`"
        )
    rolling_smoke = str(candidate.get("rolling_smoke") or "").strip()
    if rolling_smoke:
        policy_rows.append(f"- rolling smoke policy: `{rolling_smoke}`")
        if rolling_smoke == "required":
            policy_rows.append(
                "- every task must mark at least one validation command with "
                "`rolling_smoke: true`, `deterministic: true`, "
                "`reusable: true`, and tier `static` or `runtime`"
            )
    if not policy_rows:
        return []
    return [
        "## Effective Plan Admission Policy (kernel-pinned)",
        "",
        "Apply these hard constraints before authoring the first candidate; "
        "do not wait for validation diagnostics to discover them.",
        *policy_rows,
        "",
    ]


def prepare_profiled_stage_result(
    *,
    state_dir: Path,
    child_payload: Mapping[str, Any],
    success_payload: Mapping[str, Any],
    run_id: str,
    cli_command: str,
) -> tuple[str, list[str]]:
    from zf.runtime.call_result_adapters import ControlResultAdapterRegistry

    profile_id = str(child_payload.get("output_profile_id") or "")
    profile_revision = str(child_payload.get("output_profile_revision") or "")
    profile = ControlResultAdapterRegistry().profile(profile_id, profile_revision)
    semantic_body = success_payload.get(profile.semantic_field)
    semantic_body = semantic_body if isinstance(semantic_body, Mapping) else {}
    semantic_body = {
        key: value
        for key, value in semantic_body.items()
        if key not in _IMMUTABLE_RESULT_FIELDS
    }
    is_discovery = (profile_id == "workflow-read"
                    and child_payload.get("canonical_success_event") == "flow.discovery.child.completed")
    preview_lines = []
    if is_discovery and not child_payload.get("judge_specialist_obligation"):
        from zf.runtime.product_acceptance import product_acceptance_binding_from_package, product_acceptance_report_template

        package_ref = child_payload.get("plan_artifact_package_ref")
        package_digest = child_payload.get("plan_artifact_package_digest")
        if package_ref and package_digest:
            binding = product_acceptance_binding_from_package(
                state_dir, {"ref": package_ref, "sha256": package_digest},
            )
            if binding.get("spec"):
                semantic_body.setdefault("product_acceptance_report", product_acceptance_report_template(
                    spec=binding["spec"], spec_ref=binding["spec_ref"], spec_digest=binding["spec_digest"],
                    candidate_ref=str(child_payload.get("candidate_ref") or ""),
                    target_commit=str(child_payload.get("target_commit") or ""),
                ))
                from zf.core.config.product_acceptance_agent import PRODUCT_AGENT
                if child_payload.get("role_instance") == PRODUCT_AGENT:
                    from zf.runtime.product_acceptance_agent import check_template
                    from zf.runtime.product_preview import preview_guidance

                    preview_lines = preview_guidance(binding["spec"])
                    semantic_body["product_acceptance_report"]["independent_checks"] = check_template(
                        binding["spec"], child_payload["operation_id"], child_payload.get("attempt_id", ""))
    output_names = [
        str(port.get("name") or "").strip()
        for port in child_payload.get("workflow_output_ports") or []
        if isinstance(port, Mapping) and str(port.get("name") or "").strip()
    ]
    if output_names:
        outputs = (
            dict(semantic_body.get("outputs") or {})
            if isinstance(semantic_body.get("outputs"), Mapping)
            else {}
        )
        for name in output_names:
            outputs.setdefault(name, "")
        semantic_body["outputs"] = outputs
    command, scratch = prepare_result_file_command(
        state_dir=state_dir,
        result_scratch_ref=str(
            child_payload.get("result_scratch_ref")
            or (
                f"tmp/result-submit/{child_payload['operation_id']}/"
                f"{child_payload.get('attempt_id') or run_id}/result.json"
            )
        ),
        operation_id=str(child_payload["operation_id"]),
        attempt_id=str(child_payload.get("attempt_id") or ""),
        cli_command=cli_command,
        semantic_template=semantic_body,
        bound_attempt=str(child_payload.get("attempt_id") or "") if profile_id == "thin-judge-goal-closure" else "",
    )
    plan_failure_bound = _plan_failure_submission_bound(child_payload)
    failure_guidance = (
        "- If unavailable required input or a tool or control-plane failure prevents producing the Plan, preserve partial artifacts "
        "and record the actual cause and evidence in this scratch: `execution_status=failed`, "
        "`recommendation=abstain`, a specific `summary`, and `findings` as a list. "
        "Use the same validation and submission commands for this execution failure. "
        "Correct repairable validation errors in place. Keep a business rejection in its independent review "
        "and use the Owner-review draft only for a genuine blocking decision."
        if plan_failure_bound else
        "- For failure, set `execution_status`/`verdict` and exact findings before running the same command."
    )
    lines = [
        "## Output Contract",
        "",
        f"- profile: `{profile_id}` revision `{profile_revision}`",
        f"- schema: `{profile.schema_version}`",
        *result_workspace_guidance(scratch),
        "- The authorized template JSON root is the complete "
        f"`{profile.semantic_field}` body; author fields for the actual outcome at the root. "
        f"Do not wrap it under `{profile.semantic_field}` or add identity fields. "
        "The Kernel supplies immutable identity and selects the canonical event.",
        "- For file-based submission only, update the prefilled scratch in place. With apply_patch use "
        "`*** Update File`; never delete, add, move, or recreate the scratch path.",
        failure_guidance,
        *preview_lines,
        "- Complete authoring contract: this briefing, prefilled result, and skills. "
        "Do not inspect ZaoFu runtime source/tests/examples/package for hidden fields.",
        "- Submit authorization is transport-owned; do not print or inspect it.",
        "",
    ]
    if (child_payload.get("task_id")
            and (child_payload.get("handoff_authority_contract") or {}).get("operation_type") == "fanout_reader_child"):
        lines.append("- Semantic progress checkpoint: `artifact recover` (role skill).")
    if profile_id in {"task-verify", "candidate-verify"}:
        from zf.runtime.reader_submission_guidance import verifier_failure_schema_guidance

        # Keep outputs outside the checkout, signed result and any prior attempt.
        output = Path(tempfile.mkdtemp(prefix="probe-", dir=scratch.parent))
        lines.extend([
            "- Local verification output only: before a permitted local probe that declares "
            "ZF_EVIDENCE_DIR, run this export in the same shell as the unchanged command. "
            "Use this fresh directory only for the declared outputs. Retain exact evidence references. "
            "It does not authorize a host command, replace container evidence, or change the input contract.",
            "```bash",
            "export ZF_EVIDENCE_DIR=" + shlex.quote(str(output)),
            "```",
        ])
        lines.append(verifier_failure_schema_guidance(
            owner=str(semantic_body.get("verification_owner") or "task_verify"),
            tier=str(semantic_body.get("verification_tier") or "runtime"),
            submit_command=render_result_validate_command(command) + " --submit",
        ))
        lines.append(
            "- Read-only Verify: prefer the Success command below with only `--scratch` "
            "replaced by `--stdin`. Read the signed template, then supply the complete "
            "verification JSON for the observed outcome via a quoted heredoc. This replaces "
            "the scratch editing step, including when file edits are unavailable. Keep all "
            "required evidence and use the same input mode for preflight corrections. "
            "Do not switch transports after admission or a denial of submission authority."
        )
        lines[7:7] = [
            "- Verification command IDs are a closed set. Use `command_id` only "
            "for an exact command in the frozen verification contract; "
            "record extra independent probes without `command_id` and attach "
            "their command/evidence through requirement reproduction evidence.",
        ]
    if (profile_id == "candidate-verify" or is_discovery) and semantic_body.get("product_acceptance_report"):
        lines.extend([
            "- Candidate Product Acceptance is separate from task requirement rows: "
            "verify every mandatory product journey/assertion on this target, even "
            "when task rows carry `verification_owner=task_verify`. Do not defer "
            "mandatory product coverage to siblings or synth.",
            "- Product report evidence requires an object with exact ref and sha256. "
            "Use the current tool-output sidecar descriptor. Task-row not_applicable does not waive product coverage.",
            "- A tool chunk ID alone has no digest. When this contract permits observed evidence, "
            "follow the evaluator's evidence collection guidance. Check the current attempt's "
            "`artifact recover` output for `work_record_publish`. Use its command to persist actual "
            "observations on this operation (target, assertion IDs, commands, exit codes, outputs and tool IDs, "
            "with `evidence_files: []` for read-only work). Cite the returned `work_record_ref` with its "
            "exact ref and sha256 only for supported assertions. Preserve all required raw bytes, native "
            "receipts and independent probe obligations. Abstain if required evidence is still unavailable.",
            "",
        ])
        if is_discovery:
            lines.append("- Replace the root `summary` with your discovery outcome. Record the observed "
                         "`open_p0_p1_gap_count` and any bounded `gap_tasks`. The aggregate can read your "
                         "accepted Product Acceptance report. Cite any additional evidence in root `evidence_refs`.")
    if output_names:
        output_fields = ", ".join(f"`outputs.{name}`" for name in output_names)
        lines[7:7] = [
            f"- Required stage output bodies: {output_fields}. Replace every "
            "prefilled empty value with the complete non-placeholder artifact body "
            "before submission.",
        ]
    if str(child_payload.get("result_semantics") or "") == "artifact_production":
        lines[7:7] = [
            "- Artifact-production status rule: `execution_status` reports whether "
            "this role produced its required outputs, not whether the inspected "
            "subject is healthy. Keep it `completed` when outputs are complete, "
            "including with high/critical findings or `needs_rework`/`reject`; use "
            "`failed` only when the assigned output cannot be produced.",
        ]
    if (
        child_payload.get("workflow_output_ports")
        and child_payload.get("required_delivery_artifacts")
    ):
        lines[7:7] = [
            "- Stage-scope rule: produce this stage's `workflow_output_ports`. "
            "Run-level `required_delivery_artifacts` assigned to downstream stages "
            "are not missing outputs for this operation and must not make it fail.",
        ]
    plan_candidate_validation = child_payload.get("plan_candidate_validation")
    if isinstance(plan_candidate_validation, Mapping):
        lines.extend(_render_plan_candidate_policy(plan_candidate_validation))
        validate_command = render_result_validate_command(command) + " --summary"
        submit_label = "operation result submission command" if plan_failure_bound else "Success command"
        lines.extend([
            "- Plan candidate rule: after authoring, run only the pre-submit "
            "validation command below. It uses the same runtime evaluator as "
            "formal Plan admission and does not consume the submit capability.",
            "- If validation fails, edit this same scratch/artifact set from the "
            "structured diagnostics and rerun validation in this turn. After exit "
            f"0, the next tool call MUST be the {submit_label}; do not run any "
            "other audit, search, test, or readback.",
            "- On validation or submission rejection, follow structured "
            "diagnostics only; do not reverse-engineer the harness.",
            "- The validation output is bounded; omit `--summary` from the same "
            "command to inspect the complete report when needed.",
            "",
            "Plan candidate pre-submit validation:",
            "```bash",
            validate_command,
            "```",
            "",
        ])
    elif profile_id in {"task-verify", "candidate-verify"} or is_discovery:
        command = render_result_validate_command(command) + " --submit"
        operation_id = str(child_payload.get("operation_id") or "").strip()
        lines.extend([
            "- Once the result scratch and evidence are ready, run the Success command below. "
            "It preflights schema, pinned contract and Product Acceptance, then submits "
            "immediately only if preflight passes, without another model turn.",
            "- On rejection, correct this same scratch using structured diagnostics. "
            "Submission still checks current authority, target and evidence; preflight "
            "alone is not admission or a product verdict. Do not repeat completed reads/tests.",
            "",
            "Success command:",
            "```bash",
            command,
            "```",
        ])
        if operation_id:
            lines.append(
                f"The atomic command above performs the `result submit --operation "
                f"{operation_id}` operation after validation."
            )
        lines.append(
            "The validation portion does not consume the submit capability; "
            "`--submit` invokes it atomically only after preflight passes."
        )
    else:
        lines.extend([
            "- Terminal submit rule: once the required artifacts and prefilled "
            "result are complete, the next tool call MUST be the Success command "
            "below. Do not run a post-authoring audit, search, test, or result "
            "readback; `result submission` performs deterministic schema/admission "
            "validation and returns structured diagnostics on rejection.",
            "- On rejection, follow structured diagnostics only; do not "
            "reverse-engineer the harness.",
            "",
        ])
    if child_payload.get("program_step_ref"):
        from zf.runtime.workflow_program_dispatch import briefing
        lines[:0] = [*briefing(state_dir, child_payload["program_step_ref"]), ""]
    return command, lines


def prepare_writer_execution_card(
    *,
    state_dir: Path,
    task_item: Mapping[str, Any],
    task_payload: Mapping[str, Any],
    completion_payload: Mapping[str, Any],
    run_id: str,
    cli_command: str,
    completion_command: str,
    blocked_command: str,
) -> tuple[str, str, dict[str, Any], list[str]]:
    display = compact_stage_context({**task_item, **task_payload})
    if (
        str(task_item.get("semantic_result_submit_mode") or "") != "blocking"
        or not str(task_item.get("operation_id") or "").strip()
    ):
        return completion_command, blocked_command, display, []
    is_task_impl = task_payload.get("task_pipeline_stage") == "impl"
    target = completion_payload.get("source_commit") if is_task_impl else None
    command, scratch = prepare_result_file_command(
        state_dir=state_dir,
        result_scratch_ref=str(
            task_item.get("result_scratch_ref")
            or (
                f"tmp/result-submit/{task_item['operation_id']}/"
                f"{task_item.get('attempt_id') or run_id}/result.json"
            )
        ),
        operation_id=str(task_item["operation_id"]),
        attempt_id=str(task_item.get("attempt_id") or ""),
        cli_command=cli_command,
        semantic_template={
            "schema_version": "implementation-result.v1",
            "execution_status": "completed",
            "verdict": "passed",
            "failure_class": "none",
            "blocker_kind": "none",
            "target_commit": target or "<HEAD commit>",
            "changed_files": [],
            "evidence_refs": ["<implementation summary artifact or event ref>"],
            "self_check": dict(completion_payload.get("impl_self_check") or {}),
            "known_gaps": [],
            "summary": "<concise implementation outcome>",
        },
    )
    if is_task_impl:
        command = render_result_validate_command(command) + " --submit"
    lines = [
        "## Output Contract",
        "",
        "- profile: `implementation` revision `1`",
        *result_workspace_guidance(scratch),
        f"- For manual submission edit the complete semantic result at `{scratch}`.",
        "- Update the prefilled scratch file in place. With apply_patch use "
        "`*** Update File`; never delete, add, move, or recreate the scratch path.",
        "- Blocked: execution_status=failed/verdict=blocked; target_commit=observed HEAD, "
        "changed_files=actual diff, evidence_refs=durable refs. Clear template slots and "
        "unexecuted self-check rows; unknown facts may be empty. Submit normally.",
        "- Input delivery failure: execution_status=failed, verdict=blocked, "
        "failure_class=blocker_kind=reader_execution_failure. Attach durable diagnostics/summary; "
        "incomplete reads never justify success or product rejection.",
        "- Capsule/briefing/snapshot version conflict: stop; set failure_class=blocker_kind="
        "task_context_stale and cite conflicting revisions. Request context repair, not scope expansion.",
        "- If the blocker proves this task contract is unsatisfiable inside "
        "its allowed paths, set both `failure_class` and `blocker_kind` to "
        "one of `task_contract_unsatisfiable`, `upstream_contract_gap`, or "
        "`scope_contract_gap`; keep `none` for ordinary product failures.",
        "- Kernel supplies operation/run/task/attempt identity and selects "
        "the canonical success or failure event.",
        "- Self-check command IDs are a closed set. Include a command receipt "
        "only for an exact command already present in the prefilled template; "
        "record extra checks as evidence instead of inventing a `command_id`.",
        "- Manual evidence recovery only: read done-contract's lookup method. Hooks use --actor, not --task; "
        "`event:<id>` can cite short output. Read truncated command previews in full.",
        "",
    ]
    if not is_task_impl:
        lines.append(BOOLEAN_AUTHORIZATION_GUIDANCE)
    return command, command, display, lines


__all__ = [
    "ARTIFACT_DELIVERY_RESULT_GUIDANCE",
    "compact_stage_context",
    "prepare_fanout_result_guidance",
    "prepare_profiled_stage_result",
    "prepare_result_file_command",
    "prepare_writer_execution_card",
    "render_fanout_submit_commands",
    "render_review_subject_lines",
]
