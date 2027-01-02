import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";
import { studioFixture } from "./workflowStudio.fixture";

test.use({ viewport: { width: 1460, height: 890 }, locale: "en-US" });

async function openStudio(page: Page, { mismatch, graphReady, waitReason, provider, tracePair, root = "ROOT", fixture = studioFixture() }: {
  root?: string; mismatch?: boolean; tracePair?: boolean; graphReady?: Promise<void>; waitReason?: string; provider?: boolean; fixture?: ReturnType<typeof studioFixture>;
} = {}) {
  const spy = await installWorkspacePages(page);
  const { project, request, run, loop, graph, records, extra, ending } = fixture;
  const result = { request_id: request, kind: "prd", task_id: root, status: "completed", revision: 1,
    run_id: run, proposal_digest: "dg", objective: "Review workflow", updated_at: ending.ts };
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [result] } }));
  await page.route("**/workflow-requests/" + request, route => route.fulfill({ json: {
    workflow_waits: [
      ...(provider ? [{ run_id: run, request_id: request, task_id: "A", owner: "provider", reason: "network_error",
        event_id: "evt-group", next_step: "provider_recheck", provider: { backend: "codex", kind: "network",
          code: "network_error", reset_at: "", auto_retry: false, members: ["A", "B"].map(id => ({
            instance_id: "worker-" + id, task_id: id, operation_id: "op-" + id, event_id: "evt-" + id,
            state: "waiting", can_verify: false, can_recheck: true,
          })) } }] : []),
      ...(waitReason ? [{ run_id: run, task_id: "ROOT", owner: "run_manager",
        reason: waitReason, event_id: "evt-wait", next_step: "review_blocker" }] : []),
    ],
    result, proposal: { stage_graph: { nodes: [{ id: "verify" }] } }, links: { run_id: run },
    operation: {}, artifacts: {}, requirement: { objective: result.objective },
    lifecycle: { submitted: true, terminal: "run.completed", activity: [] },
  } }));
  if (mismatch) graph.scope.run_id = "foreign";
  await page.route("**/workflow-requests/" + request + "/graph?*", async route => {
    await graphReady;
    await route.fulfill({ json: graph });
  });
  await page.route("**/loop-view", route => route.fulfill({ json: loop }));
  await page.route("**/events?type=*", route => route.fulfill({ json: {
    items: route.request().url().includes("task_map") ? [extra] : [ending], next_cursor: null,
  } }));
  await page.route("**/events/evt-*", route => route.fulfill({ json: {
    event: records.find(e => route.request().url().endsWith("/" + e.id)),
  } }));
  if (tracePair) await page.route("**/traces/run-42/spans?*", route => route.fulfill({ json: {
      trace_id: "run-42", has_more: false, items: [{ trace_id: "run-42", kind: "task.attempt", task_id: "C-R1",
        span_id: "try1", source_event_ids: ["evt-11", "evt-15"], status: "failed" }],
    } }));
  await page.goto("/?project=" + project + "&page=workflows&request=" + request + "&expected_run=" + run);
  return spy;
}

