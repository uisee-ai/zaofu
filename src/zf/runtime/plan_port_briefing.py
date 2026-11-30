"""Briefing text for Planner-owned Plan Artifact Package ports."""

from __future__ import annotations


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
        "Test Matrix has exactly one command registry: `test_matrix.commands[]`; never redefine commands under `tests[]`.",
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


__all__ = ["plan_port_contract_lines"]
