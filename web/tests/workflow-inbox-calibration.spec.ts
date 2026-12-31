import { expect, test } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";

test.use({ locale: "en-US" });
test.describe.configure({ timeout: 90_000 });

test("Inbox filters remain visible and selectable on desktop and narrow screens", async ({ page }) => {
  const { writes, errors } = await installWorkspacePages(page);
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/?project=ui-review&page=inbox");
    const filters = page.getByLabel("Inbox display view");
    const names = ["Needs action", "Resolved"];
    for (const name of names) {
      const button = filters.getByRole("button", { name, exact: true });
      await expect(button).toBeVisible();
      const fits = await button.evaluate(el => {
        const bounds = el.getBoundingClientRect(), parent = el.parentElement!.getBoundingClientRect();
        return bounds.left >= parent.left && bounds.right <= parent.right && bounds.top >= parent.top && bounds.bottom <= parent.bottom;
      });
      expect(fits, `${name} at ${width}px`).toBe(true);
      await button.click();
      await expect(button).toHaveAttribute("aria-pressed", "true");
    }
    const row = await filters.locator("button, select").evaluateAll(elements => elements.map(el => el.getBoundingClientRect().top));
    expect(Math.max(...row) - Math.min(...row)).toBeLessThan(8);
    await expect(page.getByLabel("More inbox views")).toHaveCount(0);
    await page.getByRole("button", { name: "Search inbox", exact: true }).click();
    await expect(page.getByLabel("Inbox kind").locator("option")).toHaveText(["All types", "Plan Ready", "Approval"]);
    await page.getByRole("checkbox", { name: "Unread", exact: true }).check();
    await expect(page.getByRole("checkbox", { name: "Unread", exact: true })).toBeChecked();
    await expect(page.getByRole("button", { name: "Mark all read" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  expect(writes).toEqual([]); expect(errors).toEqual([]);
});

test("Workflow keeps provider, status, readable mobile nodes and an explicit full-graph fit", async ({ page }) => {
  const { writes, errors } = await installWorkspacePages(page);
  const views = ["lifecycle", "modules", "workflow", "trace", "delivery", "timeline"];
  const nodes = Array.from({ length: 40 }, (_, index) => ({
    id: `node-${index}`, kind: "operation", label: `Review task ${index}`,
    status: index === 20 ? "running" : "pending", views,
    data: { agent_binding: { backend: "claude-code", source: "provider_usage" } },
  }));
  await page.route("**/workflow-requests/REQ-UI/graph*", route => route.fulfill({ json: {
    scope: { request_id: "REQ-UI", revision: 1, run_id: "", head_seq: 1, source_seq: 1, proposal_digest: "fixture", historical: false },
    nodes, edges: [], diagnostics: [], capabilities: {}, plans: [{ plan_id: "fixture-plan", status: "pending", markdown: "# Review fixture", artifacts: [], actions: {}, action_payload: {} }], versions: [], timeline: [], analysis: { intervals: [], critical_path: { status: "unknown", node_ids: [], duration_ms: null, method: "" } },
  } }));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/?project=ui-review&page=workflows&graph=workflow");
  const canvas = page.getByTestId("workflow-graph-canvas");
  await expect(canvas).toBeVisible({ timeout: 30_000 });
  await expect(page.getByLabel("Select workflow")).toHaveCount(0);
  await expect(page.locator(".workflow-proposal-toolbar")).not.toContainText("Align the workspace");
  await expect(page.locator(".sdlc-plans")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Workflow PRD Plan Preview" })).toHaveCount(0);
  await expect(page.getByText("Plan is ready. Review it before implementation continues.")).toHaveCount(0);
  const card = canvas.locator(".sdlc-card").first();
  await expect(card).toContainText("claude-code");
  await expect(card).toContainText("pending");
  await expect(card).toHaveCSS("border-top-width", "1px");
  await expect(card.locator("strong")).toHaveCSS("font-size", "13.5px");
  await expect(card.locator("strong")).toHaveCSS("font-family", /Geist Variable/);
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await expect(card).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => (await canvas.locator(".react-flow__node").first().boundingBox())?.width || 0).toBeGreaterThan(160);
  await page.getByRole("button", { name: /fit view/i }).click();
  await expect.poll(() => canvas.locator(".react-flow__node").count()).toBe(40);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(writes).toEqual([]); expect(errors).toEqual([]);
});

test("Inbox separates a blocked final review from historical approvals", async ({ page }, info) => {
  const { writes, errors } = await installWorkspacePages(page);
  const item = {id:"plan:second", plan_id:"second", kind:"plan_approval", status:"approved",
    title:"Plan Ready", summary:"Review browser scope", created_ts:"2026-12-31T12:01:22Z",
    resolved_ts:"2026-12-31T12:03:24Z", resolved_event_id:"decision2", actions:[]};
  await page.route("**/operator/inbox*", route => route.fulfill({json:{
    schema_version:"operator-inbox.v3", summary:{total:1, pending:0, workflow_waits:1, unread:0},
    items:[item], pending:[], workflow_waits:[{
      event_id:"wait", run_id:"r1", request_id:"w1", task_id:"T1", owner:"run_manager",
      reason:"Check both browser measurements", next_step:"inspect_evidence",
    }],
  }}));
  await page.goto("/?project=ui-review&page=inbox");
  const hold = page.getByTestId("workflow-waits");
  await expect(hold).toContainText("Check both browser measurements");
  await expect(hold.getByRole("link")).toHaveAttribute("href", /request=w1&expected_run=r1/);
  await page.screenshot({path:info.outputPath("inbox-wait.png")});
  await page.getByRole("button", { name: "Resolved", exact: true }).click();
  const detail = page.getByTestId("approval-card");
  await expect(detail).toContainText("decision2");
  await expect(detail).not.toContainText("Plan Ready");
  await expect(detail.getByRole("button", { name:"Approve", exact:true })).toHaveCount(0);
  await page.screenshot({path:info.outputPath("inbox-receipt.png")});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
