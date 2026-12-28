import type { WorkflowRequestDetail } from "../../api/types";
import { normalizedFlowKind, stagesForCurrentFlow } from "./workflowProposalModel.js";

type Row = Record<string, unknown>;
const record = (value: unknown): Row => value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
const rows = (value: unknown) => Array.isArray(value) ? value.map(record) : [];
const str = (value: unknown) => typeof value === "string" ? value.trim() : "";
const strings = (value: unknown) => Array.isArray(value) ? value.map(str).filter(Boolean) : [];
const ordered = (items: string[]) => Array.from(new Set(items)).sort();

export function planStages(detail: WorkflowRequestDetail, proposal = detail.proposal) {
  // Never filter a prior revision through the current short flow. A removed stage must remain visible in the comparison.
  const shortFlow = proposal === detail.proposal ? record(detail.artifacts.short_flow_spec) : {};
  const flow = str(detail.result.selected_flow_family) || str(detail.result.kind);
  const nodes = stagesForCurrentFlow(rows(record(proposal.stage_graph).nodes), shortFlow, flow, str(proposal.flow_family));
  const kind = normalizedFlowKind(flow && flow !== "auto" ? flow : str(proposal.flow_family));
  // Built-in profiles declare the discovery reader before expanding the lanes.
  // Move it for presentation only. Custom graphs keep their declared order and edges.
  if (["prd", "issue", "refactor"].includes(kind) && !nodes.some(node => strings(node.dependencies).length)) {
    const review = nodes.findIndex(node => node.id === kind + "-post-verify-discovery" && node.trigger === "flow.discovery.requested");
    const verify = nodes.findIndex(node => node.id === kind + "-lanes-verify");
    if (review >= 0 && review < verify) {
      const [reader] = nodes.splice(review, 1);
      nodes.splice(verify, 0, reader);
    }
  }
  return nodes.map(node => ({
    id: str(node.id),
    label: str(node.label) || str(node.name),
    roles: ordered([...strings(node.roles), str(node.role)].filter(Boolean)),
    dependencies: ordered(strings(node.dependencies)),
    trigger: str(node.trigger),
    topology: str(node.topology),
    node,
  }));
}

export type PlanStage = ReturnType<typeof planStages>[number];
/** The preview describes only the selected revision's compiled route. */
export function planningPath(stages: PlanStage[]) {
  const owner = stages.find(stage => ["prd-plan", "refactor-plan", "flow-plan", "issue-triage"].includes(stage.id))
    ?? stages.find(stage => stage.roles.includes("planner"));
  if (owner) return { kind: owner.id === "issue-triage" ? "triage" : "plan", stage: owner } as const;
  const consumer = stages.find(stage => stage.trigger === "task_map.ready");
  return consumer ? { kind: "task-map", stage: consumer } as const : null;
}

export type StageQuote = { label: string; text: string; requestId: string; revision: string; digest: string };

export function stageQuote(detail: WorkflowRequestDetail, stage?: PlanStage): StageQuote {
  const requestId = str(detail.result.request_id);
  const revision = String(detail.result.revision);
  const digest = str(detail.result.proposal_digest);
  const label = 'Workflow v' + revision + ' · ' + (stage?.id || requestId);
  const text = JSON.stringify({ request_id: requestId, revision, proposal_digest: digest,
    ...(stage ? { stage_id: stage.id, roles: stage.roles, trigger: stage.trigger } : {}) });
  return { label, text, requestId, revision, digest };
}

// Group only declared parallel lanes or shared upstreams. Never synthesize edges from array order.
export function stageGroups(stages: PlanStage[]) {
  const groups = new Map<string, PlanStage[]>();
  for (const stage of stages) {
    const key = stage.dependencies.length
      ? JSON.stringify(["after", stage.dependencies, stage.trigger])
      : JSON.stringify(["stage", stage.id]);
    const group = groups.get(key);
    if (group) group.push(stage);
    else groups.set(key, [stage]);
  }
  return Array.from(groups.values());
}

