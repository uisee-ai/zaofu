import type { Feature, Task } from "../src/api/types";
import type { RemoteItem } from "../src/components/integrations/workItemTypes";
import {
  initialFilters,
  matchesWork,
  successful,
  taskDelivery,
  workModel,
  taskOrigins,
} from "../src/components/integrations/workItemsModel.js";

function check(value: unknown, reason: string): asserts value {
  if (!value) throw new Error(reason);
}
function issue(key: string, overrides: Partial<RemoteItem> = {}): RemoteItem {
  return {
    key,
    provider: "github",
    qualified: "org/" + key + "#42",
    title: key,
    binding: "A",
    number: "42",
    remote_id: key,
    digest: "v2",
    revision: "2026-12-16T09:10:00Z",
    observed: 1,
    labels: [],
    state: "open",
    status: "Open",
    kind: "feat",
    parent: "",
    assignee: "",
    source: "org/app",
    identity: "app",
    reason: "type",
    url: "https://example.org/" + key,
    freshness: "current",
    link: {},
    ...overrides,
  };
}
function task(id: string, status: string, extra: Partial<Task> = {}): Task {
  return {
    id,
    title: id,
    status,
    assigned_to: "",
    retry_count: 0,
    blocked_reason: "",
    phase: null,
    created_at: "",
    ...extra,
  };
}
function bound(id: string, run: string, request: string) {
  return task(id, "in_progress", {
    task_card: {
      schema_version: "task-card.v1",
      task_id: id,
      title: id,
      lifecycle: {
        canonical_status: "in_progress",
        display_status: "in_progress",
        effective_terminal: false,
        outcome: "",
        reconciled: false,
        canonical_drift: false,
      },
      owner: { actor_id: "dev", role: "dev" },
      current_stage: "implementation",
      progress: null,
      activity: { kind: "", at: "" },
      attention: { required: false, severity: "none", code: "", label: "", since: "", source_ref: "" },
      execution: {
        workflow_run_id: run,
        request_id: request,
        state: "running",
        active_instances: [{ instance_id: "dev-2" }],
      },
    },
  });
}
const goal: Feature = { id: "F", title: "One goal", status: "active", priority: 2 };
const linked = issue("bug", { kind: "bugfix", labels: ["urgent"], link: { task_id: "done", feature_id: "F" } });
const other = issue("second", {
  provider: "gitlab",
  binding: "B",
  link: { task_id: "cancel", feature_id: "F" },
  state: "closed",
  assignee: "Ari",
});
const model = workModel(
  [linked, other, issue("third")],
  [goal],
  [
    task("cancel", "cancelled"),
    task("local", "ready"),
    task("child", "in_progress", { contract: { parent_task_id: "root" } }),
  ],
  [task("done", "done", { contract: { feature_id: "F" } })],
);
const row = model.features[0];
check(model.issues.length === 3 && model.features.length === 1, "Same number in different trackers, one adopted goal");
check(
  row.children.length === 2 && row.tasks.length === 2,
  "A task linked both directly and via its contract counts once",
);
check(
  row.tasks.filter(successful).length === 1 && row.delivery.stage !== "closed",
  "Cancellation cannot complete an active goal",
);
check(
  model.standalone.length === 1 && model.standalone[0].id === "local",
  "Linked tasks and child executions stay out of standalone work",
);
check(
  model.candidates.length === 1 && model.candidates[0].title === "third",
  "Only unadopted feature requests are candidates",
);
check(matchesWork(row, { ...initialFilters, query: "ORG/SECOND#42", owner: "Ari" }), "Look up a goal by member");
check(
  !matchesWork(row, { ...initialFilters, tag: "urgent", owner: "Ari" }),
  "One member must satisfy all tracker filters",
);
check(
  matchesWork(row, { ...initialFilters, source: "A" }) && row.children.length === 2,
  "Filtering preserves denominators",
);
check(
  !matchesWork(row, { ...initialFilters, source: "B", query: "org/bug#42" }),
  "Do not combine search hits across sources",
);
const items = [
  issue("dirty", { link: { accepted: "v1", run_id: "prior" } }),
  issue("review", { link: { request_id: "r" } }),
  issue("queued", { link: { run_id: "waiting" } }),
  issue("closed", { state: "closed", link: { task_id: "running" } }),
  issue("running", { link: { request_id: "r2", run_id: "current" } }),
  issue("contract"),
  issue("reported", { state: "closed" }),
];
const signals = workModel(
  items,
  [],
  [
    bound("running", "local", "local-request"),
    bound("worker", "current", "r2"),
    bound("other worker", "current", "other"),
    bound("previous", "older", "r2"),
    task("prep", "ready", { contract: { source_key: "contract" } }),
  ],
);
check(
  signals.issues[0].delivery.signal === "changed" && signals.issues[0].delivery.attention,
  "Flag a changed revision",
);
check(signals.issues[1].delivery.signal === "approve", "Prepared requests need approval");
check(signals.issues[2].delivery.signal === "submitted", "A receipt cannot prove an agent is working");
check(signals.issues[3].delivery.stage === "building", "Remote close does not complete local work");
check(
  signals.issues[4].tasks.length === 1 && signals.issues[4].delivery.actor === "dev-2",
  "Reject conflicting runs and requests",
);
check(signals.issues[5].tasks[0].id === "prep", "Map contract source identity");
check(signals.issues[6].delivery.signal === "remoteClosed", "Distinguish remote close from verified local completion");
check(taskDelivery(task("review", "testing")).stage === "review", "Verification is in review");
check(
  taskDelivery(task("arch", "in_progress", { workflow_phase: "design" })).stage === "design",
  "Recognize design work",
);
check(taskDelivery(task("ask", "blocked", { blocked_reason: "Missing scope" })).attention, "A blocker needs attention");
const grouped = workModel(
  [
    issue("parent", { kind: "group", remote_id: "p", partial: true, project: { id: "1", name: "Alpha" } }),
    issue("child", { parent: "p", project: { id: "1", name: "Alpha" } }),
    issue("elsewhere", { parent: "p", binding: "B", project: { id: "1", name: "Beta" } }),
  ],
  [],
  [],
);
check(
  grouped.issues[0].children.length === 1 && grouped.issues[0].children[0].key === "child",
  "Parents are scoped to a source",
);
check(
  grouped.candidates.filter((r) => r.type === "project").length === 2 && grouped.features.length === 0,
  "External projects stay distinct from local goals",
);