test("selection links the canvas, matrix, attempts, evidence and accepted plans", async ({ page }) => {
  const { errors, writes } = await openStudio(page);
  const ui = (id: string) => page.getByTestId("studio-" + id);
  await expect(ui("canvas").locator(".react-flow__edge-path")).toHaveCount(4);
  await expect(ui("inspector")).toContainText("Work C-R1");
  await ui("dependencies").click();
  await expect(ui("dependencies")).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("z");
  await expect(ui("canvas").locator(".ws-node")).toHaveCount(3);
  await page.keyboard.press("z");
  await ui("stages").click();
  await ui("matrix").locator('[data-task="C-R1"][data-stage=verify]').click();
  await expect(ui("log")).toHaveAttribute("aria-pressed", "true");
  await expect(ui("inspector")).toContainText("verify-lane");
  await ui("attempts").click();
  await ui("timeline").locator(".ws-bars button").click();
  await expect(ui("inspector").locator("a").first()).toHaveAttribute("href", /replay=attempt-seq%3A15/);
  await expect(ui("inspector")).not.toContainText("integration-lane");
  await expect(ui("inspector").locator("a").last()).toHaveAttribute("href", /from_attempt_event=evt-15/);
  await ui("source").click();
  await ui("inspector").locator(".ws-proof").first().click();
  await expect(page.getByRole("dialog")).toContainText("task.attempt.failed");
  await page.keyboard.press("Escape");
  await page.getByTestId("workflow-plan-plan").click();
  await expect(ui("compare").locator(".ws-versions button")).toHaveCount(3);
  await ui("compare").locator('[data-task="B"]').click();
  await expect(ui("inspector")).toContainText("updated contract");
  await ui("compare").locator("select").last().selectOption("1");
  await expect(ui("inspector")).not.toContainText("updated contract");
  await page.getByTestId("workflow-plan-graph").click();
  await expect(ui("attempts")).toHaveAttribute("aria-pressed", "true");
  await expect(page).toHaveURL(/node=task%3AB/);
  await page.keyboard.press("i");
  await expect(ui("inspector")).toHaveCount(0);
  await page.setViewportSize({ width: 400, height: 800 });
  await ui("studio").click();
  await expect(ui("canvas")).toHaveAttribute("data-folded", "true");
  await expect(ui("canvas").locator(".react-flow__edge-path")).toHaveCount(4);
  await ui("stages").click();
  await ui("matrix").locator("tbody tr").first().getByRole("button").first().click();
  await expect(ui("inspector")).toContainText("Work A");
  await page.keyboard.press("Escape");
  await expect(ui("inspector")).toHaveCount(0);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("reject a graph from a different run before displaying any evidence", async ({ page }) => {
  await openStudio(page, { mismatch: true });
  await expect(page.locator(".ws-message")).toContainText(/Cannot verify|无法核对/);
  await expect(page.getByTestId("studio-inspector")).toHaveCount(0);
});

test("the Trace viewer resolves a Loop terminal event only within the linked run and task", async ({ page }) => {
  const { errors } = await installWorkspacePages(page);
  const spans = ["default", "match"].map((id, i) => ({
    trace_id: "run-42", span_id: id, parent_span_id: null, kind: "task.attempt", name: id, task_id: "C-R1",
    status: "completed", started_at: "2026-12-26T00:00:00Z", ended_at: "2026-12-26T00:01:00Z",
    duration_seconds: 60, source: "events", truth_class: "paired_lifecycle", degraded: false, source_event_ids: ["evt-" + i],
  }));
  await page.route("**/traces?*", route => route.fulfill({ json: { items: [], has_more: false, empty: true } }));
  await page.route("**/traces/run-42?*", route => route.fulfill({ json: { trace_id: "run-42", timeline: [], actors: [], tasks: [], empty: true } }));
  await page.route("**/traces/run-42/spans?*", route => route.fulfill({ json: {
    trace_id: "run-42", items: spans, has_more: false, span_count: 2, diagnostics: [], empty: false, coverage: {},
  } }));
  const link = "/?project=ui-review&page=traces&trace_id=run-42&from_expected_run=run-42&from_attempt_event=evt-1&from_task=";
  await page.goto(link + "C-R1");
  await expect(page).toHaveURL(/span_id=match/);
  await page.goto(link + "other");
  await expect(page.getByTestId("unresolved-span")).toBeVisible();
  await expect(page).not.toHaveURL(/span_id=/);
  expect(errors).toEqual([]);
});

test("each fixed canvas card receives pointer clicks and reopens the inspector", async ({ page }) => {
  const { errors, writes } = await openStudio(page);
  const canvas = page.getByTestId("studio-canvas");
  const inspector = page.getByTestId("studio-inspector");
  await expect(canvas.locator(".ws-node button")).toHaveCount(4);
  for (const id of ["A", "B", "C", "C-R1"]) {
    const card = canvas.locator('button[data-task="' + id + '"]');
    await card.click({ timeout: 3500 });
    await expect(card).toHaveAttribute("aria-pressed", "true");
    await expect(inspector.getByRole("heading")).toHaveText("Work " + id);
    expect(new URL(page.url()).searchParams.get("node")).toBe("task:" + id);
    const wire = canvas.locator('.react-flow__edge[data-id="A:B:false"] path');
    await expect(wire).toHaveCSS("opacity", id === "A" || id === "B" ? "1" : "0.52");
    await expect.poll(() => wire.evaluate((path: SVGPathElement) => {
      const card = document.querySelector('[data-task="A"]')!.closest(".ws-node")!.getBoundingClientRect();
      const start = path.getPointAtLength(0).matrixTransform(path.getScreenCTM()!);
      return Math.hypot(start.x - card.right, start.y - card.top - card.height / 2);
    })).toBeLessThan(1);
  }
  await page.setViewportSize({ width: 390, height: 810 });
  await expect(canvas).toHaveAttribute("data-folded", "true");
  await expect(inspector).toHaveCount(0);
  await canvas.locator('button[data-task="B"] strong').click();
  await expect(inspector.getByRole("heading")).toHaveText("Work B");
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("a pending graph leaves the proposal readable and does not replace it on arrival", async ({ page }) => {
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  await openStudio(page, { graphReady: ready });
  await page.getByTestId("workflow-plan-plan").click();
  const proposal = page.getByTestId("workflow-execution-plan");
  await expect(proposal).toBeVisible();
  await expect(page.getByTestId("studio-inspector")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 600 });
  const progress = page.getByText("Loading comparison and coverage…");
  await expect(progress).toBeVisible();
  expect(await progress.evaluate(el => parseFloat(getComputedStyle(el).fontSize))).toBeGreaterThan(0);
  const details = proposal.locator(".wf-plan-delta");
  const summary = details.locator("summary");
  await summary.click();
  await expect(details).toHaveJSProperty("open", true);
  await expect(summary).toBeFocused();
  const scroll = page.locator(".ws-scroll");
  const position = await scroll.evaluate(element => {
    element.scrollTop = 75;
    return element.scrollTop;
  });
  expect(position).toBeGreaterThan(0);
  release();
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await expect(proposal).toBeVisible();
  await expect(details).toHaveJSProperty("open", true);
  await expect(summary).toBeFocused();
  await expect(scroll).toHaveJSProperty("scrollTop", position);
  await expect(progress).toHaveCount(0);
  await expect(page.locator(".ws-metrics")).toContainText("4 tasks");
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 640 });
    expect(await page.locator(".ws-head, .ws-metrics, .ws-head nav, .ws-control").evaluateAll(nodes =>
      nodes.every(el => el.scrollWidth <= el.clientWidth + 1))).toBe(true);
  }
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByTestId("studio-compare")).toBeVisible();
});

