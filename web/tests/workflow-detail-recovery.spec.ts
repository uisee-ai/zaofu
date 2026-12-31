import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";
import { studioFixture } from "./workflowStudio.fixture";

function hold() {
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  return { wait, release };
}

async function setup(page: Page, delay: "detail" | "graph") {
  await page.clock.install();
  const { errors, writes } = await installWorkspacePages(page);
  const { project, run, request, graph } = studioFixture();
  const row = { request_id: request, kind: "prd", task_id: "ROOT", status: "running", revision: 1,
    run_id: run, proposal_digest: "dg", objective: "Review workflow", updated_at: "2026-12-25T09:00:00Z" };
  const first = hold(), next = hold();
  const calls = { detail: 0, graph: 0, review: 0 };
  const path = "**/workflow-requests/" + request;
  const other = { ...row, request_id: "request-next", run_id: "run-next", objective: "Second workflow" };
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items: [row, other] } }));
  await page.route("**/workflow-requests/request-next", route => route.fulfill({ json: { result: other,
    links: { run_id: other.run_id }, lifecycle: { submitted: true, activity: [] }, requirement: { objective: other.objective },
    proposal: {}, operation: {}, artifacts: {} } }));
  await page.route("**/workflow-requests/request-next/graph?*", route => route.fulfill({ json: {
    ...graph, timeline: [], versions: [], scope: { ...graph.scope, request_id: other.request_id, run_id: other.run_id },
  } }));
  await page.route(path, async route => {
    const n = ++calls.detail;
    if (delay === "detail") await (n === 1 ? first.wait : next.wait);
    await route.fulfill({ json: { result: row, links: { run_id: n === 1 && delay === "detail" ? "obsolete" : run },
      operation: {}, artifacts: {}, proposal: {}, requirement: { objective: row.objective },
      lifecycle: { submitted: true, activity: [] } } });
  });
  await page.route(path + "/graph/tasks", route => route.fulfill({ json: {
    ...row, project_id: project, schema_version: "workflow-task-canvas.v1", root_task_id: "ROOT",
    tasks: ["A", "B"].map(id => ({ id, title: "Preview " + id, status: "pending", blocked_by: [], supersedes_task_ids: [] })),
  } }));
  await page.route(path + "/graph?*", async route => {
    calls.graph++;
    if (delay === "graph") await first.wait;
    await route.fulfill({ json: { ...graph, timeline: [], versions: [] } });
  });
  page.on("request", r => { if (new URL(r.url()).pathname.endsWith("/workflow-delivery-review")) calls.review++; });
  await page.goto("/?project=" + project + "&page=workflows");
  await page.locator(`.wfi-link[href*="${request}"]`).click();
  const cards = page.getByTestId("studio-canvas").locator(".ws-node");
  await expect(cards).toHaveCount(2);
  await expect.poll(() => calls.graph).toBe(1);
  await expect.poll(() => calls.detail).toBe(1);
  return { cards, first, next, calls, errors, writes };
}

test("a hung detail expires the preview and one retry recovers without accepting the late run", async ({ page }) => {
  const { cards, first, next, calls, errors, writes } = await setup(page, "detail");
  await expect(page.getByTestId("workflow-plan-plan")).toBeDisabled();
  await page.clock.fastForward(9_000);
  await expect.poll(() => calls.detail).toBe(2);
  await expect(page.getByRole("alert")).toContainText("timed out");
  await expect(cards).toHaveCount(0);
  expect(calls.review).toBe(0);
  await page.clock.fastForward(9_000);
  expect(calls.detail).toBe(2);
  next.release();
  await expect(cards).toHaveCount(4);
  await expect(page.getByTestId("workflow-plan-plan")).toBeEnabled();
  first.release();
  await page.clock.runFor(250);
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(cards).toHaveCount(4);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("a slow graph cannot keep an old task preview visible after detail is available", async ({ page }) => {
  const { first, cards, errors, writes } = await setup(page, "graph");
  await expect(page.getByTestId("workflow-plan-plan")).toBeEnabled();
  await page.clock.fastForward(9_000);
  await expect(cards).toHaveCount(0);
  await expect(page.getByText(/snapshot expired/i)).toBeVisible();
  first.release();
  await expect(cards).toHaveCount(4);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("changing workflows cancels the previous deadline and prevents a retry for the old run", async ({ page }) => {
  const { first, cards, calls, errors, writes } = await setup(page, "detail");
  await page.locator(".ws-head select").selectOption("request-next");
  await expect(cards).toHaveCount(4);
  first.release();
  await page.clock.fastForward(10_000);
  await expect(page.locator(".ws-head select")).toHaveValue("request-next");
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(calls.detail).toBe(1);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});
