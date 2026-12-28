import type { WorkflowRequestDetail } from "../src/api/types.js";
import { executionState, planChanges, planningPath, planStages, sameWorkflowVersion, stageGroups, stageQuote } from "../src/components/workflow/executionPlanModel.js";
import { readinessPresentation } from "../src/components/workflow/workflowProposalModel.js";
import { workflowStartActions } from "../src/components/workflow/workflowStartModel.js";

function check(value: unknown, why: string) {
  if (!value) throw new Error(why);
}
const nodes = [
  { id: "plan", roles: ["planner"] },
  { id: "web", roles: ["writer"], dependencies: ["plan"], trigger: "plan.ready" },
  { id: "service", roles: ["worker"], dependencies: ["plan"], trigger: "plan.ready" },
  { id: "verify", roles: ["judge"], dependencies: ["web", "service"], dependency_failure_events: ["retry"] },
  { id: "archive", roles: [] },
];
const detail = {
  result: { request_id: "T1", revision: 3, kind: "workflow", status: "proposed",
    proposal_digest: "D", proposal_ref: { ref: "proposal" } },
  proposal: { stage_graph: { nodes }, change_mode: "run_parameters_only", approval_status: "approvable",
    permissions: ["judge: read-only"], config_diff: "" },
  previous_proposal: { request_revision: 2, stage_graph: { nodes: [
    nodes[0], { ...nodes[1], roles: ["former"], dependencies: ["review"] }, { id: "review" },
  ] }, permissions: ["judge: write"], config_diff: "previous" },
  artifacts: { short_flow_spec: { generic_workflow_spec: { tasks: nodes.map(({ id }) => ({ name: id })) } } },
  links: {}, lifecycle: {}, operation: {}, requirement: {},
} as unknown as WorkflowRequestDetail;
const stages = planStages(detail);
check(planningPath(stages)?.stage.roles[0] === "planner", "Show the assigned planning role");
const productPlan = { ...stages[0], id: "prd-plan", roles: ["orchestrator"] };
const consumer = { ...stages[1], id: "prd-lanes-impl", trigger: "task_map.ready" };
check(planningPath([consumer, productPlan])?.stage.roles[0] === "orchestrator", "The compiled planner may be another role");
check(planningPath([consumer])?.kind === "task-map", "A direct route needs an explicit Task Map trigger");
check(planningPath([{ ...productPlan, id: "issue-triage" }])?.kind === "triage", "Issue triage produces a task map");
check(planningPath([stages[3]]) === null, "Incomplete proposals cannot imply a direct execution path");
for (const kind of ["prd", "issue", "refactor"]) {
  const pipeline = [
    { id: kind + "-post-verify-discovery", trigger: "flow.discovery.requested" },
    { id: kind + "-lanes-impl", trigger: "task_map.ready" },
    { id: kind + "-lanes-verify", trigger: "candidate.ready" },
    { id: kind + "-lanes-final", trigger: "flow.goal.closed" },
  ];
  const model = (items: typeof pipeline, family = kind) => planStages({
    ...detail, result: { ...detail.result, kind: family },
    proposal: { flow_family: family, stage_graph: { nodes: items } }, artifacts: {},
  }).map(stage => stage.id);
  const ids = pipeline.map(row => row.id);
  check(model(pipeline).join() === [ids[1], ids[2], ids[0], ids[3]].join(), "Review the verified candidate before final judgment");
  check(model(pipeline.slice(1)).join() === ids.slice(1).join(), "Light profiles must not gain a review");
  check(model(pipeline, "workflow").join() === ids.join(), "Leave custom workflows and their edges alone");
  check(model(pipeline.slice(0, 2)).join() === ids.slice(0, 2).join(), "Do not move stages without a matching verifier");
  check(pipeline[0].id === ids[0], "Do not mutate proposal evidence");
}
check(stageGroups(stages).map(group => group.length).join() === "1,2,1,1", "Group only actual branches");
check(stages.at(-1)?.dependencies.length === 0, "Do not invent a predecessor from list order");
check(stages[3].node.dependency_failure_events?.toString() === "retry", "Retain declared failure events");
const quote = stageQuote(detail, stages[3]);
check(quote.digest === "D" && quote.requestId === "T1" && quote.revision === "3" && JSON.parse(quote.text).stage_id === "verify",
  "A quote must reference the exact stage and proposal revision");
const changes = planChanges(detail)!;
check(changes.some(item => item.id === "review" && item.before && !item.after), "Keep removed stages despite current flow filtering");
check(changes.some(item => item.id === "verify" && !item.before && item.after), "Report new stages");
for (const field of ["roles", "dependencies", "permissions", "config_diff"]) {
  check(changes.some(change => change.field === field), "Missing difference in " + field);
}
check(planChanges({ ...detail, previous_proposal: null }) === null, "Missing comparison is not zero changes");
check(planChanges({ ...detail, previous_proposal: { ...detail.previous_proposal, request_revision: 1 } }) === null, "Reject a non-adjacent revision");
check(sameWorkflowVersion(detail, detail), "Matching request, digest and proposal ref are valid");
for (const change of [{ revision: 4 }, { proposal_digest: "other" }, { proposal_ref: { ref: "foreign" } }, { request_id: "T2" }]) {
  check(!sameWorkflowVersion(detail, { ...detail, result: { ...detail.result, ...change } }), "Reject stale identity");
}
check(workflowStartActions(detail).map(step => step.action).join() === "workflow-submit", "Parameter changes do not apply configuration");
check(!workflowStartActions({ ...detail, prd_blocker: "suspended" }).length, "Do not launch a paused PRD");
check(!workflowStartActions({ ...detail, result: { ...detail.result, run_id: "run" } }).length, "Do not launch an existing run");
for (const phase of ["running", "recovering", "waiting_human", "blocked", "waiting"]) {
  const lifecycle = { admission: { status: "running" }, execution_phase: phase };
  check(executionState({ ...detail, result: { ...detail.result, status: "blocked" }, lifecycle }) === phase,
    "Use the same live phase as the workflow graph");
  check(executionState({ ...detail, lifecycle: { ...lifecycle, terminal: "run.cancelled" } }) === "cancelled",
    "A past worker cannot reopen a terminal run");
}
check(executionState({ ...detail, lifecycle: { submitted: true } }) === "submitted", "A submission receipt is not a running process");
check(executionState({ ...detail, lifecycle: { submitted: true, runtime_start_failed: true } }) === "blocked", "A launch failure needs attention, not another submission");
check(executionState({ ...detail, lifecycle: { submitted: true, runtime_start_failed: true, run_started: true } }) === "running", "A live run supersedes a launch failure");
for (const [terminal, state] of Object.entries({
  "run.goal.completed": "completed", "run.completed": "completed", "run.goal.blocked": "blocked",
  "run.failed": "failed", "run.abandoned": "cancelled", "run.cancelled": "cancelled",
})) {
  check(executionState({ ...detail, lifecycle: { submitted: true, run_started: true, terminal } }) === state, "Wrong status " + terminal);
  const summary = readinessPresentation({ blockerCount: 0, requestStatus: "submitted", runStatus: "", terminal });
  check((summary.tone === "ok") === (state === "completed"), "Only completion is a successful terminal state");
}
check(!sameWorkflowVersion(detail, { ...detail, prd_review_event_id: "restored" }), "Withdrawn review requires a new explicit approval");
