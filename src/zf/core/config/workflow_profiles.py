"""flowProfile — 工作流形状随发行库(doc 90 §9.12,V2)。

schemaProfile(A2)的同手法应用于**拓扑本身**:scan/plan/lane 链/judge
的完整形状以 `/vN` 不可变形状发行,项目 yaml 只剩参数。展开产物全部是
既有原语(canonical stages + lane_pipeline + dag.schema_profile),进
单一 ZfConfig——无第二控制面、无第二 scheduler。

形状基线:hermes cj-min R21-R24 实跑 24 轮的 scan/plan/lane 形状
(/v1 冻结;形状再变发 /v2)。

三源守门(V2):用户手写 stages 最高——profile 展开的 stage 若与手写
同 trigger,跳过该 stage 并 stderr WARN(与 G3 lane 物化同一规则)。
"""

from __future__ import annotations

import sys
from typing import Any

from zf.core.config.input_delivery import input_delivery_parameter

from zf.core.events.module_parity import (
    MODULE_PARITY_SCAN_COMPLETED,
    MODULE_PARITY_SCAN_FAILED,
    MODULE_PARITY_SCAN_REQUESTED,
)


GOAL_CLOSURE_SYNTHESIZED = "goal.closure.synthesized"
GOAL_CLOSURE_SYNTHESIS_FAILED = "goal.closure.synthesis.failed"


class WorkflowProfileError(ValueError):
    """profile 引用/参数错误——envelope/loader 包装为 ConfigError。"""


_KNOWN_PARAM_KEYS = frozenset({
    "flowProfile", "flow_profile",
    "lanes", "laneCount", "lane_count",
    "assembly", "budgets",
    "laneRoleTemplate", "lane_role_template",
    "entryTrigger", "entry_trigger",
    "scan", "judgeRole", "judge_role", "planCriticRole", "plan_critic_role",
    "schemaProfile", "schema_profile",
})
_KNOWN_PARAM_KEYS_V3 = _KNOWN_PARAM_KEYS | frozenset({
    "inputDeliveryMode", "input_delivery_mode",
    "objectiveRef", "objective_ref",
    "targetRef", "target_ref",
    "sourceRoot", "source_root",
    "targetRoot", "target_root",
    "parityScope", "parity_scope",
    "gapLoop", "gap_loop",
    "verifyRescan", "verify_rescan",
    "completionThreshold", "completion_threshold",
    "postVerifyDiscovery", "post_verify_discovery",
    "goalProfile", "goal_profile",
    "qualityFloor", "quality_floor",
    "evidencePolicy", "evidence_policy",
    "environmentPolicy", "environment_policy",
    "projectionPolicy", "projection_policy",
    "deliveryPolicy", "delivery_policy",
    "moduleParityRole", "module_parity_role",
    "verifyBridgeRole", "verify_bridge_role",
    "verifyBackend", "verify_backend",
    "roleDefaults", "role_defaults",
    "roleSkillBundles", "role_skill_bundles",
    "semanticSubmitProfiles", "semantic_submit_profiles",
    "artifactPackageMode", "artifact_package_mode",
    "productAcceptanceMode", "product_acceptance_mode",
})
_COMMON_PRODUCT_FLOW_KEYS = frozenset({
    "inputDeliveryMode", "input_delivery_mode",
    "flowProfile", "flow_profile",
    "lanes", "laneCount", "lane_count",
    "backend",
    "verifyBackend", "verify_backend",
    "entryTrigger", "entry_trigger",
    "taskMapRef", "task_map_ref",
    "roleDefaults", "role_defaults",
    "roleSkillBundles", "role_skill_bundles",
    "qualityFloor", "quality_floor",
    "evidencePolicy", "evidence_policy",
    "environmentPolicy", "environment_policy",
    "projectionPolicy", "projection_policy",
    "deliveryPolicy", "delivery_policy",
    "postVerifyDiscovery", "post_verify_discovery",
    "planCriticRole", "plan_critic_role",
    "semanticSubmitProfiles", "semantic_submit_profiles",
    "artifactPackageMode", "artifact_package_mode",
    "productAcceptanceMode", "product_acceptance_mode",
    "taskPipeline", "task_pipeline",
    "planInputPolicy", "plan_input_policy",
})
_KNOWN_ISSUE_FLOW_KEYS = _COMMON_PRODUCT_FLOW_KEYS | frozenset({
    "topology",  # light(default single lane goal loop) | fanout
    "issueRef", "issue_ref",
    "targetRef", "target_ref",
    "triageRole", "triage_role",
    "fixRolePattern", "fix_role_pattern",
    "targetRoot", "target_root",
    "verifyRolePattern", "verify_role_pattern",
    "discoveryRole", "discovery_role",
    "judgeRole", "judge_role",
})
_KNOWN_PRD_FLOW_KEYS = _COMMON_PRODUCT_FLOW_KEYS | frozenset({
    "milestoneHandoff", "milestone_handoff",
    "artifactWorkerCgroups", "artifact_worker_cgroups",
    "reviewInputMaxBytes", "review_input_max_bytes",
    "reviewInputMaxPages", "review_input_max_pages",
    "planCriticEnabled", "plan_critic_enabled",
    "planReview", "plan_review",
    "planMode", "plan_mode",
    "prdReadiness", "prd_readiness",
    "changeSurface", "change_surface",
    "candidateVerifyWidth", "candidate_verify_width",
    "skipScan", "skip_scan",
    "roleReasoningEfforts", "role_reasoning_efforts",
    "readonlyTransport", "readonly_transport",
    "roleTransports", "role_transports",
    "topology",  # 批D: fanout(默认)| light(单 lane goal 环)
    "prdRef", "prd_ref",
    "targetRef", "target_ref",
    "scanRoles", "scan_roles",
    "stageTeams", "stage_teams", "runBoard",
    "planRole", "plan_role",
    "implRolePattern", "impl_role_pattern",
    "verifyRolePattern", "verify_role_pattern",
    "discoveryRole", "discovery_role",
    "judgeRole", "judge_role",
    "targetRoot", "target_root",
    "stack",
})

# refactor-flow/v1 的 scan child 缺省三件套(id 即专长;指令正文住
# skills/PRD,经 instruction_ref 在 briefing 期物化 —— W1)。
_SCAN_CHILDREN_V1 = ("scan-contract", "scan-runtime", "scan-verification")

_PRD_SCAN_INSTRUCTIONS = [
    "This is the initial PRD scan stage, not implementation verification.",
    "Missing product code is expected before impl; record it as required work, risk, or gap input, not as a blocking scan failure.",
    "Emit success when you can read the PRD/scope and produce a useful product/technical scan report for planning.",
    "For a complete scan report, set status to passed and recommendation to approve; record downstream product decisions, implementation gaps, and planning work in findings instead of marking this scan operation needs_rework.",
    "Emit failure only when the PRD/scope cannot be read or the scan report cannot be produced.",
]

_TASK_MAP_CONTRACT_INSTRUCTIONS = [
    "Task-map hard contract: write valid JSON with top-level `schema_version` exactly `task-map.v1`.",
    "Task-map hard contract: when the workflow has a target root, include top-level `target_root` and keep all paths repo-relative.",
    "Task-map hard contract: include `shared_conventions.test_path_prefix` and package/scaffold conventions such as `package_root` and `packaging_file` when more than one task depends on them.",
    "Task-map hard contract: top-level `tasks` must be a non-empty array; each task must have a stable `task_id`, `title`, scoped `allowed_paths`, structured `validation.commands`, `acceptance_criteria`, and `blocked_by` (empty array when none).",
    "Task-map hard contract: when `allowed_paths` is non-empty, include `allowed_paths_reason` or `scope_reason` explaining the ownership boundary.",
    "Task-map hard contract: `allowed_paths` grants exclusive write ownership. No concrete path or overlapping subtree may appear in multiple tasks, even with `blocked_by`; coarsen tasks or assign one integration owner.",
    "Task-map hard contract: dependencies in `blocked_by` must reference existing task ids and must not point to a later wave.",
    "Task-map hard contract: new plans use `validation.commands[]`; each command has stable `id`, executable `command`, `acceptance_ids`, `owner`, `tier`, `deterministic`, `reusable`, and `timeout_seconds`; commands that produce required files also declare `producer_paths`. Keep commands independent; do not join them with `&&`. Legacy `verification` remains accepted only as an adapter.",
    "Task-map hard contract: downstream gates execute each canonical `command` exactly as stored. Never validate a rewritten or equivalent command; put escape-sensitive assertions in repository test/script files instead of nested `node -e` or `python -c` payloads.",
    "Task-map hard contract: acceptance entries use stable `id`, observable `statement`, `mandatory`, `verification_owner`, `verification_tier`, and `verification_command_ids`. An AC is a product outcome, not a test command or implementation step.",
    "Task-map hard contract: verification may read sibling-owned paths; do not duplicate read-only operands in `allowed_paths`. Represent each repo-relative path once (for example `app/tests/...`, not bare `tests/...`).",
    "Task-map hard contract: scaffold owners must list package metadata files they create, including `package.json`, `pyproject.toml`, `setup.py`, `setup.cfg`, `tsconfig.json`, or lockfiles.",
    "Plan handoff hard contract: produce a non-empty human-readable Markdown plan and expose it as plan_artifact_ref/plan_ref or plan_md.",
    "Plan handoff hard contract: for PRD plans, plan_md is the human review document, not a status summary; include authority/scope, one row per formal task with dependencies and verification, execution waves, traceability coverage, owner decisions, and the pre-approval impl/verify gate. Return plan_content_profile=derived_plan_full only when these sections are present; use summary_only for an intentionally abbreviated artifact.",
    "Plan handoff hard contract: preserve authority_refs and requirement_spec_ref when source requirements are available so the owner can open the original PRD beside the derived Plan.",
    "Plan handoff hard contract: preserve explicit Appendix/task acceptance mappings exactly; never round-robin ids or emit shared placeholder trace statements. Every trace row needs its source id, meaningful requirement statement, owning task(s), and evidence status; missing mapping is rework and cannot claim derived_plan_full.",
    "Plan handoff hard contract: carry named UI/UX boundaries into the integration task, preserving the exact screens and interaction requirements named in the authority.",
    "Plan review contract: the human approval entry must bind PRD user outcomes, SDD boundaries and input/output or data/event contracts, TDD expected results and evidence paths, and a stable Decision Register with affected-task and blocker impact; a task title, source excerpt, or command name alone is insufficient.",
    "Plan review contract: `owner_decision_items` must agree with the bound Decision Register. If the payload omits them, preserve the register through an explicit artifact/ref. Flag any unresolved decisions before submission.",
    "Plan handoff hard contract: produce source-index.v1 and expose source_index_ref or a source_index plan port; every task needs source_key, source_ref, and source_excerpt.",
    "Goal handoff hard contract: explicit mandatory goal_claims must be mapped through task goal_claim_ids to structured acceptance criteria and verification command ids; every command and acceptance criterion needs an owner and tier.",
    "Product planning contract: slice normal tasks by runnable user journey across the layers it needs, not by backend/frontend/test-only horizontal ownership; each slice owns its focused implementation and evidence.",
    "Product planning contract: when distinct parallel writer bundles feed one product, declare one final assembly owner for shared wiring and the real entrypoint; an independently owned write-free Verify task does not create a writer bundle; the assembly task consumes prior evidence rather than recreating it.",
    "Product Acceptance contract: when `product_acceptance_spec` is a required plan port, return one `plan_ports[]` descriptor with schema `product_acceptance_spec.v1`; declare assembly_owner, runnable entrypoints/start/health, mandatory user journeys with observable assertions, and deterministic-vs-provider qualification policy. Runtime binds workflow_run_id, plan_revision, and task_map_generation.",
]

