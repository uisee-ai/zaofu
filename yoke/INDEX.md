# yoke/ INDEX

> 目录地图(2026-07-08 立，2026-12-02 Phase 3 深化收口)。**新增/删除技能必须同步本表**——
> `tests/test_structure_discipline.py::test_skills_index_matches_directory`
> 在 dev premerge 门里按名字集校验,漂移即红。描述取自 frontmatter。

发布分组以 [publication.json](publication.json) 为准。默认 12 项可隐式调用，另 4 项只可显式调用。两组同步开发镜像。其余方法由角色、阶段或显式引用提供，统一从 `yoke/<name>/SKILL.md` 维护。仓库根目录不再维护 `skills/` 别名。镜像一致、项目入口可见、实际读取是不同证据。

## 按项目选择方法

- 造父自身开发通过开发镜像发现方法。内部架构专项评审使用 `zf-harness-design-impl-game-review`，受控修复与手工接管分别保留专用权限。
- 外部项目的技术、产品、风险及架构讨论按目标项目给出的需求、代码与证据使用 `zf-project-suggest`。研究风险与计划审查分开，后者才使用 `zf-yoke-critic-role-context`。
- 控制器的调度、审计与独立签收合同对交付仍然有效。它们不能要求目标工程复制控制器的目录、事件名或测试命令。
- See the [evaluation guide](../scripts/skill-scope-evaluation.md) for distribution checks and offline comparisons.

## 第一方方法