export type Change = { id: string; field: string; before: string; after: string };
export function planChanges(detail: WorkflowRequestDetail): Change[] | null {
  const old = detail.previous_proposal;
  const current = detail.proposal;
  if (!old || !Number.isInteger(old.request_revision) || Number(old.request_revision) + 1 !== Number(detail.result.revision)
      || !Array.isArray(record(old.stage_graph).nodes) || !Array.isArray(record(current.stage_graph).nodes)) return null;
  const before = new Map(planStages(detail, old).map(stage => [stage.id, stage]));
  const after = new Map(planStages(detail).map(stage => [stage.id, stage]));
  const changes: Change[] = [];
  function compare(id: string, field: string, left: unknown, right: unknown) {
    const render = (v: unknown) => v == null ? "" : typeof v === "string" ? v : JSON.stringify(v);
    if (render(left) !== render(right)) changes.push({ id, field, before: render(left), after: render(right) });
  }
  for (const [id, stage] of before) {
    const next = after.get(id);
    if (!next) { compare(id, "stage", id, ""); continue; }
    for (const field of ["roles", "dependencies", "trigger", "topology"] as const) {
      compare(id, field, Array.isArray(stage[field]) ? stage[field].join(", ") : stage[field],
        Array.isArray(next[field]) ? next[field].join(", ") : next[field]);
    }
    for (const name of ["dependency_events", "dependency_failure_events", "input_ports", "output_ports", "gate_profile"]) {
      compare(id, name, stage.node[name], next.node[name]);
    }
  }
  for (const id of after.keys()) if (!before.has(id)) compare(id, "stage", "", id);
  for (const field of ["permissions", "change_mode", "risk_class", "config_diff"]) compare("", field, old[field], current[field]);
  compare("", "delivery_policy", record(old.completion_profile).delivery_policy, record(current.completion_profile).delivery_policy);
  return changes;
}

export function sameWorkflowVersion(reviewed: WorkflowRequestDetail, current: WorkflowRequestDetail) {
  const a = reviewed.result, b = current.result;
  return Boolean(a.request_id && a.request_id === b.request_id && a.revision != null && String(a.revision) === String(b.revision)
    && a.proposal_digest && a.proposal_digest === b.proposal_digest
    && record(a.proposal_ref).ref && record(a.proposal_ref).ref === record(b.proposal_ref).ref
    && (reviewed.prd_review_event_id || "") === (current.prd_review_event_id || "")
    && reviewed.proposal.change_mode === current.proposal.change_mode);
}

export function executionState(detail: WorkflowRequestDetail) {
  const { lifecycle, result, links } = detail;
  const terminal = str(lifecycle.terminal);
  const run = str(record(lifecycle.admission).status);
  const status = str(result.status);
  const phase = str(lifecycle.execution_phase);
  if (run === "running" && !terminal && (phase === "running" || phase === "recovering" ||
      phase === "waiting" || phase === "waiting_human" || phase === "blocked")) return phase;
  if (terminal.endsWith(".failed") || run === "failed" || status === "failed") return "failed";
  if (terminal === "run.goal.blocked") return "blocked";
  if (terminal === "run.abandoned" || terminal.endsWith(".cancelled") || [run, status].includes("cancelled")) return "cancelled";
  if (terminal.endsWith(".completed") || [run, status].includes("completed")) return "completed";
  if ([run, status].includes("paused")) return "paused";
  if ([run, status].includes("blocked")) return "blocked";
  if (run === "running" || status === "running" || lifecycle.run_started) return "running";
  if (lifecycle.runtime_start_failed === true) return "blocked";
  if (lifecycle.submitted || links.run_id || result.run_id || ["requested", "submitted", "approved", "queued"].includes(status)) return "submitted";
  if (["synthesis_queued", "synthesis_running"].includes(status)) return "preparing";
  if (status === "clarifying") return "clarifying";
  if (detail.prd_blocker || detail.proposal.approval_status === "blocked" || ["preparation_failed", "preparation_blocked"].includes(status)) return "blocked";
  return status === "proposed" ? "review" : "unknown";
}
