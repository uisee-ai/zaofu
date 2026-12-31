import {
  canBootstrapScopedPageBeforeWorkspace,
  projectionPageQuery,
  workFeatureHref,
  workItemParent,
  projectionSelectionForPage,
  resolvePageCompatibility,
} from "../src/app/pageCompatibility.js";

function assert(condition: unknown, message: string): void {
  if (!condition) throw new Error(message);
}

function resolve(query: string) {
  return resolvePageCompatibility(new URLSearchParams(query));
}

for (const legacy of ["agents", "roles"]) {
  const resolved = resolve("project=alpha&page=" + legacy);
  assert(resolved.changed && resolved.page === "project", "Monitor aliases should load Overview");
  assert(resolved.params.get("overview") === "agents" && resolved.params.get("project") === "alpha",
    "Legacy monitor links retain the selected project and tab");
  assert(!resolve(resolved.params.toString()).changed, "Canonical links are stable");
  assert(!projectionPageQuery(resolved.params, "trace", "T1").params.has("overview"),
    "Leaving Overview clears its tab");
}
assert(!resolve("page=project&overview=unknown").params.has("overview"), "Invalid tabs open the summary");
assert(!resolve("page=board&overview=agents").params.has("overview"), "Other pages cannot select an Overview tab");

function testTraceAliasesBecomeCanonicalBeforeBootstrap(): void {
  for (const query of [
    "project=p1&page=observability",
    "project=p1&page=observability&obs_tab=traces",
    "project=p1&page=workdirs",
    "project=p1&page=skills",
    "project=p1&page=archives",
  ]) {
    const result = resolve(query);
    assert(result.page === "traces", `${query} should resolve to traces`);
    assert(result.params.get("project") === "p1", `${query} should keep project scope`);
    assert(!result.params.has("obs_tab"), `${query} should drop the legacy tab`);
  }

  const selected = resolve("page=observability&obs_tab=traces&obs_trace=trace-old");
  assert(selected.params.get("trace_id") === "trace-old", "legacy trace id should migrate");
  assert(!selected.params.has("obs_trace"), "legacy trace key should be removed");

  const canonicalWins = resolve("page=traces&trace_id=trace-new&obs_trace=trace-old");
  assert(canonicalWins.params.get("trace_id") === "trace-new", "canonical trace id should win");
}

function testGoalCoverageAliasKeepsSelection(): void {
  const result = resolve("project=p1&page=goal-coverage&feature=FEATURE-1");
  assert(result.page === "delivery-graph", "legacy goal coverage should resolve to Delivery Graph");
  assert(result.params.get("project") === "p1", "goal coverage alias should keep project scope");
  assert(result.params.get("feature") === "FEATURE-1", "goal coverage alias should keep feature selection");
}

function testEntityAndEvidenceAliasesKeepTheirContext(): void {
  const cases = [
    ["events", "events"],
    ["runs", "runs"],
    ["fanouts", "fanouts"],
    ["candidates", "candidates"],
  ] as const;
  for (const [tab, page] of cases) {
    const result = resolve(`page=observability&obs_tab=${tab}`);
    assert(result.page === page, `${tab} should resolve to its entity page`);
  }

  const event = resolve("page=observability&obs_tab=events&obs_task=TASK-1");
  assert(event.params.get("task") === "TASK-1", "legacy event task should migrate");
  const run = resolve("page=observability&obs_tab=runs&obs_run_id=run-1");
  assert(run.params.get("run_id") === "run-1", "legacy run id should migrate");
}

function testRetiredDiagnosticsRoutesHaveBoundedFallbacks(): void {
  for (const query of [
    "page=diagnostics",
    "page=observability&obs_tab=raw",
    "page=observability&obs_tab=diagnostics",
  ]) {
    const result = resolve(query);
    assert(result.page === "events", `${query} should resolve to event evidence`);
  }

  for (const query of [
    "page=runtime",
    "page=control-room",
    "page=process",
    "page=observability&obs_tab=runtime_logs",
  ]) {
    const result = resolve(query);
    assert(result.page === "observability", `${query} should preserve Operations compatibility`);
    assert(result.params.get("obs_tab") === "operations", `${query} should select Operations`);
  }
}

function testSupportedCompatibilityTabsRemainReachable(): void {
  for (const tab of ["logs", "operations", "pipeline", "integration", "repair"]) {
    const result = resolve(`page=observability&obs_tab=${tab}`);
    assert(result.page === "observability", `${tab} should remain on the compatibility surface`);
    assert(result.params.get("obs_tab") === tab, `${tab} should remain selected`);
  }

  const invalid = resolve("page=observability&obs_tab=unknown");
  assert(invalid.page === "traces", "unknown observability tabs should fail to Traces");
}