- `living-scenarios` — Create reproducible, interactive simulations from natural-language briefs. Use for what-if experiments, photoreal or cinematic 3D driving shots, braking films and perception demos, traffic, robotics, ecosystems and logistics with state-driven decisions or consequences. Skip static illustrations and purely decorative motion.
- `zaofu-bug-fix-cycle` — Manual operator recovery after zaofu.bug.detected in a managed project, only when automatic repair has not taken ownership.
- `zf-advisor` — Request an independent read-only second opinion from a different provider before a risky decision.
- `zf-backlog-batch-closeout` — Execute or close an approved ZaoFu task batch. Link implementation commits and verification before archiving the task.
- `zf-browser-e2e-contract` — Prepare or review a contracted Docker/Playwright browser check in a clean checkout. Use when the project selects this runner or requests the ZaoFu Docker browser convention.
- `zf-bug-reproduction` — Reproduce a reported ZaoFu defect, isolate the cause and check a fix. Use for local failures, not CI classification.
- `zf-channel-discussion-participant` — Use for every active lens in a ZaoFu fanout-then-synthesis Channel. Defines independent blind analysis, typed atomic questions, targeted cross-review, freeze, and final sign-off without taking over runtime state.
- `zf-channel-discussion-synthesizer` — Use for the designated synthesizer in a ZaoFu fanout-then-synthesis Channel. Defines typed question-graph normalization, targeted cross-review, owner frontier, evidence-bound synthesis, dissent preservation, and all-role sign-off.
- `zf-channel-incident-triage` — Use for tech_leader, qa_analyst, or security_reviewer members in a ZaoFu incident-triage Channel. Produces an evidence-backed diagnosis and safe action proposal while leaving recovery execution to Run Manager and controlled actions.
- `zf-channel-quick-change` — Use for tech_leader, dev_reviewer, or qa_analyst members in a ZaoFu quick-change Channel. Produces a bounded change recommendation and verification surface without implementing or starting a workflow.
- `zf-channel-research-participant` — Use for researcher, arch, or critic members in a ZaoFu research-review Channel. Keeps the review evidence-led and discussion-only without starting ResearchFlow or producing a delivery task map.
- `zf-channel-research-synthesizer` — Use when synthesizing a ZaoFu research-review Channel. Produces an evidence-bound research synthesis and optional workflow recommendation without starting a workflow or creating a refactor task map.
- `zf-channel-security-review` — Use for a security_reviewer in ZaoFu Channel discussions. Reviews permissions, data exposure, trust boundaries, secrets, and external effects while remaining read-only and proposal-only.
- `zf-ci-failure-triage` — Diagnose red ZaoFu CI runs. Compare the first failure with the baseline and separate regressions, infrastructure and flaky tests.
- `zf-committee` — Request a read-only cross-provider panel to compare two independent reviews and resolve material disagreements.
- `zf-cr` — Review ZaoFu code, diffs or architecture for regressions, state ownership and readiness. Read-only. Use for a review, not implementation.
- `zf-document-reading` — Structure business-first PRD/Plan prose, keep SHA/ledger metadata in appendices, deduplicate canonical clauses, and capture version-bound reading evidence.
- `zf-dynamic-artifact-gate` — Use in ZaoFu issue, PRD, or refactor workflows when plan, verify, judge, or replan stages must generate run-specific fact artifacts and artifact/matrix gate configs instead of hard-coding project facts in runtime or static JSON. Triggers on gate_config_ref, artifact_matrix_gate, scan inventory coverage, acceptance/test matrices, goal gap reports, or verify-rescan gap loops.
- `zf-dynamic-workflow` — Author or preview a ZaoFu dynamic workflow with typed stages, session inputs and bounded execution.
- `zf-evidence-synthesis` — 在 ZaoFu evidence-synthesis-v1 的 scope、采集、综合或独立验证阶段执行资料核验；沿用当前阶段的产物合同，不负责启动流程或批准交付。
- `zf-find-simplifications` — Audit ZaoFu simplification opportunities with caller evidence and tradeoffs. Use for a requested simplification review, not routine implementation or fixes.
- `zf-gap-task-synth` — Use to synthesize bounded gap tasks from a failed verify/rescan result without duplicating the original task-map schema or reopening unrelated completed work.
- `zf-goal-closure-judge-contract` — Use only for final read-only Thin Judge goal closure synthesis consuming admitted planning, verification, waiver, and closure-fact artifacts into goal-closure-result.v1.
- `zf-goal-closure-replan-contract` — Use for ZaoFu post-verify discovery, module parity rescan, and incremental goal-gap replanning to either certify zero-gap closure evidence or synthesize bounded gap_tasks without reopening completed work.
- `zf-harness-backlog-synthesis` — Use after design.critique.done verdict=approve to accept/merge arch candidate artifacts and synthesize the final task contract or plan/backlog artifacts (with 6 required_backlog_refs). Finalization is the orchestrator's exclusive job at stage backlog.
- `zf-harness-commit-push` — Commit, push, merge or close a landed ZaoFu worktree when authorized. Check staged paths and preserve concurrent work.
- `zf-harness-design-handoff` — Use when you are arch about to emit arch.proposal.done OR critic about to emit design.critique.done. Defines the shared schema both sides agree on so orchestrator can synthesize the backlog (6 refs) at stage backlog without ambiguity.
- `zf-harness-design-impl-game-review` — Use for evidence-backed ZaoFu architecture reviews that adjudicate docs/design intent against the current implementation.
- `zf-harness-evidence-collection` — Use when comparing product workflows or collecting ZaoFu gate, test, review, or judge evidence that must be machine-routable and auditable.
- `zf-harness-gate-evaluator` — Use when evaluating ZaoFu review, test, critic, quality, or judge gates with structured pass/fail evidence, or when a candidate proposal from channel, research, plan, or backlog synthesis needs a lightweight candidate-level gate before task-map or workflow handoff.
- `zf-harness-self-improve` — Review internal ZaoFu sessions, runtime evidence or repeated work to improve prompts, skills and development workflows.
- `zf-harness-state-sync` — Use when a ZaoFu role reports progress, blockers, done intent, or state mismatch; keeps runtime truth in deterministic stores and events.
- `zf-harness-verification-checklist` — Use before a ZaoFu Verify/test role issues a product verdict; checks target binding, acceptance coverage, reproducibility, and failure classification without owning runtime state.
- `zf-integration-acceptance-review` — Bounded read-only semantic review for an admitted high/critical Task after independent Verify and before incremental Candidate integration.
- `zf-project-suggest` — Evaluate external ideas, product requirements or architecture against the selected project's code, constraints and tests. Use for product, technical or risk research and architecture review.
- `zf-record-browser-demo` — Record a reproducible browser demo only when a recording, GIF or video is requested. Ordinary UI checks and screenshots do not require recording.
- `zf-refactor-generalization-audit` — Assess whether a ZaoFu refactor or fix transfers to a different project. Identify assumptions and preflight checks. Use for transfer analysis, not a local fix.
- `zf-refactor-parity-contract` — Unified parity contract for agent refactors across provider/model adapters, tools/skills, memory/context, and Web UI/TUI surfaces.
- `zf-requirement-reconciliation` — Reconcile raw chat/attachment inputs against deliverable specs, preserve qualitative constraints, gate unresolved decisions by latest decision point, and enforce the five PRD quality closures.
- `zf-research-adaptive-root` — Execute one opt-in ZaoFu adaptive Research root operation with bounded provider-native read-only subagents, evidence reconciliation, one root result, and explicit provider-operation provenance. Use only for the registered research:adaptive-pilot route.
- `zf-research-fanout-trigger` — Prepare the fixed-role ZaoFu research fanout for a supplied question, source set and output contract.
- `zf-research-preflight-law` — Use before and after ZaoFu research, autoresearch, project suggestion, competitive analysis, codebase reference review, or source-dependent planning to record research preflight, source freshness, degraded-run status, and LAW sections: Limits, Assumptions, Warnings.
- `zf-self-repair` — ZaoFu AUTHORIZED self-repair playbook for Claude or Codex. Use ONLY when the operator has authorized auto-repair through a verified kernel dispatch, control-plane policy, or explicit environment override and an autoresearch bug_candidate / supervisor attention names a harness self-bug to fix. Turns a detected harness failure into a tracked loop: write a backlog, fix in an isolated worktree, verify with the candidate's success criteria, then hand off a clean candidate and active audit record for independent validation — or, on red verify or over the attempt cap, leave it un-merged and escalate. Never merges an unverified change; the backlog + commit trail is the audit record the operator follows.
- `zf-spec-format` — Write or review a ZaoFu feature spec with scope, owner decisions and verifiable acceptance criteria.
- `zf-verify-zaofu` — Verify a ZaoFu candidate, release or recovery against a baseline. Use for a verification request, not routine edits, CI diagnosis or review.
- `zf-workflow-start-planner` — Propose a ZaoFu workflow route for a tracked task from the active catalog. Use for route planning, not status checks, plain code changes or execution.
- `zf-workflow-synthesis` — Provider-neutral ZaoFu method for selecting IssueFlow, PrdFlow, RefactorFlow, or a registered Workflow from a confirmed Requirement and returning a short typed FlowSpec. Use only for Workflow Synthesis before Proposal compilation; do not decompose Tasks, edit zf.yaml, approve a Proposal, or start a Run.
- `zf-yoke-critic-role-context` — Use for ZaoFu adversarial Plan Critic reviews auditing proposed task maps, vertical dependencies, ownership boundaries, and command readiness before writer fanout admission.
- `zf-yoke-dev-worker-role-context` — Use for ZaoFu implementation workers (dev-lane / fix-lane) executing one task slice inside a bound worktree, running literal contract verification checks, and submitting exact committed revision handoffs.
- `zf-yoke-orchestrator-role-context` — Use for ZaoFu resident orchestrator (OA) checkpoints adjudicating semantic_failure, candidate_repair directives, and recovery triage without mutating canonical stores directly.
- `zf-yoke-planner-role-context` — Use for ZaoFu PRD, issue, or refactor task-map producers converting confirmed scope and portable matrix drafts into executable vertical task_map.json, source_index.json, and acceptance/test ports.
- `zf-yoke-test-evaluator-role-context` — Use for ZaoFu independent verification workers (task-verify / candidate-verify / scan-verification) evaluating bound commits across acceptance criteria and reporting structured coverage matrices.

