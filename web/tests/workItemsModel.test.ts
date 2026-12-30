import type { Feature, Task } from "../src/api/types";
import type { RemoteItem } from "../src/components/integrations/workItemTypes";
import {
  deliveryFeatureId,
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
check(deliveryFeatureId(row) === "F", "A feature opens its own delivery");
check(deliveryFeatureId(model.issues.find(r => r.item?.link.feature_id)) === "F", "An adopted issue keeps its feature");
const archived = task("archived", "done", { contract: { feature_id: "F-exact" } });
const localTask = { ...row, type: "task" as const, id: archived.id, goal: undefined, tasks: [archived] };
check(deliveryFeatureId(localTask) === "F-exact", "An archived workflow retains its delivery");
check(!deliveryFeatureId({ ...localTask, id: "unrelated" }), "Never infer an association from the first member");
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
const failedStart = { status: "failed", reason: "Busy", failure_event_id: "busy" } as const;
const pending = { run_id: "current", request_id: "r2", feature_id: "F", accepted: "v2", task_ids: [] };
const failedLink = { ...pending, runtime_start: failedStart };
const startup = workModel(
  [
    issue("failed", { link: failedLink }),
    issue("changed", { link: { ...failedLink, accepted: "older" } }),
    issue("conflict", { link: { ...failedLink, scope_conflict: true } }),
    issue("running", { link: { ...failedLink, task_ids: ["worker"] } }),
  ],
  [goal],
  [bound("worker", "current", "r2")],
);
const failure = startup.issues[0].delivery;
check(failure.signal === "startFailed" && failure.attention && failure.reason === "Busy", "Show startup failure");
check(startup.features[0].delivery.signal === "startFailed", "Surface startup failure on the parent");
check(startup.issues[1].delivery.signal === "changed", "A source change takes precedence over startup recovery");
check(startup.issues[2].delivery.signal === "blocked", "Do not retry an ambiguous task binding");
check(startup.issues[3].delivery.signal === "active", "An active execution supersedes a stale failure");
const starting = workModel([issue("starting", { link: { ...pending, runtime_start: { status: "starting" } } })], [goal], []);
check(starting.features[0].delivery.signal === "starting" && !starting.issues[0].delivery.attention, "Await startup");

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

function executing(id: string, stage: string, request = "req") {
  const t = bound(id, "run", request);
  t.task_card!.execution!.stage = stage;
  return t;
}

for (const stage of ["issue-lanes-verify", "prd-lanes-verify", "prd-lanes-final", "prd-post-verify-discovery"]) {
  check(taskDelivery(executing("writer", stage)).stage === "review", stage + " is a verification stage");
}
for (const stage of ["issue-lanes-impl", "prd-lanes-impl", "prd-lanes-fix"]) {
  check(taskDelivery(executing("writer", stage)).stage === "building", stage + " is implementation work");
}

const planning = issue("planning", { link: { run_id: "run", request_id: "req", task_ids: [], feature_id: "F" } });
for (const stage of ["prd-scan", "prd-plan"]) {
  const scanning = workModel([planning], [goal], [executing("anchor", stage)]);
  for (const result of [...scanning.issues, ...scanning.features]) {
    check(result.delivery.stage === "design" && !result.tasks.length, "Show active planning without counting anchors");
  }
}
for (const unrelated of [executing("anchor", "prd-plan", "other"), executing("unscoped", "prd-lanes-impl")]) {
  const ignored = workModel([planning], [goal], [unrelated]);
  check(
    ignored.issues[0].delivery.signal === "submitted",
    "Respect scope and request when projecting a planning stage",
  );
}

const members = ["a", "b", "c"].map((id) =>
  issue(id, { link: { run_id: "run-" + id, feature_id: goal.id, task_ids: [id + "1", id + "2"] } }),
);
const parallel = workModel(
  members,
  [goal],
  [
    task("a1", "done"),
    task("a2", "done"),
    task("b1", "testing"),
    task("b2", "done"),
    task("c1", "done"),
    task("c2", "in_progress"),
  ],
);
const aggregate = parallel.features[0];
check(aggregate.tasks.length === 6 && aggregate.children.length === 3, "Count every task and issue once");
check(
  aggregate.delivery.stage === "building" && aggregate.delivery.attention,
  "A child awaiting closure needs attention while another child is still building",
);

const pendingClosure = [0, 1, 2].map((verified_count) =>
  issue("pending-" + verified_count, { link: { run_id: "complete", task_ids: ["app", "test"], verified_count } }),
);
const finished = workModel(pendingClosure, [], [task("app", "done"), task("test", "done")]);
check(
  finished.issues[0].delivery.signal === "review" && finished.issues[1].delivery.signal === "review",
  "Partial evidence still needs review",
);
check(
  finished.issues[2].delivery.signal === "verifiedOpen" && finished.issues[2].delivery.attention,
  "Explain why verified tasks stay in Review until the source is closed",
);
console.log("Work item model checks passed");


const localRun = bound("local", "prd-run", "request-prd");
const linkedRun = bound("external", "issue-run", "request-issue");
const archiveRun = bound("archive", "archived-run", "");
const workflowItems = workModel(
  [issue("external-issue", { link: { run_id: "issue-run" } })],
  [{ ...goal, id: "fallback", source: "fallback:workflow" }],
  [localRun, linkedRun, bound("requested", "", "request-new"), task("free", "ready"),
   { ...bound("child", "prd-run", ""), contract: { parent_task_id: "local" } }],
  [archiveRun, { ...localRun, title: "obsolete" }],
);
check(workflowItems.issues.length === 1 && !workflowItems.features.length, "external counts remain scoped");
check(workflowItems.standalone.length === 1 && workflowItems.standalone[0].id === "free", "standalone excludes workflows");
check(workflowItems.workflows.length === 3, "include archived and pending roots once, exclude linked work and children");
check(workflowItems.workflows.some(r => r.id === "local" && r.title !== "obsolete"
  && matchesWork(r, { ...initialFilters, query: "PRD-RUN" })), "active data wins, run is searchable");
check(workflowItems.workflows.some(r => r.id === "requested"
  && matchesWork(r, { ...initialFilters, query: "request-new" })), "search request before launch");

const pendingPlan = workModel([], [], [task("approved", "todo"), localRun, task("stale", "ready")], [], [
  { task_id: "approved", request_id: "prepared", status: "proposed", run_id: "" },
  { task_id: "local", request_id: "conflict", status: "proposed" },
  { task_id: "stale", request_id: "revoked", status: "cancelled" },
  { task_id: "stale", request_id: "previous", status: "proposed" },
]);
check(pendingPlan.workflows.length === 2 && pendingPlan.standalone[0].id === "stale", "ignore superseded requests");
check(pendingPlan.workflows[0].requestId === "prepared" && pendingPlan.workflows[0].delivery.signal === "approve",
  "an approved source task can have a request without a board execution binding");
check(pendingPlan.workflows[1].requestId === "request-prd", "a pending proposal never replaces the pinned run");

{
  const parent = task("P", "backlog", { work_item_kind: "feat", source: "main-bot-proposal" });
  const child = task("I", "backlog", { work_item_kind: "issue", parent_task_id: "P" });
  const ordinary = task("T", "backlog", { title: "[Feat] title alone" });
  const sub = task("S", "backlog", { parent_task_id: "P" });
  const model = workModel([], [], [parent, child, ordinary, sub], [parent]);
  check(model.features.length === 1 && model.features[0].tasks.length === 2, "feature and typed child");
  check(model.issues.length === 1 && model.issues[0].id === "I", "local issue is visible");
  check(deliveryFeatureId(model.issues[0]) === "P" && !model.issues[0].item, "local link without a remote");
  check(model.standalone.length === 1 && model.standalone[0].id === "T", "do not guess from titles or lineage");
  check(matchesWork(model.issues[0], { ...initialFilters, source: "local", query: "P" }), "find parent");
}

{
  const parent = task("P", "in_progress", { work_item_kind: "feat", fanout: { child_id: "judge-prd" } });
  const child = task("I", "in_progress", {
    work_item_kind: "issue", parent_task_id: "P", fanout: { child_id: "orchestrator" },
  });
  const internal = task("W", "in_progress", { fanout: { child_id: "dev-lane-0" } });
  const model = workModel([], [], [child, parent, internal], [parent]);
  check(model.issues.length === 1 && deliveryFeatureId(model.issues[0]) === "P", "active Issue retains its parent");
  check(model.features.length === 1 && model.features[0].tasks.length === 2, "pending Feat retains children");
  check(!model.standalone.length && !model.workflows.length, "internal fanout does not create a row");
}

{
  const anchor = bound("ROOT", "run", "request");
  anchor.status = anchor.task_card!.lifecycle.canonical_status = anchor.task_card!.lifecycle.display_status = "backlog";
  anchor.task_card!.execution = { request_id: "request", workflow_run_id: "run", state: "backlog" };
  anchor.task_card!.owner.actor_id = "";
  anchor.work_item_kind = "feat";
  anchor.workflow_phase = "plan";
  anchor.fanout = { child_id: "orchestrator", workflow_run_id: "run" };
  const request = { request_id: "request", run_id: "run", task_id: "ROOT", status: "running", revision: 4 };
  const project = (items: Record<string, unknown>[]) => workModel([], [], [anchor], [], items).features[0];
  const active = project([request]);
  check(active.delivery.workflow?.revision === 4 && active.delivery.workflow.status === "running", "Show the pinned workflow separately from its backlog anchor");
  check(matchesWork(active, { ...initialFilters, quick: "active" }) && !matchesWork(active, { ...initialFilters, quick: "ready" }),
    "The active filter matches the confirmed workflow");
  for (const rows of [[], [{ ...request, task_id: "other" }], [{ ...request, run_id: "previous" }],
    [{ ...request, request_id: "unrelated" }], [{ ...request, status: "completed" }], [{ ...request, status: "paused" }]]) {
    const row = project(rows);
    check(!matchesWork(row, { ...initialFilters, quick: "active" }), "A historical ID is not evidence of active work");
  }
  const quick = (row: typeof active, value: string) => matchesWork(row, { ...initialFilters, quick: value });
  for (const phase of ["waiting_human", "blocked", "failed", "paused", "waiting"]) {
    const row = project([{ ...request, activity_phase: phase }]);
    check(!quick(row, "ready") && !quick(row, "active"), `A ${phase} run is neither unstarted nor actively executing`);
    check(quick(row, "attention") === ["waiting_human", "blocked", "failed"].includes(phase),
      `The attention filter respects the ${phase} workflow phase`);
  }
  check(quick(project([{ ...request, activity_phase: "recovering" }]), "active"), "Recovery is ongoing work");
  check(quick(project([{ ...request, status: "queued" }]), "ready"), "A queued request has not started");
  check(!quick(project([]), "ready"), "Missing workflow evidence is not proof the run is unstarted");
  anchor.task_card!.execution = { state: "backlog" };
  check(project([]).delivery.signal === "unplanned" && matchesWork(project([]), { ...initialFilters, quick: "ready" }),
    "An unassigned backlog item is not in progress solely because of a planning stage");
}