const tree = workModel(
  [
    issue("root", { children: ["sub", "sub"], link: { feature_id: goal.id } }),
    issue("sub", { parent: "root", children: ["leaf"], link: { task_ids: ["done"], verified_count: 1 } }),
    issue("leaf", { parent: "sub", children: ["root"], state: "closed", link: { task_ids: ["done", "active"] } }),
    issue("elsewhere", { binding: "other", parent: "root" }),
    issue("owner", { link: { agent_id: "dev-1" } }),
    issue("prior", {
      link: {
        run_id: "prior",
        task_ids: [],
        history: [{ source_revision: "old", run_id: "r", request_id: "r", task_id: "", task_ids: ["archive"] }],
      },
    }),
  ],
  [goal],
  [task("active", "in_progress"), bound("anchor", "prior", "")],
  [task("done", "done")],
);
const root = tree.issues[0];
check(root.children.length === 2 && root.partial && root.tasks.length === 2, "Walk descendants once and stop cycles");
check(
  !root.directTasks?.length && root.tasks.filter(successful).length === 1,
  "Do not turn child progress into parent evidence",
);
check(
  tree.features[0].children.length === 3 && tree.features[0].tasks.length === 2,
  "Carry descendants into goal totals",
);
check(
  tree.issues[4].delivery.signal === "assigned" && matchesWork(tree.issues[4], { ...initialFilters, owner: "dev-1" }),
  "Filter planned agents separately from workers",
);
check(!tree.issues[5].tasks.length, "An authoritative empty scope excludes stale or anchor tasks");
const visible = tree.issues.map((r) => r.item!);
check(taskOrigins(visible, task("archive", "done"))[0]?.key === "prior", "Historical tasks can navigate to the issue");
check(taskOrigins(visible, task("done", "done")).length === 2, "Reverse lookup uses only direct membership");
check(!taskOrigins([], task("done", "done")).length, "Revoked sources are invisible");
console.log("Work item model checks passed");

const afterDelivery = workModel(
  [issue("week", { link: { feature_id: goal.id } })],
  [
    { ...goal, status: "done" },
    { ...goal, id: "run", source: "fallback:task-contract" },
    { ...goal, id: "PRD-REQUEST", source: "fallback:event-feature-ref" },
    { ...goal, id: "candidate", source: "fallback:candidate-ref" },
    { ...goal, id: "fanout", source: "fallback:fanout-ref" },
    { ...goal, id: "trace", source: "fallback:trace-ref" },
  ],
  [],
);
check(
  afterDelivery.features.length === 1 &&
    afterDelivery.features[0].goal?.id === goal.id &&
    afterDelivery.features[0].children[0]?.key === "week" &&
    afterDelivery.features[0].delivery.signal === "done",
  "Keep the adopted feature and its issue without turning runtime traces into product features",
);

const closedByRule = workModel(
  [
    issue("resolved", {
      state: "closed",
      link: { accepted: "v1", run_id: "resolved-run", task_ids: ["fixed"], closure_confirmed: true },
    }),
    issue("changed-after-close", { state: "closed", link: { accepted: "v1", task_ids: ["fixed"] } }),
  ],
  [],
  [task("fixed", "done")],
);
check(closedByRule.issues[0].delivery.signal === "done", "A confirmed closure is not a new requirement");
check(closedByRule.issues[1].delivery.signal === "changed", "Keep unrelated remote changes visible");
