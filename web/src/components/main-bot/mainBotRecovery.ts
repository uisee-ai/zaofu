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
  verdict?: string; files?: string[]; gaps?: string[]; source_event_id?: string; attempt_id?: string;
}

export interface Recovery {
  project_id: string; thread_id: string; pending: Decision[]; workers: Worker[];
  runs: Array<{ run_id: string; status: string; request_id: string; request_revision: number }>;
  requirements: Array<{ task_id: string; title: string; status: string; blocked: string;
    commit?: string; files: string[]; event_id?: string }>;
  reviews: Array<{ checkout_id: string; branch: string; head: string; workspace_tree: string;
    additions: number; deletions: number; paths: string[]; file_count: number; unavailable?: boolean;
    checks: Array<{ path: string; status: string; stale: boolean; artifact_ref: string; id: string }> }>;
  ci: Array<{ head: string; checkout_id: string; repository: string; run_id: string;
    check: string; step: string; stale: boolean; status: string; evidence_ref: string }>;
}

export const decisionChange = "zf:main-bot-decision";

export function deliverySummary(view: Recovery, t: (message: string) => string) {
  const lines = (...values: unknown[]) => values.filter(Boolean).join(" · ");
  const nothing = t("No evidence");
  const done = view.requirements.filter(row => row.status === "done").length;
  const pending = view.pending.filter(row => row.thread_id === view.thread_id);
  const risk = new Set<string>();
  if (!view.requirements.length) risk.add(t("No linked task contract"));
  if (done < view.requirements.length) risk.add(t("Open requirements"));
  if (!view.reviews.length || view.reviews.some(row => row.unavailable)) risk.add(t("Worktree not verified"));
  if (view.reviews.some(row => row.file_count > 0)) risk.add(t("Uncommitted changes"));
  if (!view.reviews.length || view.reviews.some(row => !row.checks.length ||
    row.checks.some(c => c.stale || c.status !== "passed" || !c.artifact_ref))) {
    risk.add(t("Independent checks missing, outdated or failing"));
  }
  if (!view.ci.length) risk.add(t("No linked CI"));
  if (view.ci.some(row => row.stale || row.status !== "passed" || !row.evidence_ref)) {
    risk.add(t("CI is incomplete, outdated or failing"));
  }
  const unresolved = [
    ...view.workers.flatMap(row => (row.gaps || []).map(gap => lines(row.task_id, gap, row.event_id))),
    ...pending.map(row => lines(row.question, "v" + row.revision, row.id)),
    ...view.requirements.filter(row => row.blocked).map(row => lines(row.task_id, row.blocked)),
    ...view.workers.filter(row => row.failed && !row.retry?.event_id)
      .map(row => lines(row.task_id, row.stage, row.reason || row.verdict || row.status, row.event_id)),
  ];
  if (unresolved.length) risk.add(t("Open decisions or failures"));
  const sections: [string, string[]][] = [
    [t("Requirements"), view.requirements.length ? [
      lines(done + "/" + view.requirements.length, t("Tasks marked done")),
      ...view.requirements.map(row => lines(row.task_id, row.title, row.status, row.event_id)),
    ] : [nothing]],
    [t("Code changes"), [
      ...view.workers.filter(row => row.stage === "impl" && (row.files?.length || row.commit))
        .map(row => lines(row.task_id, row.commit, row.files?.join(", "), row.evidence_ref)),
      ...view.requirements.filter(row => row.commit || row.files.length)
        .map(row => lines(row.task_id, row.commit, row.files.join(", "))),
      ...view.reviews.map(row => row.unavailable ? lines(row.checkout_id, t("Unavailable")) :
        lines(row.branch || row.checkout_id, row.head, row.workspace_tree,
          row.file_count + " " + t("Files"), "+" + row.additions + " −" + row.deletions, row.paths.join(", "))),
    ]],
    [t("Independent checks"), view.reviews.flatMap(row => row.checks.map(check =>
      lines(row.checkout_id, check.path, check.status, check.stale && t("Outdated"), check.artifact_ref || check.id)))],
    [t("Workflow verification"), view.workers.filter(row => row.stage === "verify")
      .map(row => lines(row.task_id, row.status, row.verdict, row.commit, row.evidence_ref || row.source_event_id))],
    ["CI", view.ci.length ? view.ci.map(row => lines(row.repository, row.head, row.checkout_id, row.run_id,
      row.check, row.step, row.status, row.stale && t("Outdated"), row.evidence_ref)) : [t("No linked CI")]],
    [t("Open issues"), unresolved.length ? unresolved : [t("None reported")]],
    [t("Release risks"), [...risk, t("Manual acceptance required")]],
  ];
  return sections.map(([title, rows]) => ({ title, rows: rows.length ? rows : [nothing] }));
}
