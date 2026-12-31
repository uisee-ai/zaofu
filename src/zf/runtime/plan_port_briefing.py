"""Briefing text for Planner-owned Plan Artifact Package ports."""

from __future__ import annotations


def inline_plan_contract_lines() -> list[str]:
    return [
        "For this direct Plan, submit the task map inline. Put task_map and source_index bodies "
        "in top-level plan_ports and the Markdown plan in report.plan_md. The Kernel writes these files. "
        "Omit task_map_ref, source_index_ref and plan_artifact_ref for inline outputs.",
        "Each exclusive file has one owner. Keep writable paths disjoint, including across waves.",
        *_plan_execution_contract_lines(),
    ]


def plan_artifact_contract_lines() -> list[str]:
    return [
        "Plan stages must produce a durable markdown plan artifact, not transcript-only prose.",
        "Write plan artifacts inside the assigned project workdir using workdir-relative paths such as `docs/plans/<name>.md` or `artifacts/<stage>/<name>.json`. Never write the configured state dir or root project directly.",
        "Include the same workdir-relative `plan_artifact_ref` or `plan_ref` in `artifact_refs`; the Kernel relocates admitted refs into canonical runtime artifact storage and computes their digests.",
        "When a task map is produced, include `task_map_ref`; when source coverage is available, include `source_index_ref`.",
        "Prefer exactly one Task Map producer: `task_map_ref` pointing to the workdir-relative JSON artifact. Do not duplicate the full Task Map inline in `task_map` or a `plan_ports` task-map descriptor unless the output contract explicitly requires another representation. If more than one representation is returned, every copy MUST contain identical JSON; Runtime rejects stale copies as `task_map_producer_mismatch`. Do not manually diff or print Task Map producers; the pre-submit validator performs the identity check. `exclusive_files` has exactly one owner even when tasks are serialized. Writer `allowed_paths` are writable scopes and cannot overlap across tasks or waves; keep sibling-owned read-only files out of another task's allowed_paths.",
        *_plan_execution_contract_lines(),
    ]


def _plan_execution_contract_lines() -> list[str]:
    return [
        "For a retry of the same task-map generation, reuse the admitted source_index content exactly. "
        "Keep requirement_spec bound to its supplied artifact reference, never a Git revision or an invented path.",
        "When implementation must start from a non-default existing target, put its immutable git commit in top-level `task_map.target_commit`; do not leave the only baseline binding under metadata or prose.",
        "If the plan splits work across more than one parallel bundle of writers (exclude verify-only tasks with write_free=true and empty write scope), it MUST include one separate task with `root_owner_class: \"assembly\"` that owns the shared entrypoint/wiring and merges the bundles. The writer fanout admission rejects a multi-bundle task_map lacking it and forces a replan — declare the assembly task up front.",
        "Set task_map.workspace_root_owner_required=true only when this delivery must change or validate a root-level scaffold/entrypoint; then assign that root path to one task. Do not infer it from a local leaf patch.",
        "Each task_map validation.commands[] tier must use the canonical vocabulary `static`, `runtime`, `e2e`, or `manual_evidence`. Common producer aliases are normalized at admission, but unknown tiers fail closed; use `static` for setup/install/build checks rather than inventing a `setup` tier.",
        "When the active v4 Task Pipeline requires rolling smoke, every task must mark at least one cheap deterministic reusable `static` or `runtime` command with JSON boolean `rolling_smoke: true`; `rolling_smoke` is a command selector, never a tier.",
        "For refactor plan handoff, include `scan_quality_audit_ref` and list that audit artifact in `artifact_refs`.",
        "If the workflow asks for a full manifest, emit `artifact.manifest.published` with `kind=implementation_plan` and `kind=task_map` refs before the terminal success event.",
    ]


def configure_inline_plan(runtime, child_payload, trigger, success_event, success_payload):
    """Align initial and retry templates with the direct OA materialization contract."""
    from zf.core.workflow.flow_metadata import flow_metadata_for
    from zf.runtime.task_map_mechanical_gate import uses_inline_task_map

    context = child_payload.get("plan_candidate_validation") or {}
    metadata = context.get("metadata") or flow_metadata_for(
        getattr(runtime, "config", None), str(child_payload.get("flow_kind") or ""), payload=trigger,
    )
    if success_event != "task_map.ready" or not uses_inline_task_map(metadata):
        return False
    report = success_payload["report"]
    for row in (success_payload, report):
        for key in ("task_map_ref", "plan_artifact_ref", "source_index_ref", "artifact_refs"):
            row.pop(key, None)
    report.pop("plan_ports", None)
    report.setdefault("plan_md", "## Plan\n\nReplace with the concise implementation plan.")
    return True