test("a long blocker leaves the plan visible and keeps its full explanation accessible", async ({ page }) => {
  const reason = "The acceptance check is waiting for its reviewer. ".repeat(25);
  await page.setViewportSize({ width: 390, height: 844 });
  let release!: () => void;
  const graph = new Promise<void>(resolve => { release = resolve; });
  await openStudio(page, { graphReady: graph, waitReason: reason });
  await page.getByTestId("workflow-plan-plan").click();
  const notice = page.getByTestId("workflow-waits");
  const toggle = notice.locator("summary");
  await expect(toggle).toContainText("Workflow blockers");
  expect((await notice.boundingBox())!.height).toBeLessThan(130);
  await expect(page.getByTestId("workflow-execution-plan")).toBeInViewport();
  release();
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(notice.locator("article p").first()).toHaveText(reason);
  await expect(notice.getByText("evt-wait")).toBeVisible();
  await toggle.click();
  await expect(notice.locator("article")).toBeHidden();
});

for (const mixed of [false, true]) {
  test(`folded provider waits preserve worker-specific rechecks, mixed=${mixed}`, async ({ page }) => {
    const calls: unknown[] = [];
    await openStudio(page, { provider: true, waitReason: mixed ? "Review the evidence" : undefined });
    await page.route("**/actions/provider-recheck", route => {
      calls.push(route.request().postDataJSON().payload);
      return route.fulfill({ json: { ok: true } });
    });
    await page.getByTestId("workflow-plan-plan").click();
    const notice = page.getByTestId("workflow-waits");
    const summary = notice.locator("summary");
    await expect(summary).toContainText(mixed ? "Workflow blockers" : "Worker status");
    await expect(summary).toContainText("codex · Connection interrupted");
    await expect(notice.locator("article").first()).toBeHidden();
    await summary.click();
    if (mixed) await expect(notice).toContainText("Review the evidence");
    const workers = notice.locator(".wf-provider-worker");
    await expect(workers).toHaveCount(2);
    await workers.last().getByRole("button", { name: "Recheck" }).click();
    await expect(workers.last().getByRole("status")).toContainText("Recheck requested");
    await expect(workers.last().getByRole("button")).toHaveCount(0);
    await expect(workers.first().getByRole("button")).toBeEnabled();
    expect(calls).toEqual([{ run_id: "run-42", event_id: "evt-B" }]);
  });
}

