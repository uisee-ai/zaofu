import type { WorkflowWait } from "../../api/types";

export interface Decision {
  id: string; thread_id: string; turn_id: string; revision: number; digest: string;
  kind: string; question: string; scope: string; created_at: string;
}

export interface Retry {
  operation_id: string; run_id: string; version: string; next_stage: "verify" | "impl";
  next_operation_generation: number; event_id?: string; status: "preview" | "requested" | "already_requested";
}

export interface Worker {
  operation_id: string; run_id: string; role: string; task_id: string; stage: string; generation?: number;
  status: string; reason: string; failed: boolean; blocked?: string; retry?: Retry; input_hash?: string;
  commit: string; cost_usd: number | null; event_id: string; evidence_ref?: string;
  verdict?: string; files?: string[]; gaps?: string[]; source_event_id?: string; attempt_id?: string; result_schema?: string;
}

export interface Recovery {
  project_id: string; thread_id: string; pending: Decision[]; workers: Worker[];
  runs: Array<{
    activity?: { owner_waits?: WorkflowWait[] };
    delivery_review?: { event_id: string; summary: string; action: "approve_delivery" | "confirm_delivery" };
    run_id: string; status: string; request_id: string; request_revision: number;
  }>;
  requirements: Array<{ task_id: string; title: string; status: string; blocked: string;
    commit?: string; files: string[]; event_id?: string; run_id?: string; contract_ref?: string; contract_revision?: string }>;
  reviews: Array<{ checkout_id: string; branch: string; head: string; workspace_tree: string;
    additions: number; deletions: number; paths: string[]; file_count: number; unavailable?: boolean;
    checks: Array<{ path: string; status: string; stale: boolean; artifact_ref: string; id: string }> }>;
  ci: Array<{ head: string; checkout_id: string; repository: string; run_id: string;
    check: string; step: string; stale: boolean; status: string; evidence_ref: string }>;
}

export const decisionChange = "zf:main-bot-decision";

function deliveryPhase(row: Worker) {
  // Older recovery responses exposed the admitted result's canonical ref only.
  const schema = row.result_schema ??
    row.evidence_ref?.match(/^artifacts\/call-results\/control\/([^/]+)\/[a-f0-9]{64}\.json$/)?.[1];
  if (row.stage === "fanout_writer_child" && schema === "implementation-result.v1") return "impl";
  if (row.stage === "fanout_reader_child") {
    if (schema === "verification-result.v1") return "verify";
    if (schema === "goal-closure-result.v1") return "judge";
  }
  return row.stage;
}

type CiCheck = Recovery["ci"][number];

function deliveryCi(view: Recovery) {
  const heads = new Map(view.reviews.map(row => [row.checkout_id, row.unavailable ? "" : row.head]));
  const key = (row: CiCheck) => JSON.stringify([row.checkout_id, row.repository, row.check, row.step]);
  const current: CiCheck[] = [];
  const previous: CiCheck[] = [];
  for (const row of view.ci) {
    if (!row.stale && row.head && heads.get(row.checkout_id) === row.head) current.push(row);
    else previous.push(row);
  }
  // A passing run cannot clear another failed or pending result on the same HEAD.
  const present = new Set(current.map(key));
  const missing = new Map(previous.filter(row => heads.has(row.checkout_id) && !present.has(key(row)))
    .map(row => [key(row), row]));
  const covered = new Set(current.map(row => row.checkout_id));
  const uncovered = [...heads.keys()].filter(id => !covered.has(id));
  return { current, previous, missing, uncovered };
}