def software_plan_options(runtime, run_id):
    """Read the approved invocation when preparing a Planner, Critic or retry."""
    from zf.runtime.workflow_program_run_binding import admitted_program_sources

    if not run_id or not getattr(runtime, "event_log", None):
        return {}
    root = admitted_program_sources(runtime.event_log.read_all()).get(run_id)
    return {"software_program": True} if root and root.payload.get("software_program_ref") else {}


def plan_port_contract_lines(*, flow_kind: str = "", software_program: bool = False) -> list[str]:
    lines = [
        "Plan-port contract: when Controlled Artifact Inputs include portable "
        "matrix drafts, enrich them before success and return each ready body "
        "through `plan_ports` using canonical logical names such as "
        "`source_inventory`, `capability_matrix`, `acceptance_matrix`, "
        "`test_matrix`, `task_map`, and `real_e2e_matrix`.",
        "`plan_ports` MUST be a JSON array of descriptor objects shaped like "
        "`{\"logical_name\": \"acceptance_matrix\", \"schema_version\": "
        "\"acceptance-matrix.v1\", \"body\": {...}}`; do not use a "
        "`{logical_name: body}` object map.",
        "For large bodies, keep the complete JSON in an allowed workdir-relative "
        "artifact and use a descriptor `{\"logical_name\": \"execution_spec\", "
        "\"schema_version\": \"task-scoped-plan-input.v1\", "
        "\"ref\": \"artifacts/plan/execution_spec.json\", "
        "\"sha256\": \"<SHA-256 of the file bytes>\"}` instead of `body`. "
        "This also applies to product_acceptance_spec and every other plan port. "
        "Use `ref`, not `artifact_ref`; top-level `<name>_ref` alone does not "
        "declare arbitrary ports. The Kernel relocates the referenced file and "
        "checks its digest. Do not truncate bodies or enlarge the result limit.",
        "Return `plan_ports` once at the top level of the success payload; "
        "do not duplicate the matrix bodies inside `report`.",
        "Every required matrix body must set top-level `status: ready` and "
        "`metadata.enrichment_contract.status: fulfilled`; do not overwrite "
        "kernel state or claim an unadapted draft as ready.",
        "Prefer test files to nested inline programs. For filtered discovery, assign the named test "
        "to the task writing that file or declare the existing verification_read_paths. "
        "A selection running zero tests cannot satisfy acceptance. Verification scripts must be "
        "available in the project. ZF_EVIDENCE_DIR is an output directory, not a script source. "
        "Do not rely on private host caches or on scripts embedded in Plan text.",
        "Test Matrix has exactly one command registry: `test_matrix.commands[]`; never redefine commands under `tests[]`.",
        "Bind local behavior to task_verify commands that Impl can run now. Independent verification "
        "reruns them after handoff. Keep candidate_verify and human checks separate and mandatory. "
        "Omit frozen_candidate_acceptance_ids for writable tasks. For every command, including "
        "manual_evidence, omit timeout_seconds or supply a positive integer.",
        "Passing fixture: every required matrix is `status:ready` with `metadata.enrichment_contract.status:fulfilled`; Task `TASK-1` command `test-command` uses tier `runtime`, exact command `pytest -q tests/test_command.py`, and `acceptance_ids:[\"AC-1\"]`.",
        "Cross-links: capability `CAP-1` has `task_ids:[\"TASK-1\"]` and `acceptance_ids:[\"AC-1\"]`; acceptance `AC-1` has `capability_id:\"CAP-1\"`, `task_id:\"TASK-1\"`, and `verification_command_ids:[\"test-command\"]`; Test Matrix repeats the exact command and acceptance ids.",
        "A pure aggregator may validate and carry child-supplied `plan_ports`, "
        "but it must reject rather than invent missing project facts or matrix bodies.",
        "When `product_acceptance_spec` is required, return one descriptor "
        "`{\"logical_name\": \"product_acceptance_spec\", "
        "\"schema_version\": \"product_acceptance_spec.v1\", "
        "\"body\": {...}}`. The body declares `assembly_owner`, runnable "
        "`entrypoints[]` with `entrypoint_id`, `start_command`, `health_check`, "
        "`owner`; `user_journeys[]` with `journey_id`, `title`, `mandatory`, "
        "`verification_tier`; and each journey's `assertions[]` with "
        "`assertion_id`, `statement`, `observation_kind` "
        "(`api|cli|dom|interaction|state|visual`), `mandatory`. Also declare "
        "`provider_qualification`. Do not "
        "invent workflow run, plan revision, or task-map generation; the Kernel "
        "binds those identities while building the current Plan Artifact Package.",
        "Product Acceptance shape example (replace example semantics with the "
        "confirmed requirement; this is not evidence): "
        "`{\"logical_name\":\"product_acceptance_spec\","
        "\"schema_version\":\"product_acceptance_spec.v1\",\"body\":{"
        "\"assembly_owner\":\"ASSEMBLY\",\"entrypoints\":[{"
        "\"entrypoint_id\":\"cli\",\"start_command\":\"python -m app\","
        "\"health_check\":\"python -m app --help\",\"owner\":\"ASSEMBLY\"}],"
        "\"user_journeys\":[{\"journey_id\":\"J1\",\"title\":\"Run the application\","
        "\"mandatory\":true,\"verification_tier\":\"e2e\",\"assertions\":[{"
        "\"assertion_id\":\"A1\",\"statement\":\"The actual command produces the required output\","
        "\"observation_kind\":\"cli\"}]}],"
        "\"provider_qualification\":{\"required_for_goal\":false,\"providers\":[],\"ttl_seconds\":0}}}`",
        "Human review contract: the Plan must expose PRD outcomes, SDD slice "
        "boundaries plus input/output or data/event contracts, TDD expected "
        "results plus evidence paths and pass/fail rules, and a stable Decision "
        "Register. Do not claim `derived_plan_full` when these are only implied "
        "by task titles, source excerpts, or command names.",
    ]
    if str(flow_kind or "").strip().lower() in {"prd", "issue"}:
        lines.append(
            "Preserve each original AC and its source. For a mixed AC split the evidence by stage. "
            "Task and candidate checks cover implementation, tests and constraints including no unauthorized push. "
            "After approval, verify the target via ship.completed. Final push counts require separate Git evidence. "
            "Never require future delivery receipts in a candidate journey. "
            "Reserve evidence_stage=post_delivery for explicitly required human acceptance."
        )
        lines.append(
            "For each cross-task risk (migration, revocation, shared resources, replica takeover), "
            "declare an integration_checks entry with check_id, task_ids, assertion and integration_check_ids "
            "on an independent Reader. List affected existing tests in regression_paths. Identify a single "
            "participating task covering each path in allowed_paths, or use verification_read_paths for "
            "read-only regression checks. Preserve the original acceptance and do not widen permissions."
        )
        lines.append(
            "For mandatory browser journeys, identify how the independent Reader can run the application and "
            "exercise the UI. If host verification is needed, link the acceptance IDs to a runnable "
            "candidate_verify e2e command and declare individual evidence files in producer_paths under "
            "ZF_EVIDENCE_DIR/. Flag missing permissions or tooling before approval. Unit tests and health "
            "checks alone cannot prove browser interactions."
        )
    if not software_program:
        lines.append("If declaring product_milestones, use only milestone_id, task_ids, journey_ids and "
                     "interfaces (formal port SHA-256 map or {}). Assign independent Readers. Keep final-only "
                     "journeys with verification_owner=candidate_verify outside milestones.")
    if software_program:
        lines.append("For separable product journeys, declare product_milestones in the Product Acceptance spec. "
                     "Each milestone has exactly four fields: milestone_id, task_ids, journey_ids, and interfaces (formal Plan port name to SHA-256). "
                     "Put each journey's Reader role_instance in candidate_reader_assignments. Independent interim review uses integrated commits and original "
                     "smoke receipts. For each slice, mark the reusable commands that actually exercise its mandatory "
                     "user-facing assertions as rolling_smoke; check their entrypoint, selected tests and expected observable output. "
                     "Task Verify runs on a different commit. Use the matching Task Map AC ID as the assertion_id or bind assertions with acceptance_refs "
                     "([{\"task_id\":\"T1\",\"acceptance_id\":\"AC1\"}]). Only use that slice’s stage-owned ACs in a milestone. "
                     "Keep journeys requiring the assembled product mandatory with verification_owner=candidate_verify, "
                     "outside product_milestones and assigned to a final Candidate Reader. Preserve mandatory journeys and assertions "
                     "on successor Plans and retest them on the final candidate.")
    if str(flow_kind or "").strip().lower() == "issue":
        lines.append(
            "Issue compatibility: regression coverage belongs in the canonical "
            "`test_matrix` port; `regression_test_matrix` is a delivery alias, "
            "not a second logical port or mandatory duplicate file."
        )
    return lines


__all__ = [
    "configure_inline_plan",
    "inline_plan_contract_lines",
    "plan_artifact_contract_lines",
    "plan_port_contract_lines",
]
