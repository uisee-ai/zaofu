import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";
import { studioFixture } from "./workflowStudio.fixture";

test.use({ viewport: { width: 1460, height: 890 }, locale: "en-US" });

async function openStudio(page: Page, mismatch = false) {
  const spy = await installWorkspacePages(page);
  const { project, request, run, loop, graph, records, extra, ending } = studioFixture();
  const result = { request_id: request, kind: "prd", task_id: "ROOT", status: "completed", revision: 1,
    run_id: run, proposal_digest: "dg", objective: "Review workflow", updated_at: ending.ts };
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [result] } }));
  await page.route("**/workflow-requests/" + request, route => route.fulfill({ json: {
    result, proposal: { stage_graph: { nodes: [{ id: "verify" }] } }, links: { run_id: run },
    operation: {}, artifacts: {}, requirement: { objective: result.objective },
    lifecycle: { submitted: true, terminal: "run.completed", activity: [] },
  } }));
  if (mismatch) graph.scope.run_id = "foreign";
  await page.route("**/workflow-requests/" + request + "/graph?*", route => route.fulfill({ json: graph }));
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
