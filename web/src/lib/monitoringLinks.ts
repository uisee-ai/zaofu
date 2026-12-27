// Navigation hints only. Never turn a user-supplied return URL into a link.
export const loopKeys = ["request", "expected_run", "task", "workflow_node", "workflow_section", "workflow_graph", "replay", "loop_view", "loop_zoom", "loop_filter", "loop_failed", "loop_fold", "loop_side", "loop_plan", "loop_focus", "loop_cycle", "loop_compare","loop_gaps","loop_stages","loop_plan_mode"] as const;
export const traceOriginKeys = [...loopKeys.map(key => "from_" + key), "from_attempt_event"];

export function workflowReturn(project: string, from: URLSearchParams) {
  const next = new URLSearchParams({ project, page: "workflows" });
  if (!from.get("request")) return "?" + next;
  for (const key of ["request", "expected_run", "task"]) {
    const value = from.get(key);
    if (value) next.set(key, value);
  }
  const section = from.get("workflow_section");
  const graph = from.get("workflow_graph");
  const node = from.get("workflow_node");
  if (graph && ["studio","stages","attempts"].includes(graph)) {
    next.set("graph", graph);
    if (node) next.set("node",node);
    if (section === "plan") next.set("section","plan");
  } else if (node || section === "graph") {
    next.set("graph", graph === "modules" || graph === "timeline" ? graph : "workflow");
    if (node) next.set("node", node);
  } else if (section === "activity" || section === "artifacts" || section === "plan") {
    next.set("section", section);
  }
  return "?" + next;
}

export function traceFromLoop(project: string, run: string | undefined, from: URLSearchParams,
  task?: string, replay?: string) {
  const next = new URLSearchParams({ project, page: "traces" });
  if (task) next.set("obs_task", task);
  if (!run) return "?" + next;
  next.set("from_expected_run", run);
  if (replay) next.set("from_replay", replay);
  if (from.get("request") && from.get("expected_run") === run) {
    for (const key of loopKeys) {
      const value = from.get(key);
      if (value && key !== "replay") next.set("from_" + key, value);
    }
  }
  return "?" + next;
}

export function loopReturn(project: string, from: URLSearchParams) {
  if (!from.get("from_expected_run") || from.get("project") !== project) return "";
  const next = new URLSearchParams({ page: "behavior-loop", project });
  for (const key of loopKeys) {
    const value = from.get("from_" + key);
    if (value) next.set(key, value);
  }
  return "?" + next;
}
