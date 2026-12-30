import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";
import { studioFixture } from "./workflowStudio.fixture";

test.use({ viewport: { width: 1460, height: 890 }, locale: "en-US" });

async function openStudio(page: Page, mismatch = false, graphReady?: Promise<void>, waitReason?: string) {
  const spy = await installWorkspacePages(page);
  const { project, request, run, loop, graph, records, extra, ending } = studioFixture();
  const result = { request_id: request, kind: "prd", task_id: "ROOT", status: "completed", revision: 1,
    run_id: run, proposal_digest: "dg", objective: "Review workflow", updated_at: ending.ts };
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [result] } }));
  await page.route("**/workflow-requests/" + request, route => route.fulfill({ json: {
    workflow_waits: waitReason ? [{ run_id: run, task_id: "ROOT", owner: "run_manager",
      reason: waitReason, event_id: "evt-wait", next_step: "review_blocker" }] : [],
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
  await openStudio(page, true);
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
  await openStudio(page, false, ready);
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
  await openStudio(page, false, graph, reason);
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