## 独立方法（按需加载）

- `yoke/context-hygiene` — Context hygiene for long-running ZaoFu sessions: bounded scoped reads, unfamiliar-module system maps, ambiguity escalation, and recycle/PreCompact recovery.
- `yoke/debugging-triage` — Systematic worker-level debugging: a Stop-the-Line triage process for test failures, broken builds, or unexpected behavior during a task. Used routinely by writer/dev roles; mechanically paired with honest completion reporting, the rework evidence chain, and rejection counterevidence. Diagnosis of stalled runs that fail to converge belongs to diagnosis (a Tier-2 role).
- `yoke/diagnosis` — Tier-2 诊断角色(diagnostician)的 attach 诊断方法:读现场→根因假设→结构化 next_action。消费 diagnosis.requested,产出经 schema 校验的 diagnosis.completed,与 Tier-2 诊断合约(doc 131 §5)机械配对。
- `yoke/source-verification` — Use when a build or scan relies on a version-specific API, a protocol detail, or a claim about an existing capability. Consult the method to select and cite evidence when sources are missing or disagree.
- `yoke/tdd-evidence` — Test-driven development + completion evidence discipline: tests first, reproduce bugs first, tests as evidence. Use whenever writer/dev roles implement logic, fix bugs, or change behavior; completion evidence is mechanically paired with the kernel completion audit.