test("the inspector distinguishes current status from history and keeps dependency links scoped on mobile", async ({ page }) => {
  const { errors, writes } = await openStudio(page);
  const inspector = page.getByTestId("studio-inspector");
  await expect(inspector.locator(".ws-state")).toHaveText("done");
  await expect(inspector.locator(".ws-failure-history")).toContainText("Past failures · 1");
  await inspector.locator(".ws-failure-history .ws-ref").click();
  await expect(page.getByRole("dialog")).toContainText("task.attempt.failed");
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 320, height: 700 });
  await expect(inspector).toHaveCount(0);
  await page.keyboard.press("i");
  await expect(inspector.getByRole("heading")).toHaveText("Work C-R1");
  await inspector.getByRole("group", { name: "Upstream" }).getByRole("button", { name: /Work A$/ }).click();
  await expect(inspector.getByRole("heading")).toHaveText("Work A");
  await expect(inspector.locator(".ws-failure-history")).toHaveCount(0);
  await expect(page).toHaveURL(url => url.searchParams.get("node") === "task:A");
  await inspector.getByRole("group", { name: "Downstream" }).getByRole("button", { name: /Work C-R1$/ }).click();
  await expect(inspector.getByRole("heading")).toHaveText("Work C-R1");
  await expect(inspector.locator("footer a").first()).toHaveAttribute("href", /[?&]task=C-R1(&|$)/);
  expect(await inspector.locator(":scope > .ws-inside").evaluate(el =>
    el.scrollWidth <= el.clientWidth && el.clientHeight > 0)).toBe(true);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("graph search centers the selected result, then navigation follows failures and revisions", async ({ page }) => {
  const { errors, writes } = await openStudio(page);
  const canvas = page.getByTestId("studio-canvas");
  await expect(canvas.locator(".ws-node")).toHaveCount(4);
  const mini = canvas.getByTitle("Minimap");
  await expect(canvas.locator(".react-flow__minimap")).toHaveCount(0);
  await mini.click();
  await expect(canvas.locator(".react-flow__minimap")).toBeVisible();
  await mini.click();
  await page.keyboard.press("/");
  const input = canvas.getByRole("textbox");
  await input.fill("missing");
  await expect(canvas.getByRole("status")).toHaveText("No matching tasks");
  await input.fill("Work");
  await input.press("ArrowDown");
  await input.press("Enter");
  await expect(page).toHaveURL(/node=task%3AB/);
  await expect(canvas.locator(".ws-zoom")).toContainText("100%");
  await expect.poll(() => canvas.evaluate(el => {
    const card = el.querySelector(".ws-node[data-active=true]")!.getBoundingClientRect();
    const view = el.getBoundingClientRect();
    return Math.abs(card.x + card.width / 2 - view.x - view.width / 2);
  })).toBeLessThan(2);
  await canvas.getByTitle("Filter", { exact: true }).click();
  await canvas.getByRole("button", { name: /With failures/ }).click();
  await expect(canvas.locator(".ws-results")).toContainText("1 / 1");
  await expect.poll(() => canvas.evaluate(el => {
    const view = el.querySelector(".react-flow")!.getBoundingClientRect();
    const card = el.querySelector(".ws-node[data-active=true]")!.getBoundingClientRect();
    return Math.round(card.y + card.height / 2 - view.y - view.height / 2);
  })).toBe(0);
  await expect(canvas.locator(".ws-zoom")).toContainText("100%");
  await expect(canvas.locator(".ws-node[data-active=true]")).toContainText("C-R1");
  await canvas.getByTitle("Filter", { exact: true }).click();
  await canvas.getByRole("button", { name: /Revised tasks/ }).click();
  await expect(canvas.locator(".ws-results")).toContainText("1 / 2");
  await canvas.getByTitle("Next match").click();
  await expect(canvas.locator(".ws-results")).toContainText("2 / 2");
  await canvas.getByTitle("Clear filter").click();
  await expect(canvas.locator(".ws-node[data-dim=true]")).toHaveCount(0);
  await page.keyboard.press("0");
  await expect(canvas.locator(".react-flow__edge-path")).toHaveCount(4);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("a folded diagram leaves its viewport clear of the controls and keeps task titles visible", async ({ page }) => {
  const { errors, writes } = await openStudio(page);
  const canvas = page.getByTestId("studio-canvas");
  await expect(canvas.locator(".ws-node")).toHaveCount(4);
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 800 });
    await expect(canvas).toHaveAttribute("data-folded", "true");
    await expect(canvas.locator(".ws-node[data-active=true] strong")).toBeVisible();
    await expect.poll(() => canvas.evaluate(el => {
      const rect = (selector: string) => el.closest(".ws-pane")!.querySelector(selector)!.getBoundingClientRect();
      const view = rect(".react-flow"), card = rect(".ws-node[data-active=true]");
      return card.top >= view.top && card.bottom <= view.bottom &&
        card.left >= 0 && card.right <= innerWidth && rect(".ws-control .ws-seg").right <= rect(".ws-tools").left &&
        rect(".ws-tools").bottom <= view.top && rect(".ws-zoom").top >= view.bottom;
    })).toBe(true);
  }
  await canvas.getByTitle("Filter", { exact: true }).click();
  await canvas.getByRole("button", { name: /Revised tasks/ }).click();
  for (const title of ["Previous match", "Next match", "Clear filter"]) {
    await expect(canvas.getByTitle(title).locator("svg")).toBeVisible();
  }
  await canvas.getByTitle("Next match").click();
  await expect(canvas.locator(".ws-results")).toContainText("2 / 2");
  await page.keyboard.press("/");
  await canvas.getByRole("textbox").fill("Work B");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("studio-inspector")).toHaveCount(0);
  await expect(canvas.locator(".ws-node[data-active=true] strong")).toHaveText("Work B");
  await canvas.locator("button[data-task=B]").click();
  await expect(page.getByTestId("studio-inspector").getByRole("heading")).toHaveText("Work B");
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("without Loop evidence the graph reads all span pages for the expected run", async ({ page }) => {
  await openStudio(page);
  await expect(page.locator(".ws-failure-history")).toBeVisible();
  const cursors: string[] = [];
  await page.route("**/loop-view", route => route.fulfill({ json: null }));
  await page.route("**/traces/run-42/spans?*", route => {
    const params = new URL(route.request().url()).searchParams;
    const cursor = params.get("cursor") ?? "";
    cursors.push(cursor);
    expect(params.get("limit")).toBe("100");
    return route.fulfill({ json: {
      trace_id: "run-42", has_more: !cursor, next_cursor: cursor ? null : "next",
      items: cursor ? [{ trace_id: "run-42", kind: "task.attempt", task_id: "C-R1",
        span_id: "try1", source_event_ids: ["evt-11", "evt-15"], status: "failed" }] : [],
    } });
  });
  await page.reload();
  await expect(page.locator(".ws-failure-history")).toContainText("Past failures · 1");
  expect(cursors).toEqual(["", "next"]);
});