_PRD_TASK_MAP_ONLY_INSTRUCTIONS = [
    "This PRD was already discussed and approved at PRD Preview. Do NOT rewrite the full PRD prose or generate a redundant 100KB traceability matrix.",
    "Compile the frozen approved PRD directly into a minimal, executable machine-readable task_map JSON (`schema_version: task-map.v1`).",
    "Every task must reference the frozen PRD's numbered acceptance IDs directly (`covers_ac` / `acceptance_criteria` / `validation.commands[].acceptance_ids`), declare non-overlapping `allowed_paths` across parallel tasks, and include executable verification commands.",
    "Only include a brief `shared_contracts` section when multiple tasks share a new interface; for a single-task PRD, emit one focused task without artificial splitting.",
    "Include top-level `change_surface` (`library` | `api` | `ui` | `fullstack`) so downstream verification skips unnecessary UI flow-discovery on library-only changes.",
    "Do not write files into `docs/plans/` inside the read-only repo; submit `task_map` inline via `plan_ports` (`logical_name: task_map`, `schema_version: task-map.v1`, `body: {...}`) and a concise `plan_md` inside your result submission. The Kernel materializes `task_map_ref` and `plan_artifact_ref` automatically.",
    "Task-map hard contract: write valid JSON with top-level `schema_version` exactly `task-map.v1`, non-empty `tasks`, acyclic `blocked_by`, exclusive `allowed_paths`, and executable `validation.commands` (or `verification`).",
]


_PRD_PLAN_INSTRUCTIONS = [
    "The task_map must be JSON and must contain implementable tasks with stable ids, owned paths, acceptance criteria, and verification.",
    "Do not treat unimplemented product requirements as plan failure; they belong in the task_map.",
]

_ISSUE_TRIAGE_INSTRUCTIONS = [
    "This is issue triage and task-map synthesis, not fix verification.",
    "The reported bug or missing behavior is expected before fix; turn it into scoped repair tasks and regression checks.",
    "Emit success when you can understand the issue and produce a machine-readable task_map.",
    "For a complete actionable task_map, set status to passed and recommendation to approve; the unfixed issue and downstream implementation work are task-map content, not a triage-operation rejection.",
    "Emit failure only when the issue/scope cannot be read or no actionable task_map can be produced.",
    *_TASK_MAP_CONTRACT_INSTRUCTIONS,
]

_POST_VERIFY_DISCOVERY_INSTRUCTIONS = [
    "This stage runs after implementation verification and should inspect the delivered candidate for residual gaps.",
    "Use concrete evidence from files, tests, and prior artifacts; emit failure for blocking product/regression/parity gaps that still need rework.",
    "If no blocking gaps remain, emit success with explicit zero-gap closure evidence: include `evidence_refs` and at least one of `test_refs`, `e2e_refs`, `demo_refs`, `regression_refs`, or `parity_refs` as applicable.",
    "If gaps remain, emit bounded `gap_tasks` with source refs and verification commands instead of a prose-only finding.",
]

_FINAL_JUDGE_INSTRUCTIONS = [
    "This is a read-only Thin Judge. Synthesize only the admitted planning, candidate verification, residual-gap, waiver, and closure-fact refs supplied in the briefing.",
    "Do not edit the product tree, rerun tests/builds, create gap tasks, or mutate workflow truth. Missing or unreadable admitted refs are a blocked result, not permission to inspect the product from scratch.",
    "Return one machine-readable top-level `goal_closure_result` with schema_version `goal-closure-result.v1`; bind workflow_run_id, goal_id, flow_kind, task_map_generation, target_commit, objective_ref, goal_claim_set ref/digest, planning/candidate refs, closure fact ref/digest, and every canonical goal claim.",
    "Pass pre-delivery review only when every mandatory claim is closed or explicitly waived with admitted evidence, except the exact post_delivery_claims pinned by the kernel in the closure fact. Keep only those claims open with evidence_stage post_delivery and empty supporting_result_refs. They require separate human confirmation after delivery. Use rejected for semantic gaps and blocked for external/human or unavailable-input blockers.",
    "A semantic rejected/blocked verdict is still a successfully executed Judge call: emit the configured child success event so the Kernel semantic router, not fanout retry, owns recovery.",
    "When Product Acceptance is required, read and copy the exact current spec/report refs and digests from the briefing. Reject a deterministic failed journey, block a missing/stale report, and leave missing/expired/failed Provider qualification to the Kernel external-wait gate without consuming semantic rework.",
]

_REFACTOR_SCAN_INSTRUCTIONS = [
    "This is the initial refactor scan stage, not parity completion verification.",
    "Missing target implementation is expected before impl; convert it into source inventory, capability/parity gaps, risks, and planning inputs.",
    "Emit success when the assigned source/scope has been inspected and an evidence-backed scan report can feed the plan stage.",
    "For a complete scan report, set status to passed and recommendation to approve; preserve parity gaps, risks, and required implementation as findings and planning inputs instead of marking this scan operation needs_rework.",
    "Emit failure only when the assigned scope cannot be inspected or the scan report cannot be produced.",
]

_REFACTOR_PLAN_INSTRUCTIONS = [
    "Synthesize the scan reports into a refactor plan, task_map, gates, and risk register.",
    "Do not re-scan from scratch; use child scan artifacts and preserve source anchors/evidence refs for each task.",
    "Emit success only when downstream impl lanes can consume the task_map without inventing missing scope.",
    *_TASK_MAP_CONTRACT_INSTRUCTIONS,
]

_REFACTOR_VERIFY_BRIDGE_INSTRUCTIONS = [
    "This bridge runs after candidate tests pass; inspect whether enough evidence exists to trigger post-verify parity scanning.",
    "Do not reject merely because parity scan has not run yet; request/enable the configured parity scan unless tests or candidate evidence are invalid.",
    "A passing report must include a non-empty top-level `evidence_refs` list pointing to the candidate commit/ref and concrete test event, report, or command artifact; findings and prose summaries do not substitute for evidence refs.",
]

_REFACTOR_PARITY_SCAN_INSTRUCTIONS = [
    "This is post-verify parity discovery. Compare the delivered candidate with the original source/plan and report residual module gaps.",
    "Emit success when parity evidence closes the configured threshold or produces a bounded gap plan; emit failure for blocking unclosed P0/P1 gaps.",
]


def _pick(raw: dict, *names: str, default: Any = None) -> Any:
    for name in names:
        if name in raw:
            return raw[name]
    return default