function testProjectionLinksPersistExactlyOneEntityId(): void {
  const cases = [
    ["trace", "traces", "trace_id"],
    ["run", "runs", "run_id"],
    ["fanout", "fanouts", "fanout_id"],
    ["candidate", "candidates", "pdd_id"],
  ] as const;
  for (const [kind, page, key] of cases) {
    const result = projectionPageQuery(
      new URLSearchParams("project=p1&page=events&trace_id=old&run_id=old-run"),
      kind,
      `${kind}-1`,
    );
    assert(result.page === page, `${kind} should select ${page}`);
    assert(result.params.get(key) === `${kind}-1`, `${kind} id should be canonical`);
    assert(result.params.get("project") === "p1", `${kind} should preserve project scope`);
    const entityKeys = ["trace_id", "run_id", "fanout_id", "pdd_id"]
      .filter((item) => result.params.has(item));
    assert(entityKeys.length === 1, `${kind} should leave exactly one entity selection`);
    const selection = projectionSelectionForPage(page, result.params);
    assert(selection?.kind === kind, `${kind} should be readable from its page`);
    assert(selection?.id === `${kind}-1`, `${kind} selection should retain its id`);
  }
}

testTraceAliasesBecomeCanonicalBeforeBootstrap();
testGoalCoverageAliasKeepsSelection();
testEntityAndEvidenceAliasesKeepTheirContext();
testRetiredDiagnosticsRoutesHaveBoundedFallbacks();
testSupportedCompatibilityTabsRemainReachable();
testProjectionLinksPersistExactlyOneEntityId();

const empty = resolve("");
assert(canBootstrapScopedPageBeforeWorkspace("board", "project-a"), "a scoped Board must not wait for the workspace picker");
assert(!canBootstrapScopedPageBeforeWorkspace("board", ""), "an unscoped Board must still resolve its project");
assert(!empty.changed, "an empty URL should not be rewritten before board bootstrap");
assert(
  canBootstrapScopedPageBeforeWorkspace("traces", "project-a"),
  "an explicitly scoped Trace route should not wait for workspace discovery",
);
assert(
  !canBootstrapScopedPageBeforeWorkspace("traces", ""),
  "an unscoped Trace route still needs workspace discovery",
);
assert(
  canBootstrapScopedPageBeforeWorkspace("project", "project-a"),
  "an explicitly scoped Project dashboard should start its pulse before workspace discovery",
);
assert(
  canBootstrapScopedPageBeforeWorkspace("runs", "project-a"),
  "scoped observation routes must not wait for workspace discovery",
);

{
  const old = resolve("project=A&page=project&agent=open&agent_thread=qa%3A1&agent_request=evt-1");
  assert(old.page === "chat" && old.changed, "Open the former agent review in Chat");
  assert(old.params.get("project") === "A" && old.params.get("focusThread") === "qa:1"
    && old.params.get("requestEvent") === "evt-1" && old.params.get("rev") === "1",
    "Keep the scoped request without following later revisions");
  assert(!old.params.has("agent") && !old.params.has("agent_request") && !old.params.has("agent_thread")
    && !resolve(old.params.toString()).changed, "Canonical chat links are stable");
  const mixed = resolve("page=project&agent=open&agent_thread=old&agent_request=old-event&focusThread=other");
  assert(mixed.params.get("focusThread") === "other" && !mixed.params.has("requestEvent"),
    "Never mix a legacy event into a different thread");
  const newTarget = resolve("page=project&agent=open&agent_thread=old&agent_request=old-event&focusThread=new&requestEvent=evt-2&rev=3");
  assert(newTarget.params.get("requestEvent") === "evt-2" && newTarget.params.get("rev") === "3",
    "Keep an explicit current target and revision together");
  assert(!resolve("page=project&agent=open&agent_request=evt-1").params.has("requestEvent"),
    "A legacy request without its thread cannot identify the source");
  assert(resolve("page=project&agent_thread=abc").page === "project", "No redirect without an open action");
}

for (const page of ["features", "workflows", "delivery", "delivery-trace", "delivery-graph"] as const) {
  assert(workItemParent(page) === "issues", page + " belongs to Work items");
}
for (const page of ["behavior-loop", "traces", "board"] as const) {
  assert(workItemParent(page) === page, page + " retains its own rail entry");
}
const link = new URLSearchParams(workFeatureHref("demo / 1", "F&2#1"));
assert(link.get("page") === "features" && link.get("work") === "goal:F&2#1" && link.get("project") === "demo / 1",
  "feature links must preserve the exact project and feature identity");