export function deliverySummary(view: Recovery, t: (message: string) => string) {
  const lines = (...values: unknown[]) => values.filter(Boolean).join(" · ");
  const nothing = t("No evidence");
  const done = view.requirements.filter(row => row.status === "done").length;
  const pending = view.pending.filter(row => row.thread_id === view.thread_id);
  const risk = new Set<string>();
  const taskKey = (row: { run_id?: string; task_id: string }) => JSON.stringify([row.run_id, row.task_id]);
  const contracts = new Set(view.requirements.map(taskKey));
  const missingContracts = view.workers.filter(row => row.stage === "fanout_writer_child" && !contracts.has(taskKey(row)));
  if (!contracts.size) risk.add(t("No linked task contract"));
  else for (const row of missingContracts) risk.add(lines(row.run_id, row.task_id, t("No linked task contract")));
  if (done < view.requirements.length) risk.add(t("Open requirements"));
  if (!view.reviews.length || view.reviews.some(row => row.unavailable)) risk.add(t("Worktree not verified"));
  if (view.reviews.some(row => row.file_count > 0)) risk.add(t("Uncommitted changes"));
  if (!view.reviews.length || view.reviews.some(row => !row.checks.length ||
    row.checks.some(c => c.stale || c.status !== "passed" || !c.artifact_ref))) {
    risk.add(t("Independent checks missing, outdated or failing"));
  }
  if (!view.ci.length) risk.add(t("No linked CI"));
  const { current, previous, missing, uncovered } = deliveryCi(view);
  if (view.ci.length && (!current.length || missing.size || uncovered.length ||
    current.some(row => row.status !== "passed" || !row.evidence_ref))) {
    risk.add(t("CI is incomplete, outdated or failing"));
  }
  const ciLine = (row: CiCheck) => lines(row.repository, row.head, row.checkout_id, row.run_id,
    row.check, row.step, row.status, row.evidence_ref);
  const workflowRows = (stage: string) => view.workers.filter(row => deliveryPhase(row) === stage)
    .map(row => lines(row.run_id, row.task_id, row.role, row.status, row.verdict, row.commit,
      row.evidence_ref || row.source_event_id));
  const unresolved = [
    ...view.workers.flatMap(row => (row.gaps || []).map(gap => lines(row.task_id, gap, row.event_id))),
    ...pending.map(row => lines(row.question, "v" + row.revision, row.id)),
    ...view.runs.flatMap(run => run.delivery_review
      ? [lines(t("Delivery review"), run.request_id, run.delivery_review.summary, run.delivery_review.event_id)] : []),
    ...view.requirements.filter(row => row.blocked).map(row => lines(row.task_id, row.blocked)),
    ...view.workers.filter(row => row.failed && !row.retry?.event_id)
      .map(row => lines(row.task_id, row.stage, row.reason || row.verdict || row.status, row.event_id)),
  ];
  if (unresolved.length) risk.add(t("Open decisions or failures"));
  const sections: [string, string[]][] = [
    [t("Requirements"), view.requirements.length ? [
      lines(done + "/" + view.requirements.length, t("Tasks marked done")),
      ...view.requirements.map(row => lines(row.run_id, row.task_id, row.title, row.status, row.contract_revision,
        row.contract_ref, row.event_id)),
    ] : [nothing]],
    [t("Code changes"), [
      ...view.workers.filter(row => deliveryPhase(row) === "impl" && (row.files?.length || row.commit))
        .map(row => lines(row.run_id, row.task_id, row.role, row.commit, row.files?.join(", "), row.evidence_ref)),
      ...view.requirements.filter(row => row.commit || row.files.length)
        .map(row => lines(row.run_id, row.task_id, row.commit, row.files.join(", "))),
      ...view.reviews.map(row => row.unavailable ? lines(row.checkout_id, t("Unavailable")) :
        lines(row.branch || row.checkout_id, row.head, row.workspace_tree,
          row.file_count + " " + t("Files"), "+" + row.additions + " −" + row.deletions, row.paths.join(", "))),
    ]],
    [t("Independent checks"), view.reviews.flatMap(row => row.checks.map(check =>
      lines(row.checkout_id, check.path, check.status, check.stale && t("Outdated"), check.artifact_ref || check.id)))],
    [t("Workflow verification"), workflowRows("verify")],
    [t("Workflow judgment"), workflowRows("judge")],
    ["CI", view.ci.length ? [
      ...current.map(ciLine),
      ...uncovered.map(id => lines(id, t("No current CI result"))),
      ...[...missing.values()].map(row => lines(row.checkout_id, row.repository, row.check, row.step,
        t("Missing CI check on this revision"))),
    ] : [t("No linked CI")]],
  ];
  if (previous.length) {
    sections.push([t("Previous CI checks"), previous.map(row => lines(ciLine(row), t("Outdated")))]);
  }
  sections.push(
    [t("Open issues"), unresolved.length ? unresolved : [t("None reported")]],
    [t("Release risks"), [...risk, t("Manual acceptance required")]],
  );
  return sections.map(([title, rows]) => ({ title, rows: rows.length ? rows : [nothing] }));
}