function projectedStudio() {
  const fixture = studioFixture();
  const { graph, run, extra, ending } = fixture;
  graph.versions[1].event_id = extra.id;
  graph.timeline = [...graph.timeline, extra].sort((a, b) => a.seq - b.seq).map(e => {
    if (e.type.startsWith("task.attempt.")) {
      return { ...e, attempt_id: "try1", workflow_run_id: run, attempt_start_id: e.id === ending.id ? "evt-11" : undefined,
        causation_id: e.id === ending.id ? ending.causation_id : null };
    }
    return { ...e, plan: e.payload };
  });
  graph.timeline.unshift({ ...graph.timeline[0], type: "task.attempt.started", task_id: "ROOT",
    seq: 0, id: "open-root", attempt_id: "parent", workflow_run_id: run });
  return fixture;
}

test("an open child attempt is pending until its terminal arrives", async ({ page }) => {
  const fixture = projectedStudio();
  const { graph, ending } = fixture;
  const child = graph.nodes.find(n => n.id === "task:C-R1")!;
  const timeline = graph.timeline;
  graph.timeline = timeline.filter(e => e.id !== ending.id);
  child.status = "in_progress";
  await openStudio(page, { fixture });
  const retry = page.getByTitle("Incomplete data, retry");
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await expect(page.getByText("Loading evidence")).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  await expect(page.locator(".ws-failure-history")).toHaveCount(0);

  // An actual terminal task status takes precedence over the display status.
  child.data.actual = { status: "done" };
  await page.reload();
  await expect(retry).toBeVisible();
  graph.timeline = timeline;
  await retry.click();
  await expect(page.locator(".ws-failure-history")).toContainText("Past failures · 1");
  await expect(retry).toHaveCount(0);
});

test("a terminal parent missing its own end cannot borrow a child's completion", async ({ page }) => {
  const fixture = projectedStudio();
  fixture.graph.nodes.push({ id: "task:ROOT", label: "Parent", kind: "task", status: "done", views: [], data: {} });
  await openStudio(page, { fixture });
  await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
});

test("a new open child attempt does not excuse an older missing terminal", async ({ page }) => {
  const fixture = projectedStudio();
  const { graph, ending } = fixture;
  const first = graph.timeline.find(e => e.id === "evt-11")!;
  graph.timeline = graph.timeline.filter(e => e.id !== ending.id);
  graph.timeline.push({ ...first, seq: 19, id: "retry", attempt_id: "try2" });
  graph.nodes.find(n => n.id === "task:C-R1")!.status = "in_progress";
  await openStudio(page, { fixture });
  await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
});

test("a scoped graph supplies attempts and plan changes without global reads until proof is opened", async ({ page }) => {
  const reads: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (/\/(loop-view|events|traces)(\/|$)/.test(path)) reads.push(path);
  });
  const { errors } = await openStudio(page, { fixture: projectedStudio() });
  const inspector = page.getByTestId("studio-inspector");
  await expect(inspector.locator(".ws-failure-history")).toContainText("Past failures · 1");
  await page.getByTestId("workflow-plan-plan").click();
  const compare = page.getByTestId("studio-compare");
  await expect(compare.locator(".ws-versions button")).toHaveCount(3);
  await compare.locator('[data-task="B"]').click();
  await expect(inspector).toContainText("updated contract");
  await page.getByTestId("workflow-plan-graph").click();
  await page.locator('.ws-node [data-task="C-R1"]').click();
  expect(reads).toEqual([]);
  await inspector.locator(".ws-failure-history .ws-ref").click();
  await expect(page.getByRole("dialog")).toContainText("task.attempt.failed");
  expect(reads).toEqual(["/api/projects/ui-review/events/evt-15"]);
  expect(errors).toEqual([]);
});

test("a legacy root cannot turn a reconciled shadow expiry into a past failure", async ({ page }) => {
  const fixture = projectedStudio();
  const { graph } = fixture;
  delete graph.timeline[0].attempt_id;
  const expiry = graph.timeline.find(e => e.id === "evt-15")!;
  delete expiry.attempt_start_id;
  expiry.attempt_reconciled_by = "settled";
  graph.timeline.push({ ...graph.timeline.find(e => e.id === "evt-13")!, id: "admission", seq: 19 },
    { ...expiry, id: "settled", seq: 20, causation_id: "admission", type: "task.attempt.succeeded",
      attempt_start_id: "evt-11", attempt_reconciled_by: undefined });
  graph.scope.head_seq = graph.scope.source_seq = 20;
  const trace = page.waitForResponse(r => r.url().includes("/traces/run-42/spans"));
  await openStudio(page, { fixture, tracePair: true });
  await trace;
  await page.locator('.ws-node [data-task="C-R1"]').click();
  await expect(page.getByText("Loading evidence")).toHaveCount(0);
  await expect(page.locator(".ws-failure-history")).toHaveCount(0);
  await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
});