def _mapping_param(raw: Any, *, name: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise WorkflowProfileError(f"{name}: must be a mapping")
    return dict(raw)


def _semantic_submit_profiles_param(params: dict[str, Any]) -> dict[str, str]:
    raw = _mapping_param(
        _pick(
            params,
            "semanticSubmitProfiles",
            "semantic_submit_profiles",
        ),
        name="flow.semanticSubmitProfiles",
    )
    profiles: dict[str, str] = {}
    for profile_id, value in raw.items():
        key = str(profile_id).strip()
        mode = str(value).strip().lower()
        if not key:
            raise WorkflowProfileError(
                "flow.semanticSubmitProfiles: profile id must not be empty"
            )
        if mode not in {"shadow", "blocking"}:
            raise WorkflowProfileError(
                "flow.semanticSubmitProfiles: mode must be shadow or blocking"
            )
        profiles[key] = mode
    return profiles


_ROLE_DEFAULT_ALIASES = {
    "modelReasoningEffort": "model_reasoning_effort",
    "contextWindowTokens": "context_window_tokens",
    "providerSession": "provider_session",
    "providerSessionByStage": "provider_session_by_stage",
    "lifecycleByStage": "lifecycle_by_stage",
    "skillLoadingByStage": "skill_loading_by_stage",
    "permissionMode": "permission_mode",
    "stuckThresholdSeconds": "stuck_threshold_seconds",
    "spawnReadyTimeoutSeconds": "spawn_ready_timeout_seconds",
    "contextWarningThreshold": "context_warning_threshold",
    "contextCompactThreshold": "context_compact_threshold",
    "contextHardCap": "context_hard_cap",
    "drainHoldSeconds": "drain_hold_seconds",
    "budgetUsd": "budget_usd",
}

_ROLE_DEFAULT_FIELDS = (
    "model",
    "model_reasoning_effort",
    "context_window_tokens",
    "transport",
    "stuck_threshold_seconds",
    "spawn_ready_timeout_seconds",
    "context_warning_threshold",
    "context_compact_threshold",
    "context_hard_cap",
    "drain_hold_seconds",
    "budget_usd",
    "execution",
    "provider_session",
    "lifecycle",
)

_LANE_ROLE_DEFAULT_FIELDS = (
    "model",
    "model_reasoning_effort",
    "context_window_tokens",
    "stuck_threshold_seconds",
    "spawn_ready_timeout_seconds",
    "budget_usd",
    "execution",
    "provider_session",
    "lifecycle",
    "provider_session_by_stage",
    "lifecycle_by_stage",
    "skill_loading_by_stage",
)


def _role_defaults_param(raw: Any, *, name: str) -> dict[str, Any]:
    """Normalize the external roleDefaults surface before flow expansion."""
    values = _mapping_param(raw, name=name)
    normalized: dict[str, Any] = {}
    for key, value in values.items():
        source = str(key)
        target = _ROLE_DEFAULT_ALIASES.get(source, source)
        if any(char.isupper() for char in source) and source not in _ROLE_DEFAULT_ALIASES:
            raise WorkflowProfileError(
                f"{name}: unknown camelCase key {source!r}"
            )
        if target in normalized and normalized[target] != value:
            raise WorkflowProfileError(
                f"{name}: conflicting values for {target!r}"
            )
        normalized[target] = value
    return normalized


def _artifact_package_mode_param(params: dict[str, Any]) -> str:
    mode = str(_pick(
        params,
        "artifactPackageMode",
        "artifact_package_mode",
        default="shadow",
    )).strip().lower()
    if mode not in {"off", "shadow", "blocking"}:
        raise WorkflowProfileError(
            "flow.artifactPackageMode: mode must be off, shadow, or blocking"
        )
    return mode


def _product_acceptance_mode_param(params: dict[str, Any]) -> str:
    mode = str(_pick(
        params,
        "productAcceptanceMode",
        "product_acceptance_mode",
        default="shadow",
    )).strip().lower()
    if mode not in {"off", "shadow", "blocking"}:
        raise WorkflowProfileError(
            "flow.productAcceptanceMode: mode must be off, shadow, or blocking"
        )
    return mode


def _lane_role_template(
    *,
    backend: str,
    verify_backend: str = "",
    role_defaults: dict[str, Any],
) -> dict[str, Any]:
    template: dict[str, Any] = {
        "backend": backend,
        "permission_mode": str(role_defaults.get("permission_mode") or "bypass"),
        "skills_by_stage": {},
    }
    for field in _LANE_ROLE_DEFAULT_FIELDS:
        if field in role_defaults:
            template[field] = role_defaults[field]
    if verify_backend and verify_backend != backend:
        template["backend_by_stage"] = {"verify": verify_backend}
    return template


def _apply_task_pipeline_worker_lifecycle(
    template: dict[str, Any],
    task_pipeline: dict[str, Any] | None,
) -> None:
    if task_pipeline is None:
        return
    lifecycle = dict(task_pipeline.get("worker_lifecycle") or {})
    template["lifecycle"] = {
        "mode": "on_demand",
        "idle_seconds": int(lifecycle.get("idle_seconds") or 120),
        "preserve_session": True,
        "preserve_workdir": True,
    }


def _list_param(raw: Any, *, name: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise WorkflowProfileError(f"{name}: must be a list")
    return [str(item) for item in raw if str(item).strip()]


def _refactor_contract_payload(*, lanes: int, assembly: Any) -> dict[str, Any]:
    assembly_task_id = ""
    assembly_policy = "none"
    if isinstance(assembly, dict):
        assembly_task_id = str(assembly.get("task") or "").strip()
        assembly_policy = "declared_task"
    elif str(assembly).strip().lower() != "none":
        assembly_policy = "declared_task"
        assembly_task_id = str(assembly).strip()
    return {
        "schema_version": "refactor-plan-contract.v1",
        "lane_count": lanes,
        "assembly": assembly,
        "assembly_policy": assembly_policy,
        "assembly_task_id": assembly_task_id,
        "task_map_rule": (
            "If assembly_policy=declared_task, task_map.tasks must include "
            "assembly_task_id or one task with root_owner_class='assembly'. "
            "If assembly_policy=none, a single serial task map may omit "
            "assembly, but tasks still need explicit owned paths and source "
            "anchors. Set workspace_root_owner_required=true only when the "
            "plan must change or validate a root-level scaffold/entrypoint; "
            "otherwise omit it or set false."
        ),
    }


def expand_refactor_flow_v1(params: dict) -> dict[str, Any]:
    """refactor-flow/v1 → {roles, stages, pipelines, schema_profile}。

    参数面(全部可省,缺省即 hermes 形):lanes(5)/assembly(必给,
    doc 88 V1 教训)/budgets{maxReworkAttempts,traceBudget}/
    laneRoleTemplate/entryTrigger(refactor.scan.requested)/
    scan{children:[{id,instructionRef}],synthRole}/judgeRole。
    """
    unknown = sorted(str(k) for k in params if str(k) not in _KNOWN_PARAM_KEYS)
    if unknown:
        raise WorkflowProfileError(
            f"refactor-flow/v1: unknown param(s) {unknown} (fail-closed)"
        )
    lanes = int(_pick(params, "lanes", "laneCount", "lane_count", default=5))
    assembly = params.get("assembly")
    if assembly is None:
        raise WorkflowProfileError(
            "refactor-flow/v1: assembly is required; set {task: <id>} or 'none'"
        )
    budgets = params.get("budgets") or {}
    max_rework = int(_pick(
        budgets, "maxReworkAttempts", "max_rework_attempts", default=2,
    ))
    trace_budget = int(_pick(budgets, "traceBudget", "trace_budget", default=6))
    entry = str(_pick(
        params, "entryTrigger", "entry_trigger",
        default="refactor.scan.requested",
    ))
    judge_role = str(_pick(params, "judgeRole", "judge_role",
                           default="judge-refactor"))
    plan_critic_role = str(_pick(
        params,
        "planCriticRole",
        "plan_critic_role",
        default="plan-critic",
    ))
    scan_cfg = params.get("scan") or {}
    scan_children = scan_cfg.get("children") or [
        {"id": cid} for cid in _SCAN_CHILDREN_V1
    ]
    scan_synth = str(scan_cfg.get("synthRole")
                     or scan_cfg.get("synth_role") or "refactor-plan-synth")
    refactor_contract = _refactor_contract_payload(
        lanes=lanes,
        assembly=assembly,
    )

    # ---- scan / plan 段(canonical stages,候选级链的前半) ----
    children_cfg = []
    scan_roles = []
    for child in scan_children:
        cid = str(child.get("id") or "").strip()
        if not cid:
            raise WorkflowProfileError("scan.children[].id is required")
        payload: dict[str, Any] = {"child_id": cid}
        for key in ("instruction", "instruction_ref", "instructionRef"):
            if child.get(key):
                payload["instruction_ref" if key != "instruction" else key] = (
                    str(child[key])
                )
        children_cfg.append({"role_instance": cid, "payload": payload})
        scan_roles.append(cid)

    stages = [
        {
            "id": "flow-scan",
            "result_semantics": "artifact_production",
            "trigger": entry,
            "topology": "fanout_reader",
            "roles": scan_roles,
            "target_ref": "",
            "fanout": {"children": children_cfg},
            "criteria": {"instructions": _REFACTOR_SCAN_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "zaofu.refactor.review.ready",
                # ZF-E2E-PRDCTL-P2-7-1:scan 与 plan 曾共用 plan.blocked——
                # kernel failure→stage 先到先得,scan 失败会被 replan 成
                # 重跑 plan(深水无界环同族)。
                "failure_event": "zaofu.refactor.scan.blocked",
            },
        },
        {
            "id": "flow-plan",
            "attempt_domain": "plan",
            "trigger": "zaofu.refactor.review.ready",
            "topology": "fanout_reader",
            "roles": [scan_synth],
            "fanout": {
                "children": [{
                    "role_instance": scan_synth,
                    "payload": {
                        "child_id": scan_synth,
                        "refactor_contract": refactor_contract,
                    },
                }],
            },
            "criteria": {"instructions": _REFACTOR_PLAN_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "zaofu.refactor.plan.ready",
                "failure_event": "zaofu.refactor.plan.blocked",
                "synth_role": plan_critic_role,
            },
        },
    ]

    # ---- lane 段:复用 doc 88 原语(G3 物化 impl→review→verify→judge) ----
    pipeline = {
        "id": "flow-lanes",
        "kind": "lane_pipeline",
        "trigger": "task_map.ready",
        "affinity_key": "affinity_tag",
        "lane_count": lanes,
        "max_rework_attempts": max_rework,
        "trace_budget": trace_budget,
        "assembly": assembly,
        "schema_profile": "refactor-flow/v1",
        "stages": [
            {"id": "impl", "role_pattern": "dev-lane-{lane}"},
            {"id": "review",
             "on_failure": {"rework_to": "impl", "feedback_artifact": "required"}},
            {"id": "verify",
             "on_failure": {"rework_to": "impl", "feedback_artifact": "required"}},
        ],
        "final": {
            "when": "all_tasks_verified",
            "role": judge_role,
            "success": "judge.passed",
            "failure": "judge.failed",
        },
    }
    template = _pick(params, "laneRoleTemplate", "lane_role_template")
    if template:
        pipeline["lane_role_template"] = template

    # ---- 配套 roles(scan 三件 + synth + judge;lane roles 由模板生成) ----
    roles = [
        *({"name": r, "instance_id": r, "role_kind": "reader",
           "backend": str((template or {}).get("backend") or "claude-code"),
           "permission_mode": "bypass"}
          for r in (*scan_roles, scan_synth, plan_critic_role, judge_role)),
    ]
    return {
        "roles": roles,
        "stages": stages,
        "pipelines": [pipeline],
        # 入口事件 = 外部接口(operator/上游系统 emit),graph producer
        # 判定豁免(loader merge 进 dag.external_triggers)。
        "external_triggers": [entry, "task_map.ready"],
        "schema_profile": str(_pick(
            params, "schemaProfile", "schema_profile",
            default="refactor-flow/v1",
        )),
    }


def expand_refactor_flow_v3(params: dict) -> dict[str, Any]:
    """refactor-flow/v3 → goal convergence loop shape.

    v3 is intentionally still a compiler output to canonical stages/pipeline:
    runtime keeps consuming ``ZfConfig`` only.  The generated shape is:

    scan -> plan -> impl/verify per-lane pipeline -> verify.passed bridge
      -> module parity scan -> module.parity.closed -> final judge

    Gap task admission is handled by the existing deterministic
    ``gap_plan.ready -> task_map.amended -> task_map.ready`` bridge.
    """
    unknown = sorted(str(k) for k in params if str(k) not in _KNOWN_PARAM_KEYS_V3)
    if unknown:
        raise WorkflowProfileError(
            f"refactor-flow/v3: unknown param(s) {unknown} (fail-closed)"
        )
    lanes = int(_pick(params, "lanes", "laneCount", "lane_count", default=5))
    assembly = params.get("assembly")
    if assembly is None:
        raise WorkflowProfileError(
            "refactor-flow/v3: assembly is required (explicit {task: <id>} "
            "or 'none')"
        )
    budgets = params.get("budgets") or {}
    max_rework = int(_pick(
        budgets, "maxReworkAttempts", "max_rework_attempts", default=2,
    ))
    trace_budget = int(_pick(budgets, "traceBudget", "trace_budget", default=8))
    entry = str(_pick(
        params, "entryTrigger", "entry_trigger",
        default="refactor.scan.requested",
    ))
    judge_role = str(_pick(params, "judgeRole", "judge_role",
                           default="judge-refactor"))
    plan_critic_role = str(_pick(
        params,
        "planCriticRole",
        "plan_critic_role",
        default="plan-critic",
    ))
    verify_bridge_role = str(_pick(
        params, "verifyBridgeRole", "verify_bridge_role",
        default="refactor-verify-bridge",
    ))
    module_parity_role = str(_pick(
        params, "moduleParityRole", "module_parity_role",
        default="module-parity-scan",
    ))
    role_defaults = _role_defaults_param(
        _pick(params, "roleDefaults", "role_defaults"),
        name="refactor-flow/v3.roleDefaults",
    )
    role_skill_bundles = _mapping_param(
        _pick(params, "roleSkillBundles", "role_skill_bundles"),
        name="refactor-flow/v3.roleSkillBundles",
    )
    scan_cfg = params.get("scan") or {}
    scan_children = scan_cfg.get("children") or [
        {"id": cid} for cid in _SCAN_CHILDREN_V1
    ]
    scan_synth = str(scan_cfg.get("synthRole")
                     or scan_cfg.get("synth_role") or "refactor-plan-synth")
    refactor_contract = _refactor_contract_payload(
        lanes=lanes,
        assembly=assembly,
    )
    backend = str(
        role_defaults.get("backend")
        or ((params.get("laneRoleTemplate") or params.get("lane_role_template") or {})
         .get("backend"))
        or "claude-code"
    )
    verify_backend = str(_pick(
        params,
        "verifyBackend",
        "verify_backend",
        default="",
    ))

    children_cfg = []
    scan_roles = []
    for child in scan_children:
        cid = str(child.get("id") or "").strip()
        if not cid:
            raise WorkflowProfileError("scan.children[].id is required")
        payload: dict[str, Any] = {"child_id": cid}
        for key in ("instruction", "instruction_ref", "instructionRef"):
            if child.get(key):
                payload["instruction_ref" if key != "instruction" else key] = (
                    str(child[key])
                )
        children_cfg.append({"role_instance": cid, "payload": payload})
        scan_roles.append(cid)

    stages = [
        {
            "id": "flow-scan",
            "result_semantics": "artifact_production",
            "trigger": entry,
            "topology": "fanout_reader",
            "roles": scan_roles,
            "target_ref": str(_pick(params, "targetRef", "target_ref", default="")),
            "fanout": {"children": children_cfg},
            "criteria": {"instructions": _REFACTOR_SCAN_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "zaofu.refactor.review.ready",
                # ZF-E2E-PRDCTL-P2-7-1:scan 与 plan 曾共用 plan.blocked——
                # kernel failure→stage 先到先得,scan 失败会被 replan 成
                # 重跑 plan(深水无界环同族)。
                "failure_event": "zaofu.refactor.scan.blocked",
            },
        },
        {
            "id": "flow-plan",
            "attempt_domain": "plan",
            "trigger": "zaofu.refactor.review.ready",
            "topology": "fanout_reader",
            "roles": [scan_synth],
            "fanout": {
                "children": [{
                    "role_instance": scan_synth,
                    "payload": {
                        "child_id": scan_synth,
                        "refactor_contract": refactor_contract,
                    },
                }],
            },
            "criteria": {"instructions": _REFACTOR_PLAN_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "zaofu.refactor.plan.ready",
                "failure_event": "zaofu.refactor.plan.blocked",
                "synth_role": plan_critic_role,
            },
        },
        {
            "id": "flow-verify-bridge",
            "trigger": "test.passed",
            "topology": "fanout_reader",
            "roles": [verify_bridge_role],
            "criteria": {"instructions": _REFACTOR_VERIFY_BRIDGE_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "verify.passed",
                "failure_event": "verify.failed",
                "child_success_event": "verify.bridge.child.completed",
                "child_failure_event": "verify.bridge.child.failed",
            },
        },
        {
            "id": "flow-module-parity-scan",
            "trigger": MODULE_PARITY_SCAN_REQUESTED,
            "topology": "fanout_reader",
            "roles": [module_parity_role],
            "criteria": {"instructions": _REFACTOR_PARITY_SCAN_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": MODULE_PARITY_SCAN_COMPLETED,
                "failure_event": MODULE_PARITY_SCAN_FAILED,
                "child_success_event": "module.parity.child.completed",
                "child_failure_event": "module.parity.child.failed",
            },
        },
        {
            "id": "flow-final-judge",
            "trigger": "module.parity.closed",
            "topology": "fanout_reader",
            "roles": [judge_role],
            "criteria": {"instructions": _FINAL_JUDGE_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": GOAL_CLOSURE_SYNTHESIZED,
                "failure_event": GOAL_CLOSURE_SYNTHESIS_FAILED,
                "child_success_event": "judge.child.completed",
                "child_failure_event": "judge.child.failed",
            },
        },
    ]

    template = dict(_pick(params, "laneRoleTemplate", "lane_role_template") or {})
    template.setdefault("backend", backend)
    if verify_backend and verify_backend != backend:
        backend_by_stage = dict(template.get("backend_by_stage") or {})
        backend_by_stage.setdefault("verify", verify_backend)
        template["backend_by_stage"] = backend_by_stage
    template.setdefault(
        "permission_mode",
        str(role_defaults.get("permission_mode") or "bypass"),
    )
    for field in _LANE_ROLE_DEFAULT_FIELDS:
        if field in role_defaults:
            template.setdefault(field, role_defaults[field])
    if role_skill_bundles:
        skills_by_stage = dict(template.get("skills_by_stage") or {})
        for stage_id in ("impl", "verify"):
            if stage_id not in skills_by_stage and stage_id in role_skill_bundles:
                skills_by_stage[stage_id] = _list_param(
                    role_skill_bundles.get(stage_id),
                    name=f"refactor-flow/v3.roleSkillBundles.{stage_id}",
                )
        if skills_by_stage:
            template["skills_by_stage"] = skills_by_stage

    pipeline = _flow_kernel_lane_pipeline(
        pipeline_id="flow-lanes",
        lanes=lanes,
        impl_pattern="dev-lane-{lane}",
        verify_pattern="verify-lane-{lane}",
        lane_template=template,
        schema_profile=str(_pick(
            params, "schemaProfile", "schema_profile",
            default="refactor-flow/v5",
        )),
        assembly=assembly,
        max_rework_attempts=max_rework,
        trace_budget=trace_budget,
        # v4 completion binds Verify to the assembled Candidate commit. A
        # per-lane transition verifies task branches before integration and
        # therefore cannot satisfy that terminal identity contract.
        stage_transition="stage_barrier",
        # Refactor v3 must judge only after the module-parity loop closes.
        # A lane-pipeline final here would also mint flow-lanes-final on
        # test.passed, causing two judge.passed events and a second auto-ship
        # attempt before/after flow-final-judge.
        final={},
    )

    def _generated_role(name: str) -> dict[str, Any]:
        role = {
            "name": name,
            "instance_id": name,
            "role_kind": "reader",
            "backend": backend,
            "permission_mode": str(role_defaults.get("permission_mode") or "bypass"),
        }
        for field in _ROLE_DEFAULT_FIELDS:
            if field in role_defaults:
                role[field] = role_defaults[field]
        skills = _list_param(
            role_skill_bundles.get(name),
            name=f"refactor-flow/v3.roleSkillBundles.{name}",
        )
        if skills:
            role["skills"] = skills
        return role

    roles = [
        *(_generated_role(r)
          for r in (*scan_roles, scan_synth, plan_critic_role, verify_bridge_role,
                    module_parity_role, judge_role)),
    ]
    product_acceptance_mode = _product_acceptance_mode_param(params)
    refactor_required_ports = [
        "requirement_spec",
        "goal_claim_set",
        "task_map",
        "planning_result",
    ]
    if product_acceptance_mode == "blocking":
        refactor_required_ports.append("product_acceptance_spec")
    refactor_conditional_ports = [
        "source_inventory",
        "capability_matrix",
        "acceptance_matrix",
        "test_matrix",
        "real_e2e_matrix",
        "source_index",
        "plan_critique",
        "project_adapter",
    ]
    if product_acceptance_mode == "shadow":
        refactor_conditional_ports.append("product_acceptance_spec")
    metadata = {
        "flow_kind": "refactor",
        "objective_ref": str(_pick(
            params, "objectiveRef", "objective_ref",
            default="",
        )),
        "source_root": str(_pick(
            params, "sourceRoot", "source_root",
            default="",
        )),
        "target_root": str(_pick(
            params, "targetRoot", "target_root",
            default="",
        )),
        "goal_profile": str(_pick(
            params, "goalProfile", "goal_profile",
            default="replace_existing_system",
        )),
        "quality_floor": str(_pick(
            params, "qualityFloor", "quality_floor",
            default="release_candidate",
        )),
        "gap_loop": str(_pick(params, "gapLoop", "gap_loop", default="enabled")),
        "verify_rescan": str(_pick(
            params, "verifyRescan", "verify_rescan",
            default="module_parity",
        )),
        "post_verify_discovery": str(_pick(
            params, "postVerifyDiscovery", "post_verify_discovery",
            default=str(_pick(
                params, "verifyRescan", "verify_rescan",
                default="module_parity",
            )),
        )),
        "completion_threshold": str(_pick(
            params, "completionThreshold", "completion_threshold",
            default="close_p0_p1",
        )),
        "parity_scope": list(_pick(
            params, "parityScope", "parity_scope",
            default=[],
        ) or []),
        "evidence_policy": str(_pick(
            params, "evidencePolicy", "evidence_policy",
            default="",
        )),
        "environment_policy": str(_pick(
            params, "environmentPolicy", "environment_policy",
            default="",
        )),
        "projection_policy": str(_pick(
            params, "projectionPolicy", "projection_policy",
            default="",
        )),
        "delivery_policy": str(_pick(
            params, "deliveryPolicy", "delivery_policy",
            default="report_only",
        )),
        "result_protocol": {
            "mode": "blocking",
            "semantic_submit_profiles": _semantic_submit_profiles_param(params),
            **input_delivery_parameter(params),
        },
        "artifact_package": {
            "mode": _artifact_package_mode_param(params),
            "package_slot": "execution_plan",
            "required_ports": refactor_required_ports,
            "conditional_ports": refactor_conditional_ports,
        },
        "product_acceptance": {
            "mode": product_acceptance_mode,
        },
    }
    return {
        "roles": roles,
        "stages": stages,
        "pipelines": [pipeline],
        "external_triggers": [entry, "task_map.ready"],
        "schema_profile": "refactor-flow/v5",
        "admission_replan": {
            "enabled": True,
            "resynth_trigger": "zaofu.refactor.review.ready",
        },
        "metadata": metadata,
    }


def _controller_role(
    name: str,
    *,
    backend: str,
    role_kind: str,
    role_defaults: dict[str, Any],
    skills: list[str] | None = None,
) -> dict[str, Any]:
    role = {
        "name": name,
        "instance_id": name,
        "role_kind": role_kind,
        "backend": backend,
        "permission_mode": str(role_defaults.get("permission_mode") or "bypass"),
    }
    for field in _ROLE_DEFAULT_FIELDS:
        if field in role_defaults:
            role[field] = role_defaults[field]
    if skills:
        role["skills"] = list(skills)
    return role


def _role_skills(bundles: dict[str, Any], name: str) -> list[str]:
    return _list_param(
        bundles.get(name),
        name=f"flow.roleSkillBundles.{name}",
    )


def _flow_kernel_lane_pipeline(
    *,
    pipeline_id: str,
    lanes: int,
    impl_pattern: str,
    verify_pattern: str,
    lane_template: dict[str, Any],
    schema_profile: str,
    assembly: Any = "none",
    task_map_ref: str = "",
    max_rework_attempts: int = 2,
    trace_budget: int = 6,
    final: dict[str, Any] | None = None,
    stage_transition: str = "per_lane",
    final_barrier: str | None = None,
) -> dict[str, Any]:
    """Common post-task-map lane kernel shared by Issue/PRD/Refactor flows."""

    if final_barrier is None:
        final_barrier = "all_lanes_verified" if stage_transition == "per_lane" else ""
    barriers: dict[str, Any] = {"stage_transition": stage_transition}
    if final_barrier:
        barriers["final"] = final_barrier

    pipeline: dict[str, Any] = {
        "id": pipeline_id,
        "kind": "lane_pipeline",
        "trigger": "task_map.ready",
        "affinity_key": "affinity_tag",
        "lane_count": lanes,
        "overflow": "first_released_lane",
        "max_rework_attempts": max_rework_attempts,
        "trace_budget": trace_budget,
        "assembly": assembly,
        "schema_profile": schema_profile,
        "barriers": barriers,
        "lane_role_template": lane_template,
        "stages": [
            {
                "id": "impl",
                "role_pattern": impl_pattern,
                # Writer fanout briefing and runtime completion adoption use
                # dev.build.done/dev.failed as the authoritative writer
                # terminal events, regardless of lane role naming.
                "terminal": {"success": "dev.build.done", "failure": "dev.failed"},
            },
            {
                "id": "verify",
                "role_pattern": verify_pattern,
                "on_failure": {
                    "rework_to": "impl",
                    "feedback_artifact": "required",
                },
            },
        ],
        "final": dict(final or {}),
    }
    if task_map_ref:
        pipeline["task_source"] = {"task_map_ref": task_map_ref}
    return pipeline


def _controller_metadata(
    *,
    kind: str,
    params: dict[str, Any],
    default_quality: str,
    default_delivery: str,
    default_discovery: str = "",
) -> dict[str, Any]:
    product_acceptance_mode = _product_acceptance_mode_param(params)
    required_ports = [
        (
            "issue_spec"
            if kind == "issue"
            else "requirement_spec"
        ),
        "goal_claim_set",
        "task_map",
        "planning_result",
    ]
    conditional_ports = [
        "accepted_plan",
        "plan_critique",
        "project_adapter",
    ]
    if product_acceptance_mode == "blocking":
        required_ports.append("product_acceptance_spec")
    elif product_acceptance_mode == "shadow":
        conditional_ports.append("product_acceptance_spec")
    input_policy = str(_pick(params, "planInputPolicy", "plan_input_policy", default="full"))
    if input_policy not in {"full", "task-scoped-v1"}:
        raise WorkflowProfileError("planInputPolicy must be full or task-scoped-v1")
    if input_policy == "task-scoped-v1":
        required_ports.extend(["execution_spec", "task_execution_input",
                               "acceptance_matrix", "test_matrix", "real_e2e_matrix"])
    recovery = {}
    if kind == "prd":
        if "runBoard" in params:
            board = params["runBoard"]
            if not isinstance(board, dict) or set(board) - {"enabled", "silenceSeconds"}:
                raise WorkflowProfileError("PrdFlow.runBoard accepts only enabled and silenceSeconds")
            if type(board.get("enabled")) is not bool:
                raise WorkflowProfileError("PrdFlow.runBoard.enabled requires a boolean")
            silence = board.get("silenceSeconds", 300)
            if type(silence) is not int or silence < 1:
                raise WorkflowProfileError("PrdFlow.runBoard.silenceSeconds requires a positive integer")
            recovery["run_board_policy"] = {"enabled": board["enabled"], "silence_seconds": silence}
        for key, field, expected in (
            ("milestoneHandoff", "milestone_handoff", bool),
            ("artifactWorkerCgroups", "artifact_worker_cgroups", dict),
        ):
            if key in params and field in params:
                raise WorkflowProfileError(f"PrdFlow.{key} aliases are ambiguous")
            if key in params or field in params:
                value = _pick(params, key, field)
                if not isinstance(value, expected):
                    raise WorkflowProfileError(f"PrdFlow.{key} requires {expected.__name__}")
                recovery[field] = value
    return {
        **recovery,
        "flow_kind": kind,
        "quality_floor": str(_pick(
            params, "qualityFloor", "quality_floor",
            default=default_quality,
        )),
        "evidence_policy": str(_pick(
            params, "evidencePolicy", "evidence_policy",
            default="strict_refs",
        )),
        "environment_policy": str(_pick(
            params, "environmentPolicy", "environment_policy",
            default="",
        )),
        "projection_policy": str(_pick(
            params, "projectionPolicy", "projection_policy",
            default="control_room",
        )),
        "delivery_policy": str(_pick(
            params, "deliveryPolicy", "delivery_policy",
            default=default_delivery,
        )),
        "post_verify_discovery": str(_pick(
            params, "postVerifyDiscovery", "post_verify_discovery",
            default=default_discovery,
        )),
        "result_protocol": {
            "mode": "blocking",
            "semantic_submit_profiles": _semantic_submit_profiles_param(params),
            **input_delivery_parameter(params),
        },
        "artifact_package": {
            "mode": _artifact_package_mode_param(params),
            "package_slot": "execution_plan",
            "required_ports": required_ports,
            "conditional_ports": conditional_ports,
            "task_input_policy": input_policy,
        },
        "product_acceptance": {
            "mode": product_acceptance_mode,
        },
    }


def _compile_product_task_pipeline(
    params: dict[str, Any],
    *,
    flow_kind: str,
    lanes: int,
    impl_pattern: str,
    verify_pattern: str,
) -> dict[str, Any] | None:
    from zf.core.config.task_pipeline_profile import (
        TaskPipelineProfileError,
        compile_task_pipeline_profile,
    )

    profile_id = str(_pick(params, "flowProfile", "flow_profile", default=""))
    raw = _pick(params, "taskPipeline", "task_pipeline")
    try:
        return compile_task_pipeline_profile(
            flow_kind=flow_kind,
            profile_id=profile_id,
            raw=raw,
            default_impl_roles=[impl_pattern.format(lane=index) for index in range(lanes)],
            default_verify_roles=[verify_pattern.format(lane=index) for index in range(lanes)],
        )
    except (KeyError, TaskPipelineProfileError, ValueError) as exc:
        raise WorkflowProfileError(str(exc)) from exc


def _post_verify_discovery_stage(
    *,
    flow_kind: str,
    discovery_role: str,
    enabled: bool,
    trigger: str = "flow.discovery.requested",
) -> dict[str, Any] | None:
    if not enabled:
        return None
    return {
        "id": f"{flow_kind}-post-verify-discovery",
        "trigger": trigger,
        "topology": "fanout_reader",
        "roles": [discovery_role],
        "criteria": {"instructions": _POST_VERIFY_DISCOVERY_INSTRUCTIONS},
        "aggregate": {
            "mode": "wait_for_all",
            "success_event": "flow.discovery.completed",
            "failure_event": "flow.discovery.failed",
            "child_success_event": "flow.discovery.child.completed",
            "child_failure_event": "flow.discovery.child.failed",
        },
    }


def expand_issue_flow(params: dict) -> dict[str, Any]:
    """IssueFlow → minimal issue bugfix controller.

    The default is a fixed single-lane Fix -> Verify -> Judge flow. Kernel
    deterministically synthesizes the one-task map at intake. Complex issues
    must opt into ``topology: fanout`` before the Run starts; runtime never
    redraws an admitted Issue graph.
    """
    unknown = sorted(str(k) for k in params if str(k) not in _KNOWN_ISSUE_FLOW_KEYS)
    if unknown:
        raise WorkflowProfileError(
            f"IssueFlow: unknown param(s) {unknown} (fail-closed)"
    )
    lanes = int(_pick(params, "lanes", "laneCount", "lane_count", default=1))
    backend = str(_pick(params, "backend", default="codex"))
    verify_backend = str(_pick(
        params,
        "verifyBackend",
        "verify_backend",
        default="",
    ))
    topology = str(_pick(params, "topology", default="light")).strip() or "light"
    if topology not in {"fanout", "light"}:
        raise WorkflowProfileError(
            f"IssueFlow: unknown topology {topology!r} (fanout|light)"
        )
    task_pipeline = _compile_product_task_pipeline(
        params,
        flow_kind="issue",
        lanes=lanes,
        impl_pattern=str(_pick(
            params, "fixRolePattern", "fix_role_pattern",
            default="fix-lane-{lane}",
        )),
        verify_pattern=str(_pick(
            params, "verifyRolePattern", "verify_role_pattern",
            default="verify-lane-{lane}",
        )),
    )
    if task_pipeline is not None and topology != "fanout":
        raise WorkflowProfileError(
            "issue-flow-v4-task-pipeline requires topology: fanout"
        )
    if topology == "light":
        return _expand_product_flow_light(
            params,
            backend=backend,
            verify_backend=verify_backend,
            flow_kind="issue",
            entry_default="issue.requested",
            pipeline_id="issue-lanes",
            judge_role_default="judge-issue",
            impl_pattern_keys=("fixRolePattern", "fix_role_pattern"),
            impl_pattern_default="fix-lane-{lane}",
            objective_ref_keys=("issueRef", "issue_ref"),
            default_quality="issue-regression",
            default_delivery="report_only",
        )
    entry = str(_pick(
        params, "entryTrigger", "entry_trigger",
        default="issue.requested",
    ))
    task_map_ref = str(_pick(
        params, "taskMapRef", "task_map_ref",
        default="${task_map_ref}",
    ))
    triage_role = str(_pick(
        params, "triageRole", "triage_role",
        default="issue-triage",
    ))
    plan_critic_role = str(_pick(
        params,
        "planCriticRole",
        "plan_critic_role",
        default="plan-critic",
    ))
    fix_pattern = str(_pick(
        params, "fixRolePattern", "fix_role_pattern",
        default="fix-lane-{lane}",
    ))
    verify_pattern = str(_pick(
        params, "verifyRolePattern", "verify_role_pattern",
        default="verify-lane-{lane}",
    ))
    discovery_role = str(_pick(
        params,
        "discoveryRole",
        "discovery_role",
        default="flow-discovery",
    ))
    judge_role = str(_pick(
        params, "judgeRole", "judge_role",
        default="judge-issue",
    ))
    role_defaults = _role_defaults_param(
        _pick(params, "roleDefaults", "role_defaults"),
        name="IssueFlow.roleDefaults",
    )
    bundles = _mapping_param(
        _pick(params, "roleSkillBundles", "role_skill_bundles"),
        name="IssueFlow.roleSkillBundles",
    )
    roles = [
        _controller_role(
            triage_role,
            backend=backend,
            role_kind="reader",
            role_defaults=role_defaults,
            skills=_role_skills(bundles, triage_role),
        ),
        _controller_role(
            plan_critic_role,
            backend=backend,
            role_kind="reader",
            role_defaults=role_defaults,
            skills=(
                _role_skills(bundles, plan_critic_role)
                or _role_skills(bundles, "plan-critic")
            ),
        ),
        _controller_role(
            discovery_role,
            backend=backend,
            role_kind="reader",
            role_defaults=role_defaults,
            skills=(
                _role_skills(bundles, discovery_role)
                or _role_skills(bundles, "discovery")
            ),
        ),
        _controller_role(
            judge_role,
            backend=backend,
            role_kind="reader",
            role_defaults=role_defaults,
            skills=_role_skills(bundles, judge_role),
        ),
    ]
    stages = [
        {
            "id": "issue-triage",
            "attempt_domain": "plan",
            "trigger": entry,
            "topology": "fanout_reader",
            "roles": [triage_role],
            "target_ref": str(_pick(params, "targetRef", "target_ref", default="HEAD")),
            "criteria": {"instructions": _ISSUE_TRIAGE_INSTRUCTIONS},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "task_map.ready",
                "failure_event": "issue.triage.failed",
                "child_success_event": "issue.triage.child.completed",
                "child_failure_event": "issue.triage.child.failed",
                "synth_role": plan_critic_role,
            },
        },
    ]
    lane_template = _lane_role_template(
        backend=backend,
        verify_backend=verify_backend,
        role_defaults=role_defaults,
    )
    if _role_skills(bundles, "fix"):
        lane_template["skills_by_stage"]["impl"] = _role_skills(bundles, "fix")
    if _role_skills(bundles, "verify"):
        lane_template["skills_by_stage"]["verify"] = _role_skills(bundles, "verify")
    _apply_task_pipeline_worker_lifecycle(lane_template, task_pipeline)
    pipeline = _flow_kernel_lane_pipeline(
        pipeline_id="issue-lanes",
        lanes=lanes,
        impl_pattern=fix_pattern,
        verify_pattern=verify_pattern,
        lane_template=lane_template,
        schema_profile="canonical-dag/v8",
        task_map_ref=task_map_ref,
        stage_transition="stage_barrier",
        final={
            "when": "all_tasks_verified",
            "role": judge_role,
            "trigger": "flow.goal.closed",
            "success": GOAL_CLOSURE_SYNTHESIZED,
            "failure": GOAL_CLOSURE_SYNTHESIS_FAILED,
        },
    )
    metadata = _controller_metadata(
        kind="issue",
        params=params,
        default_quality="issue-regression",
        default_delivery="report_only",
        default_discovery="regression_impact",
    )
    discovery_stage = _post_verify_discovery_stage(
        flow_kind="issue",
        discovery_role=discovery_role,
        enabled=bool(str(metadata.get("post_verify_discovery") or "").strip()),
    )
    if discovery_stage:
        stages.append(discovery_stage)
    metadata["issue_ref"] = str(_pick(params, "issueRef", "issue_ref", default=""))
    if task_pipeline is not None:
        metadata["controller_profile"] = task_pipeline["profile_id"]
        metadata["task_pipeline"] = task_pipeline
        if task_pipeline["mode"] == "blocking":
            width = task_pipeline["candidate"].get("verify_width", lanes)
            metadata["candidate_reader_stage_roles"] = [verify_pattern.format(lane=i) for i in range(width)]
        semantic_profiles = metadata["result_protocol"][
            "semantic_submit_profiles"
        ]
        semantic_profiles.setdefault("implementation", "blocking")
        semantic_profiles.setdefault("task-verify", "blocking")
    return {
        "roles": roles,
        "stages": stages,
        "pipelines": [pipeline],
        "external_triggers": [entry],
        "schema_profile": "canonical-dag/v8",
        "metadata": metadata,
    }


def _expand_prd_flow_light(
    params: dict,
    *,
    backend: str,
    verify_backend: str = "",
) -> dict[str, Any]:
    """批D(prd-goal e2e 复盘):小任务轻拓扑。

    textstat 实弹:编排固定成本 ≈ 实际工作量的 200%,"塞得进单上下文
    的任务"用全拓扑是净负资产。light = 单 lane goal 环 + 候选级
    verify + judge 三件套;scan/plan fanout 整段跳过,task_map 由
    kernel 在入口触发时机械合成单任务(runtime/light_flow.py),
    机械验收门(admission/F7/树哈希/judge)一个不拆。复杂任务须在
    Run 启动前显式选择全拓扑(topology: fanout)。
    """
    return _expand_product_flow_light(
        params,
        backend=backend,
        verify_backend=verify_backend,
        flow_kind="prd",
        entry_default="prd.requested",
        pipeline_id="prd-lanes",
        judge_role_default="judge-prd",
        impl_pattern_keys=("implRolePattern", "impl_role_pattern"),
        impl_pattern_default="dev-lane-{lane}",
        objective_ref_keys=("prdRef", "prd_ref"),
        default_quality="product-demo",
        default_delivery="report_and_demo",
    )


def _expand_product_flow_light(
    params: dict,
    *,
    backend: str,
    verify_backend: str,
    flow_kind: str,
    entry_default: str,
    pipeline_id: str,
    judge_role_default: str,
    impl_pattern_keys: tuple[str, ...],
    impl_pattern_default: str,
    objective_ref_keys: tuple[str, ...],
    default_quality: str,
    default_delivery: str,
) -> dict[str, Any]:
    if _product_acceptance_mode_param(params) == "blocking":
        raise WorkflowProfileError(
            f"{flow_kind} topology: light has no planner to produce "
            "product_acceptance_spec; productAcceptanceMode: blocking "
            "requires topology: fanout"
        )
    entry = str(_pick(
        params, "entryTrigger", "entry_trigger", default=entry_default,
    ))
    judge_role = str(_pick(params, "judgeRole", "judge_role", default=judge_role_default))
    role_defaults = _role_defaults_param(
        _pick(params, "roleDefaults", "role_defaults"),
        name=f"{flow_kind}.roleDefaults",
    )
    bundles = _mapping_param(
        _pick(params, "roleSkillBundles", "role_skill_bundles"),
        name=f"{flow_kind}.roleSkillBundles",
    )
    roles = [
        _controller_role(
            judge_role,
            backend=backend,
            role_kind="reader",
            role_defaults=role_defaults,
            skills=_role_skills(bundles, judge_role),
        ),
    ]
    lane_template = _lane_role_template(
        backend=backend,
        verify_backend=verify_backend,
        role_defaults=role_defaults,
    )
    impl_skills = _role_skills(bundles, "impl")
    if flow_kind == "issue" and "impl" not in bundles:
        impl_skills = _role_skills(bundles, "fix")
    if impl_skills:
        lane_template["skills_by_stage"]["impl"] = impl_skills
    if _role_skills(bundles, "verify"):
        lane_template["skills_by_stage"]["verify"] = _role_skills(bundles, "verify")
    pipeline = _flow_kernel_lane_pipeline(
        pipeline_id=pipeline_id,
        lanes=1,
        impl_pattern=str(_pick(
            params, *impl_pattern_keys,
            default=impl_pattern_default,
        )),
        verify_pattern=str(_pick(
            params, "verifyRolePattern", "verify_role_pattern",
            default="verify-lane-{lane}",
        )),
        lane_template=lane_template,
        schema_profile="canonical-dag/v8",
        task_map_ref=str(_pick(
            params, "taskMapRef", "task_map_ref", default="${task_map_ref}",
        )),
        stage_transition="stage_barrier",
        final={
            "when": "all_tasks_verified",
            "role": judge_role,
            "trigger": "flow.goal.closed",
            "success": GOAL_CLOSURE_SYNTHESIZED,
            "failure": GOAL_CLOSURE_SYNTHESIS_FAILED,
        },
    )
    metadata = _controller_metadata(
        kind=flow_kind,
        params=params,
        default_quality=default_quality,
        default_delivery=default_delivery,
        default_discovery="",
    )
    metadata["topology"] = "light"
    metadata["light_entry_trigger"] = entry
    objective_ref = str(_pick(params, *objective_ref_keys, default=""))
    metadata["objective_ref"] = objective_ref
    metadata[f"{flow_kind}_ref"] = objective_ref
    metadata["target_root"] = str(_pick(params, "targetRoot", "target_root", default=""))
    return {
        "roles": roles,
        "stages": [],
        "pipelines": [pipeline],
        "entry_stage_id": f"{pipeline_id}-impl",
        "external_triggers": [entry, "task_map.ready"],
        "schema_profile": "canonical-dag/v8",
        "metadata": metadata,
    }


def expand_prd_flow(params: dict) -> dict[str, Any]:
    """PrdFlow → minimal product-build controller."""
    unknown = sorted(str(k) for k in params if str(k) not in _KNOWN_PRD_FLOW_KEYS)
    if unknown:
        raise WorkflowProfileError(
            f"PrdFlow: unknown param(s) {unknown} (fail-closed)"
        )
    prd_readiness = str(_pick(params, "prdReadiness", "prd_readiness", default="raw") or "raw").strip().lower()
    if prd_readiness not in {"raw", "approved"}:
        raise WorkflowProfileError(f"PrdFlow.prdReadiness must be raw or approved, got {prd_readiness!r}")
    default_plan_mode = "task_map_only" if prd_readiness == "approved" else "full"
    plan_mode = str(_pick(params, "planMode", "plan_mode", default=default_plan_mode) or default_plan_mode).strip().lower()
    if plan_mode not in {"full", "task_map_only"}:
        raise WorkflowProfileError(f"PrdFlow.planMode must be full or task_map_only, got {plan_mode!r}")
    change_surface = str(_pick(params, "changeSurface", "change_surface", default="auto") or "auto").strip().lower()
    if change_surface not in {"auto", "library", "backend_library", "api", "ui", "fullstack"}:
        raise WorkflowProfileError(f"PrdFlow.changeSurface invalid: {change_surface!r}")
    raw_skip_scan = _pick(params, "skipScan", "skip_scan", default=None)
    if raw_skip_scan is not None and type(raw_skip_scan) is not bool:
        raise WorkflowProfileError("PrdFlow.skipScan must be a boolean")
    skip_scan = bool(raw_skip_scan) if raw_skip_scan is not None else (
        prd_readiness == "approved" or plan_mode == "task_map_only"
    )
    reasoning_efforts = _mapping_param(
        _pick(params, "roleReasoningEfforts", "role_reasoning_efforts"),
        name="PrdFlow.roleReasoningEfforts",
    )
    readonly_transport = str(_pick(params, "readonlyTransport", "readonly_transport", default="") or "").strip()
    if readonly_transport and readonly_transport not in {"tmux", "stream-json", "codex-app-server"}:
        raise WorkflowProfileError(f"PrdFlow.readonlyTransport invalid: {readonly_transport!r}")
    role_transports = _mapping_param(
        _pick(params, "roleTransports", "role_transports"),
        name="PrdFlow.roleTransports",
    )
    for rk, rv in role_transports.items():
        if str(rv or "").strip() not in {"tmux", "stream-json", "codex-app-server"}:
            raise WorkflowProfileError(f"PrdFlow.roleTransports.{rk} invalid: {rv!r}")

    from zf.core.config.plan_review import resolve_plan_review
    effective_review_params = dict(params)
    if (
        (prd_readiness == "approved" or plan_mode == "task_map_only")
        and "planReview" not in params
        and "plan_review" not in params
        and "planCriticEnabled" not in params
        and "plan_critic_enabled" not in params
    ):
        effective_review_params["planReview"] = {
            "mode": "none",
            "reason": "approved PRD preview uses OA task-map compilation with Kernel mechanical gate",
        }
    try:
        plan_review = resolve_plan_review(effective_review_params)
    except ValueError as exc:
        raise WorkflowProfileError(str(exc)) from exc
    plan_critic_enabled = plan_review["mode"] != "none"
    lanes = int(_pick(params, "lanes", "laneCount", "lane_count", default=2))
    backend = str(_pick(params, "backend", default="codex"))
    verify_backend = str(_pick(
        params,
        "verifyBackend",
        "verify_backend",
        default="",
    ))
    topology = str(_pick(params, "topology", default="fanout")).strip() or "fanout"
    for external, canonical in (("reviewInputMaxBytes", "review_input_max_bytes"),
                                ("reviewInputMaxPages", "review_input_max_pages")):
        if external in params and canonical in params:
            raise WorkflowProfileError(f"PrdFlow.{external} aliases are ambiguous")
        if (external in params or canonical in params) and (topology != "fanout" or not plan_critic_enabled):
            raise WorkflowProfileError(f"PrdFlow.{external} requires fanout with Plan Critic enabled")
    if topology not in {"fanout", "light"}:
        raise WorkflowProfileError(
            f"PrdFlow: unknown topology {topology!r} (fanout|light)"
        )
    task_pipeline = _compile_product_task_pipeline(
        params,
        flow_kind="prd",
        lanes=lanes,
        impl_pattern=str(_pick(
            params, "implRolePattern", "impl_role_pattern",
            default="dev-lane-{lane}",
        )),
        verify_pattern=str(_pick(
            params, "verifyRolePattern", "verify_role_pattern",
            default="verify-lane-{lane}",
        )),
    )
    if task_pipeline is not None and topology != "fanout":
        raise WorkflowProfileError(
            "prd-flow-v4-task-pipeline requires topology: fanout"
        )
    raw_cand_width = _pick(params, "candidateVerifyWidth", "candidate_verify_width", default=None)
    if raw_cand_width is not None:
        if type(raw_cand_width) is not int or not (1 <= raw_cand_width <= lanes):
            raise WorkflowProfileError(
                f"PrdFlow.candidateVerifyWidth must be an integer in 1..{lanes}, got {raw_cand_width!r}"
            )
    if task_pipeline is not None and task_pipeline.get("mode") == "blocking":
        raw_tp = _pick(params, "taskPipeline", "task_pipeline")
        raw_cand = raw_tp.get("candidate") if isinstance(raw_tp, dict) else None
        explicit_tp_width = (
            isinstance(raw_cand, dict)
            and ("verifyWidth" in raw_cand or "verify_width" in raw_cand)
        )
        if raw_cand_width is not None:
            task_pipeline["candidate"]["verify_width"] = raw_cand_width
        elif not explicit_tp_width and change_surface in {"library", "backend_library"}:
            task_pipeline["candidate"]["verify_width"] = 1
    if "stageTeams" in params and "stage_teams" in params:
        raise WorkflowProfileError("PrdFlow stageTeams aliases are ambiguous")
    if topology == "light":
        if "stageTeams" in params or "stage_teams" in params:
            raise WorkflowProfileError("stage_teams requires PrdFlow fanout")
        if "planReview" in params or "plan_review" in params:
            raise WorkflowProfileError("planReview requires fanout topology with a Plan stage")
        return _expand_prd_flow_light(
            params,
            backend=backend,
            verify_backend=verify_backend,
        )
    entry = str(_pick(
        params, "entryTrigger", "entry_trigger",
        default="prd.requested",
    ))
    task_map_ref = str(_pick(
        params, "taskMapRef", "task_map_ref",
        default="${task_map_ref}",
    ))
    scan_roles = _list_param(
        _pick(params, "scanRoles", "scan_roles", default=["product-scan", "tech-scan"]),
        name="PrdFlow.scanRoles",
    ) or ["product-scan", "tech-scan"]
    default_plan_role = "orchestrator" if plan_mode == "task_map_only" else "planner"
    plan_role = str(_pick(params, "planRole", "plan_role", default=default_plan_role))
    plan_critic_role = str(_pick(
        params,
        "planCriticRole",
        "plan_critic_role",
        default="plan-critic",
    ))
    impl_pattern = str(_pick(
        params, "implRolePattern", "impl_role_pattern",
        default="dev-lane-{lane}",
    ))
    verify_pattern = str(_pick(
        params, "verifyRolePattern", "verify_role_pattern",
        default="verify-lane-{lane}",
    ))
    discovery_role = str(_pick(
        params,
        "discoveryRole",
        "discovery_role",
        default="flow-discovery",
    ))
    judge_role = str(_pick(params, "judgeRole", "judge_role", default="judge-prd"))
    role_defaults = _role_defaults_param(
        _pick(params, "roleDefaults", "role_defaults"),
        name="PrdFlow.roleDefaults",
    )
    def _defaults_for(stage_key: str, default_effort: str = "", *, is_reader: bool = True) -> dict[str, Any]:
        merged = dict(role_defaults)
        explicit = str(reasoning_efforts.get(stage_key) or "").strip().lower()
        if explicit:
            merged["model_reasoning_effort"] = explicit
        elif default_effort and plan_mode == "task_map_only":
            merged.setdefault("model_reasoning_effort", default_effort)
        explicit_transport = str(role_transports.get(stage_key) or "").strip()
        if explicit_transport:
            merged["transport"] = explicit_transport
        elif is_reader and readonly_transport:
            if readonly_transport != "codex-app-server" or backend == "codex":
                merged["transport"] = readonly_transport
        return merged

    discovery_disabled_by_surface = (
        change_surface in {"library", "backend_library"}
        # Scoped Readers submit partial observations. Blocking acceptance still needs an assembler.
        and not (task_pipeline and task_pipeline.get("mode") == "blocking"
                 and _product_acceptance_mode_param(params) == "blocking")
        and "postVerifyDiscovery" not in params
        and "post_verify_discovery" not in params
    )
    bundles = _mapping_param(
        _pick(params, "roleSkillBundles", "role_skill_bundles"),
        name="PrdFlow.roleSkillBundles",
    )
    roles = [
        *(
            [
                _controller_role(
                    role,
                    backend=backend,
                    role_kind="reader",
                    role_defaults=_defaults_for("scan", "medium"),
                    skills=_role_skills(bundles, "scan") or _role_skills(bundles, role),
                )
                for role in scan_roles
            ]
            if not skip_scan
            else []
        ),
        _controller_role(
            plan_role,
            backend=backend,
            role_kind="reader",
            role_defaults={
                **_defaults_for("plan", "medium"),
                **({"lifecycle": {"mode": "resident"}} if plan_role == "orchestrator" else {}),
            },
            skills=_role_skills(bundles, plan_role) or _role_skills(bundles, "planner"),
        ),
        *([_controller_role(
            plan_critic_role,
            backend=backend,
            role_kind="reader",
            role_defaults=_defaults_for("plan-critic", "medium"),
            skills=(
                _role_skills(bundles, plan_critic_role)
                or _role_skills(bundles, "plan-critic")
            ),
        )] if plan_critic_enabled else []),
        *([_controller_role(
            discovery_role,
            backend=backend,
            role_kind="reader",
            role_defaults=_defaults_for("discovery", "medium"),
            skills=(
                _role_skills(bundles, discovery_role)
                or _role_skills(bundles, "discovery")
            ),
        )] if not discovery_disabled_by_surface else []),
        _controller_role(
            judge_role,
            backend=backend,
            role_kind="reader",
            role_defaults=_defaults_for("judge"),
            skills=_role_skills(bundles, judge_role),
        ),
    ]
    plan_trigger = entry if skip_scan else "prd.scan.completed"
    if plan_mode == "task_map_only":
        plan_instructions = list(_PRD_TASK_MAP_ONLY_INSTRUCTIONS)
    else:
        plan_source = (
            "Read the bound PRD and inspect the relevant code and tests to produce"
            if skip_scan else "Convert the completed PRD scan into"
        )
        plan_instructions = [
            f"{plan_source} a machine-readable task_map and a human-readable plan.",
            *_PRD_PLAN_INSTRUCTIONS,
        ]
        if plan_role != "orchestrator":
            plan_instructions.append(
                "Read artifact_package.task_input_policy in the effective flow metadata. When task-scoped-v1 is selected, every Task must declare evidence_contract.plan_input_selection; produce execution_spec and task_execution_input plus the full acceptance/test/real-E2E matrices. Follow zf-yoke-planner-role-context for complete shared and task-specific obligations; do not leave this policy implicit."
            )
        plan_instructions.extend(_TASK_MAP_CONTRACT_INSTRUCTIONS)
    from zf.core.config.product_acceptance_agent import ACCEPTANCE_METHOD, PLAN_METHOD, PRODUCT_AGENT
    if discovery_role == PRODUCT_AGENT:
        plan_instructions.append(PLAN_METHOD)
    if (
        (plan_mode == "task_map_only" or plan_role == "orchestrator")
        and _pick(params, "planInputPolicy", "plan_input_policy", default="full") == "task-scoped-v1"
    ):
        plan_instructions.extend([
            "Supply execution_spec, task_execution_input (shared + one partition per task_id), acceptance_matrix, test_matrix and real_e2e_matrix. Keep global matrices out of task partitions.",
            "Each task needs evidence_contract.plan_input_selection with schema_version task-plan-input-selection.v1 and nonempty implementation and task-verify lists. Each must select execution_spec or task_execution_input from this package.",
            "Use skills_required for shared methods only, stage_skills_required.impl and .verify for stage-specific methods. Optional methods may be empty.",
        ])
    stages = [
        *(
            [
                {
                    "id": "prd-scan",
                    "result_semantics": "artifact_production",
                    "trigger": entry,
                    "topology": "fanout_reader",
                    "roles": scan_roles,
                    "target_ref": str(_pick(params, "targetRef", "target_ref", default="HEAD")),
                    "criteria": {"instructions": _PRD_SCAN_INSTRUCTIONS},
                    "aggregate": {
                        "mode": "wait_for_all",
                        "success_event": "prd.scan.completed",
                        "failure_event": "prd.scan.failed",
                        "child_success_event": "prd.scan.child.completed",
                        "child_failure_event": "prd.scan.child.failed",
                    },
                },
            ]
            if not skip_scan
            else []
        ),
        {
            "id": "prd-plan",
            "attempt_domain": "plan",
            "result_semantics": "artifact_production",
            "trigger": plan_trigger,
            "topology": "fanout_reader",
            "roles": [plan_role],
            "criteria": {"instructions": plan_instructions},
            "aggregate": {
                "mode": "wait_for_all",
                "success_event": "task_map.ready",
                "failure_event": "prd.plan.failed",
                "child_success_event": "prd.plan.child.completed",
                "child_failure_event": "prd.plan.child.failed",
                **({"synth_role": plan_critic_role} if plan_critic_enabled else {}),
                **{canonical: _pick(params, external, canonical)
                   for external, canonical in (
                       ("reviewInputMaxBytes", "review_input_max_bytes"),
                       ("reviewInputMaxPages", "review_input_max_pages"))
                   if external in params or canonical in params},
            },
        },
    ]
    lane_template = _lane_role_template(
        backend=backend,
        verify_backend=verify_backend,
        role_defaults=role_defaults,
    )
    transport_by_stage: dict[str, str] = {}
    eff_verify_backend = verify_backend or backend
    if role_transports.get("impl"):
        transport_by_stage["impl"] = str(role_transports["impl"]).strip()
    if role_transports.get("verify"):
        transport_by_stage["verify"] = str(role_transports["verify"]).strip()
    elif readonly_transport and (readonly_transport != "codex-app-server" or eff_verify_backend == "codex"):
        transport_by_stage["verify"] = readonly_transport
    if transport_by_stage:
        lane_template["transport_by_stage"] = transport_by_stage
    if _role_skills(bundles, "impl"):
        lane_template["skills_by_stage"]["impl"] = _role_skills(bundles, "impl")
    if _role_skills(bundles, "verify"):
        lane_template["skills_by_stage"]["verify"] = _role_skills(bundles, "verify")
    _apply_task_pipeline_worker_lifecycle(lane_template, task_pipeline)
    pipeline = _flow_kernel_lane_pipeline(
        pipeline_id="prd-lanes",
        lanes=lanes,
        impl_pattern=impl_pattern,
        verify_pattern=verify_pattern,
        lane_template=lane_template,
        schema_profile="canonical-dag/v8",
        task_map_ref=task_map_ref,
        stage_transition="stage_barrier",
        final={
            "when": "all_tasks_verified",
            "role": judge_role,
            "trigger": "flow.goal.closed",
            "success": GOAL_CLOSURE_SYNTHESIZED,
            "failure": GOAL_CLOSURE_SYNTHESIS_FAILED,
        },
    )
    metadata = _controller_metadata(
        kind="prd",
        params=params,
        default_quality="product-demo",
        default_delivery="report_and_demo",
        default_discovery="" if discovery_disabled_by_surface else "product_completeness",
    )
    metadata["plan_mode"] = plan_mode
    metadata["prd_readiness"] = prd_readiness
    metadata["change_surface"] = change_surface
    metadata["skip_scan"] = skip_scan
    if discovery_disabled_by_surface:
        metadata["discovery_skipped_by_surface"] = True
    discovery_stage = _post_verify_discovery_stage(
        flow_kind="prd",
        discovery_role=discovery_role,
        enabled=bool(str(metadata.get("post_verify_discovery") or "").strip()),
    )
    if discovery_role == PRODUCT_AGENT:
        if (not discovery_stage or metadata["product_acceptance"]["mode"] != "blocking"
                or sum(role["name"] == PRODUCT_AGENT for role in roles) != 1):
            raise WorkflowProfileError("product-acceptance requires an independent blocking discovery Reader")
        metadata["product_acceptance"].update(independent_role=PRODUCT_AGENT, boundary_cases_required=True)
        discovery_stage["criteria"]["instructions"] = [*_POST_VERIFY_DISCOVERY_INSTRUCTIONS, *ACCEPTANCE_METHOD]
    if discovery_stage:
        stages.append(discovery_stage)
    if "planReview" in params or "plan_review" in params or not plan_critic_enabled:
        metadata["plan_review"] = plan_review
    metadata["prd_ref"] = str(_pick(params, "prdRef", "prd_ref", default=""))
    metadata["target_root"] = str(_pick(params, "targetRoot", "target_root", default=""))
    metadata["stack"] = str(_pick(params, "stack", default=""))
    if task_pipeline is not None:
        metadata["controller_profile"] = task_pipeline["profile_id"]
        metadata["task_pipeline"] = task_pipeline
        if task_pipeline["mode"] == "blocking":
            width = task_pipeline["candidate"].get("verify_width", lanes)
            metadata["candidate_reader_stage_roles"] = [verify_pattern.format(lane=i) for i in range(width)]
        semantic_profiles = metadata["result_protocol"][
            "semantic_submit_profiles"
        ]
        semantic_profiles.setdefault("implementation", "blocking")
        semantic_profiles.setdefault("task-verify", "blocking")
    expansion = {
        "roles": roles,
        "stages": stages,
        "pipelines": [pipeline],
        "external_triggers": [entry],
        "schema_profile": "canonical-dag/v8",
        "metadata": metadata,
        **({"entry_stage_id": "prd-plan"} if skip_scan else {}),
    }
    if "stageTeams" in params or "stage_teams" in params:
        from zf.core.config.stage_teams import compile_plan_team, normalize_stage_teams
        try:
            teams = normalize_stage_teams(_pick(params, "stageTeams", "stage_teams"))
            metadata["stage_teams"] = teams
            if "plan" in teams:
                compile_plan_team(expansion, teams["plan"], entry)
            if teams.keys() - {"plan"}:
                from zf.core.config.verification_stage_teams import apply_validation_teams
                apply_validation_teams(expansion, teams)
        except ValueError as exc:
            raise WorkflowProfileError(str(exc)) from exc
    return expansion


def expand_refactor_flow_v4_task_pipeline(params: dict) -> dict[str, Any]:
    """Compile v4 policy while retaining the v3 lane path as shadow baseline."""

    from zf.core.config.task_pipeline_profile import (
        TaskPipelineProfileError,
        compile_task_pipeline_profile,
    )

    profile_id = str(_pick(params, "flowProfile", "flow_profile", default=""))
    raw = _pick(params, "taskPipeline", "task_pipeline")
    lanes = int(_pick(params, "lanes", "laneCount", "lane_count", default=5))
    legacy = dict(params)
    legacy.pop("taskPipeline", None)
    legacy.pop("task_pipeline", None)
    legacy["flowProfile"] = "refactor-flow/v3"
    expansion = expand_refactor_flow_v3(legacy)
    try:
        compiled = compile_task_pipeline_profile(
            flow_kind="refactor",
            profile_id=profile_id,
            raw=raw,
            default_impl_roles=[f"dev-lane-{index}" for index in range(lanes)],
            default_verify_roles=[f"verify-lane-{index}" for index in range(lanes)],
        )
    except (TaskPipelineProfileError, ValueError) as exc:
        raise WorkflowProfileError(str(exc)) from exc
    if compiled is None:
        raise WorkflowProfileError(
            "refactor-flow-v4-task-pipeline requires taskPipeline"
        )
    for pipeline in expansion.get("pipelines", []):
        if not isinstance(pipeline, dict):
            continue
        template = pipeline.get("lane_role_template")
        if isinstance(template, dict):
            _apply_task_pipeline_worker_lifecycle(template, compiled)
    expansion["metadata"]["controller_profile"] = compiled["profile_id"]
    expansion["metadata"]["task_pipeline"] = compiled
    semantic_profiles = expansion["metadata"]["result_protocol"][
        "semantic_submit_profiles"
    ]
    semantic_profiles.setdefault("implementation", "blocking")
    semantic_profiles.setdefault("task-verify", "blocking")
    return expansion


WORKFLOW_PROFILES = {
    "refactor-flow/v1": expand_refactor_flow_v1,
    "refactor-flow/v3": expand_refactor_flow_v3,
    "refactor-flow-v4-task-pipeline": lambda params: (
        expand_refactor_flow_v4_task_pipeline(params)
    ),
}


def expand_workflow_profile(params: dict) -> dict[str, Any]:
    name = str(_pick(params, "flowProfile", "flow_profile", default=""))
    expander = WORKFLOW_PROFILES.get(name)
    if expander is None:
        raise WorkflowProfileError(
            f"unknown flow profile {name!r}; shipped: "
            f"{sorted(WORKFLOW_PROFILES)}"
        )
    return expander(params)


def _with_project_recovery_overrides(metadata: dict, project_metadata: dict) -> dict:
    return {**metadata, **{
        key: project_metadata[key] for key in ("milestone_handoff", "artifact_worker_cgroups")
        if key in project_metadata
    }}


def merge_expansion_into_body(body: dict, expansion: dict) -> None:
    """展开产物并入 ZfConfig body —— 三源守门:手写最高。

    - roles:同名手写存在则跳过 profile role(手写覆盖);
    - stages:同 trigger 手写存在则跳过 + WARN(漂移提示,G3 同规则);
    - pipelines:append(lane 物化的守门在 G3);
    - dag.schema_profile:手写缺位才填。
    """
    roles = body.setdefault("roles", [])
    have = {str(r.get("name") or "") for r in roles if isinstance(r, dict)}
    for role in expansion["roles"]:
        if role["name"] not in have:
            roles.append(role)

    workflow = body.setdefault("workflow", {})
    stages = workflow.setdefault("stages", [])
    if expansion.get("entry_stage_id") == "prd-plan":
        # Old registered PRD controllers explicitly route to the scan stage.
        for kind in ("prd", "feat"):
            route = (workflow.get("kind_routes") or {}).get(kind)
            if isinstance(route, dict) and route.get("pattern_id") == "prd-scan":
                route["pattern_id"] = "prd-plan"
        merged_names = {str(r.get("name") or "") for r in roles if isinstance(r, dict)}
        if "planner" not in merged_names and "orchestrator" in merged_names:
            rework = workflow.get("rework_routing")
            if isinstance(rework, dict):
                rework.pop("prd.scan.failed", None)
                for ev, target in list(rework.items()):
                    if target == "planner":
                        rework[ev] = "orchestrator"
            replan = workflow.get("admission_replan")
            if isinstance(replan, dict) and replan.get("resynth_trigger") == "prd.scan.completed":
                replan["resynth_trigger"] = "prd.requested"
    hand_triggers = {
        (
            str(s.get("trigger") or ""),
            str(s.get("flow_kind") or "").strip().lower(),
        )
        for s in stages if isinstance(s, dict)
    }
    emitted_triggers = set(hand_triggers)
    stage_ids = {stage["id"] for stage in stages if isinstance(stage, dict) and stage.get("id")}
    for stage in expansion["stages"]:
        stage_key = (
            str(stage.get("trigger") or ""),
            str(stage.get("flow_kind") or "").strip().lower(),
        )
        triggers = hand_triggers if stage["id"] == "prd-judge-advisory" else emitted_triggers
        if stage_key[0] == "workflow.invoke.requested":
            # An invocation addresses one registered pattern by ID, never all listeners.
            if stage["id"] in stage_ids:
                continue
        elif stage_key in triggers or (stage_key[0], "") in triggers:
            print(
                f"Warning: flowProfile stage {stage['id']!r} skipped; "
                f"hand-written stage already covers trigger "
                f"{stage['trigger']!r} (hand-written stage takes precedence)",
                file=sys.stderr,
            )
            continue
        stages.append(stage)
        stage_ids.add(stage["id"])
        emitted_triggers.add(stage_key)

    workflow.setdefault("pipelines", []).extend(expansion["pipelines"])
    admission_replan = expansion.get("admission_replan")
    if isinstance(admission_replan, dict):
        workflow.setdefault("admission_replan", dict(admission_replan))
    dag = workflow.setdefault("dag", {})
    if isinstance(dag, dict):
        if not dag.get("schema_profile"):
            dag["schema_profile"] = expansion["schema_profile"]
        ext = dag.setdefault("external_triggers", [])
        if isinstance(ext, list):
            for trig in expansion.get("external_triggers", []):
                if trig not in ext:
                    ext.append(trig)
    metadata = expansion.get("metadata") or {}
    if isinstance(metadata, dict) and metadata:
        flow_kind = str(expansion.get("flow_kind") or metadata.get("flow_kind") or "")
        if expansion.get("multi_kind") and flow_kind:
            metadata_by_kind = workflow.setdefault("_flow_metadata_by_kind", {})
            if isinstance(metadata_by_kind, dict):
                prior = metadata_by_kind.get(flow_kind) or {}
                metadata_by_kind[flow_kind] = _with_project_recovery_overrides(metadata, prior)
            routes = workflow.setdefault("kind_routes", {})
            if isinstance(routes, dict):
                route = routes.setdefault(flow_kind, {})
                if isinstance(route, dict):
                    route.setdefault("pattern_id", str(expansion.get("entry_stage_id") or ""))
                if flow_kind == "prd":
                    routes.setdefault("feat", {"alias": "prd"})
        else:
            flow_meta = workflow.setdefault("_flow_metadata", {})
            if isinstance(flow_meta, dict):
                flow_meta.update(_with_project_recovery_overrides(metadata, flow_meta))

    # canonical-dag/v8 and refactor-flow/v5 terminate through the admitted
    # Thin Judge -> Completion Gate protocol. Keep hand-written goal settings
    # authoritative, but make the protocol runnable for a bare Flow document.
    if expansion.get("schema_profile") in {"canonical-dag/v8", "refactor-flow/v5"}:
        goal = body.setdefault("goal", {})
        if isinstance(goal, dict):
            goal.setdefault("enabled", True)