for (const mode of ["settled", "missing", "wrong"]) {
  test(`shadow lease expiry waits for its exact kernel receipt: ${mode}`, async ({ page }) => {
    const fixture = projectedStudio();
    const timeline = fixture.graph.timeline;
    const expiry = timeline.find(e => e.id === "evt-15")!;
    delete expiry.attempt_start_id;
    expiry.attempt_reconciled_by = "settled";
    if (mode !== "missing") {
      timeline.push({ ...timeline.find(e => e.id === "evt-13")!, id: "admission", seq: 19 },
        { ...expiry, id: mode === "settled" ? "settled" : "other", seq: 20, causation_id: "admission",
          type: "task.attempt.succeeded", attempt_start_id: "evt-11", attempt_reconciled_by: undefined });
      fixture.graph.scope.head_seq = fixture.graph.scope.source_seq = 20;
    }
    const reads: string[] = [];
    page.on("request", request => {
      const path = new URL(request.url()).pathname;
      if (/\/(loop-view|events|traces)(\/|$)/.test(path)) reads.push(path);
    });
    const { errors } = await openStudio(page, { fixture });
    await page.locator('.ws-node [data-task="C-R1"]').click();
    const inspector = page.getByTestId("studio-inspector");
    if (mode === "settled") {
      await expect(inspector.locator("a").last()).toHaveAttribute("href", /from_attempt_event=settled/);
      await expect(page.getByTitle("Incomplete data, retry")).toHaveCount(0);
    } else {
      await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
    }
    await expect(page.locator(".ws-failure-history")).toHaveCount(0);
    expect(reads).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test("a late conflicting terminal cannot hide a successful redispatch or reappear via Loop", async ({ page }) => {
  const fixture = projectedStudio();
  const timeline = fixture.graph.timeline;
  const first = timeline.find(e => e.id === "evt-11")!;
  const last = timeline.find(e => e.id === "evt-15")!;
  timeline.push({ ...first, id: "retry", seq: 12, attempt_id: "retry" },
    { ...last, id: "success", seq: 14, attempt_id: "retry", type: "task.attempt.succeeded", attempt_start_id: "retry" });
  timeline.sort((a, b) => a.seq - b.seq);
  first.attempt_conflict = last.attempt_conflict = true;
  delete last.attempt_start_id;
  await openStudio(page, { fixture });
  await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
  await expect(page.locator(".ws-failure-history")).toHaveCount(0);
  await page.locator('.ws-node [data-task="C-R1"]').click();
  await expect(page.getByTestId("studio-log")).toContainText("1");
  await expect(page.getByTestId("studio-inspector").locator("a").last()).toHaveAttribute("href", /from_attempt_event=success/);
});

for (const mode of ["foreign", "conflict", "legacy"]) {
  test(`independent trace checks ${mode} attempt evidence without trusting Loop`, async ({ page }) => {
    const fixture = projectedStudio();
    const last = fixture.graph.timeline.find(e => e.id === "evt-15")!;
    delete last.attempt_start_id;
    if (mode === "foreign") last.workflow_run_id = "other";
    if (mode === "conflict") {
      last.attempt_conflict = true;
      delete fixture.graph.timeline.find(e => e.id === "evt-11")!.attempt_id;
    }
    const trace = page.waitForRequest("**/traces/run-42/spans?*");
    await openStudio(page, { fixture, tracePair: true });
    await trace;
    if (mode === "legacy") {
      await expect(page.locator(".ws-failure-history")).toContainText("Past failures · 1");
    } else {
      await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
      await expect(page.locator(".ws-failure-history")).toHaveCount(0);
    }
  });
}

test("a Loop 503 does not hold up the canvas or admit evidence from another trace", async ({ page }) => {
  await openStudio(page);
  await expect(page.locator(".ws-failure-history")).toBeVisible();
  await page.route("**/loop-view", route => route.fulfill({
    status: 503, headers: { "Retry-After": "30" }, json: { status: "unavailable" },
  }));
  await page.route("**/traces/run-42/spans?*", route => route.fulfill({ json: {
    trace_id: "other", has_more: false,
    items: [{ trace_id: "run-42", kind: "task.attempt", task_id: "C-R1",
      span_id: "try1", source_event_ids: ["evt-11", "evt-15"], status: "failed" }],
  } }));
  await page.reload();
  await expect(page.getByTestId("studio-canvas").locator(".ws-node")).toHaveCount(4);
  await expect(page.getByTitle("Incomplete data, retry")).toBeVisible();
  await expect(page.locator(".ws-failure-history")).toHaveCount(0);
});

for (const foreign of [false, true]) {
  test(`list navigation ${foreign ? "rejects a foreign task snapshot" : "keeps selection when the ledger catches up"}`, async ({ page }) => {
    const { errors, writes } = await installWorkspacePages(page);
    const { project, run, request, graph } = studioFixture();
    let finish!: () => void;
    const pending = new Promise<void>(resolve => { finish = resolve; });
    const row = { request_id: request, kind: "prd", task_id: "ROOT", status: "running", revision: 1,
      run_id: run, proposal_digest: "dg", objective: "Review workflow", updated_at: "2026-12-25T09:00:00Z" };
    await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [row] } }));
    const path = "**/workflow-requests/" + request;
    const reviews: string[] = [];
    page.on("request", r => {
      if (new URL(r.url()).pathname.endsWith("/workflow-delivery-review")) reviews.push(r.url());
    });
    await page.route(path, async route => {
      await pending;
      await route.fulfill({ json: { result: row, proposal: {}, links: { run_id: run }, operation: {}, artifacts: {},
        requirement: { objective: row.objective }, lifecycle: { submitted: true, activity: [] } } });
    });
    await page.route(path + "/graph/tasks", route => route.fulfill({ json: {
      ...row, project_id: project, run_id: foreign ? "unrelated" : run, schema_version: "workflow-task-canvas.v1",
      root_task_id: "ROOT", tasks: ["A", "B"].map(id => ({ id, title: "Live " + id, status: "pending",
        blocked_by: id === "A" ? [] : ["A"], supersedes_task_ids: [] })),
    } }));
    let reads = 0;
    await page.route(path + "/graph?*", route => {
      reads++;
      expect(new URL(route.request().url()).searchParams.get("view")).toBe("studio");
      return route.fulfill({ json: { ...graph, timeline: [], versions: [] } });
    });
    await page.goto("/?project=" + project + "&page=workflows");
    const canvas = page.getByTestId("studio-canvas");
    const response = page.waitForResponse(r => r.url().endsWith("/graph/tasks"));
    await page.locator(".wfi-link").first().click();
    await response;
    if (!foreign) {
      await expect(canvas.locator(".ws-node")).toHaveCount(2);
      await expect(page.getByTestId("workflow-plan-plan")).toBeDisabled();
      await expect(page.getByTestId("workflow-studio")).toHaveCount(0);
      await canvas.locator('[data-task="B"]').click();
      await expect(page.getByTestId("studio-inspector")).toContainText("Live B");
    } else {
      await expect(canvas).toHaveCount(0);
    }
    expect(reviews).toEqual([]);
    finish();
    await expect(page.getByTestId("workflow-studio")).toBeVisible();
    await expect(canvas.locator(".ws-node")).toHaveCount(4);
    if (!foreign) await expect(canvas.locator(".ws-node[data-active=true]")).toContainText("Work B");
    await expect(page.getByTestId("workflow-plan-plan")).toBeEnabled();
    expect(reads).toBe(1);
    expect(errors).toEqual([]);
    expect(writes).toEqual([]);
  });
}

test("parallel parent reviews need distinct running operations in the same run", async ({ page }) => {
  const fixture = projectedStudio();
  const { graph, run } = fixture;
  const parent = { id: "task:ROOT", label: "Parent", kind: "task", status: "todo", views: [], data: {} };
  graph.nodes.push(parent);
  const start = graph.timeline.shift()!;
  for (const lane of ["a", "b", "c"]) {
    graph.nodes.push({
      id: "operation:" + lane, kind: "operation", label: lane, status: "running", views: [],
      data: { workflow_run_id: run, task_id: "ROOT", started_event_id: "op-" + lane },
    });
    graph.timeline.push({
      ...start, seq: ++graph.scope.source_seq, id: "start-" + lane,
      attempt_id: "attempt-" + lane, running_operation_start_id: "op-" + lane,
    });
  }
  graph.scope.head_seq = graph.scope.source_seq;
  await openStudio(page, { fixture });
  const retry = page.getByTitle("Incomplete data, retry");
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await expect(page.getByText("Loading evidence")).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  const last = graph.timeline.at(-1)!;
  parent.status = "running";
  delete last.running_operation_start_id;
  await page.reload();
  await expect(retry).toBeVisible();
  last.running_operation_start_id = "op-a";
  await page.reload();
  await expect(retry).toBeVisible();
  last.running_operation_start_id = "op-c";
  graph.nodes.at(-1)!.data.workflow_run_id = "other";
  await page.reload();
  await expect(retry).toBeVisible();
  graph.nodes.at(-1)!.data.workflow_run_id = run;
  parent.status = "done";
  await page.reload();
  await expect(retry).toBeVisible();
});

test("a lone planning root needs live proof for a todo task", async ({ page }) => {
  const fixture = projectedStudio();
  const { graph, run } = fixture;
  const root = { id: "task:ROOT", label: "Plan", kind: "task", status: "todo", views: [], data: {} };
  const op = { id: "operation:plan", kind: "operation", label: "Planner", status: "running", views: [],
    data: { workflow_run_id: run, task_id: "ROOT", started_event_id: "op-plan" } };
  graph.nodes = [root, op];
  graph.versions = [];
  graph.timeline = [graph.timeline[0]];
  const first = graph.timeline[0];
  first.running_operation_start_id = "op-plan";
  await openStudio(page, { fixture });
  const retry = page.getByTitle("Incomplete data, retry");
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await expect(page.getByText("Loading evidence")).toHaveCount(0);
  await expect(retry).toHaveCount(0);
  op.data.workflow_run_id = "foreign";
  await page.reload();
  await expect(retry).toBeVisible();
  op.data.workflow_run_id = run;
  op.status = "settled";
  await page.reload();
  await expect(retry).toBeVisible();
  op.status = "running";
  delete first.running_operation_start_id;
  await page.reload();
  await expect(retry).toBeVisible();
});

for (const terminal of ["superseded", "deadlettered"]) {
  test("a matched attempt closes on " + terminal, async ({ page }) => {
    const fixture = projectedStudio();
    fixture.graph.timeline.find(e => e.id === fixture.ending.id)!.type = "task.attempt." + terminal;
    await openStudio(page, { fixture });
    await page.locator('.ws-node [data-task="C-R1"]').click();
    await expect(page.locator(".ws-dots i")).toHaveAttribute("title", terminal);
    await expect(page.locator(".ws-failure-history")).toHaveCount(terminal === "deadlettered" ? 1 : 0);
    await expect(page.getByTitle("Incomplete data, retry")).toHaveCount(0);
  });
}

test("a kernel invocation identifies a missing request root only for a bound live review", async ({ page }, info) => {
  const fixture = projectedStudio();
  const { graph, run } = fixture;
  const attempt = graph.timeline.shift()!;
  const invoke = { id: "invoke", type: "workflow.invoke.accepted", seq: 19, task_id: "ROOT",
    origin: "kernel", ts: attempt.ts, payload: {} };
  attempt.seq = graph.scope.head_seq = graph.scope.source_seq = 20;
  attempt.running_operation_start_id = "op-review";
  graph.timeline.push(invoke, attempt);
  const op = { id: "operation:review", kind: "operation", status: "running", label: "Review", views: [],
    data: { workflow_run_id: run, task_id: "ROOT", started_event_id: "op-review" } };
  graph.nodes.push(op);
  const { writes } = await openStudio(page, { fixture, root: "" });
  const retry = page.getByTitle("Incomplete data, retry");
  await expect(page.getByTestId("workflow-studio")).toBeVisible();
  await expect(page.getByText("Loading evidence")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("live-review.png") });
  await expect(retry).toHaveCount(0);

  op.data.workflow_run_id = "other";
  await page.reload();
  await expect(retry).toBeVisible();
  op.data.workflow_run_id = run;
  delete attempt.running_operation_start_id;
  await page.reload();
  await expect(retry).toBeVisible();
  attempt.running_operation_start_id = "op-review";
  invoke.origin = "external";
  await page.reload();
  await expect(retry).toBeVisible();
  invoke.origin = "kernel";
  graph.timeline.push({ ...invoke, id: "conflicting", task_id: "B" });
  await page.reload();
  await expect(retry).toBeVisible();
  expect(writes).toEqual([]);
});

test("a live Issue graph entering execution rechecks a waiting header without manual refresh", async ({ page }, info) => {
  const { request, run, project, graph } = studioFixture();
  const { writes } = await installWorkspacePages(page);
  const result = { request_id: request, kind: "issue", task_id: "ROOT", status: "running", revision: 1,
    run_id: run, proposal_digest: "dg", objective: "Follow up SLA-15" };
  graph.scope.activity = { phase: "running", active_operation_ids: ["verify"], blocked_operation_ids: [], recovery_case_ids: [] };
  let executing = false;
  let detailReads = 0;
  let publish!: () => void;
  const pending = new Promise<void>(resolve => { publish = resolve; });
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [result] } }));
  await page.route("**/workflow-requests/" + request, route => route.fulfill({ json: {
    result, proposal: {}, links: { run_id: run }, operation: {}, artifacts: {}, requirement: { objective: result.objective },
    lifecycle: { submitted: true, admission: { status: "running" }, execution_phase: executing ? "running" : "waiting" },
  } }));
  await page.route("**/workflow-requests/" + request + "/graph?*", async route => { await pending; await route.fulfill({ json: graph }); });
  await page.goto("/?project=" + project + "&page=workflows&request=" + request + "&expected_run=" + run);
  await expect(page.locator(".ws-heading [data-phase]")).toHaveText("Waiting for execution");
  page.on("request", req => {
    if (req.url().endsWith("/workflow-requests/" + request)) detailReads++;
  });
  executing = true;
  publish();
  await expect(page.getByTestId("studio-canvas")).toBeVisible();
  await expect(page.locator(".ws-heading [data-phase]")).toHaveText("Running", { timeout: 2500 });
  expect(detailReads).toBe(1);
  expect(writes).toEqual([]);
  await page.screenshot({ path: info.outputPath("issue-live-phase.png") });
});
