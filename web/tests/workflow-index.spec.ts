import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";
import { installWorkspacePages } from "./workspace-pages.fixture";

test.use({ viewport: { width: 1480, height: 940 }, locale: "en-US" });
const project = "/?project=ui-review&page=";
const request = "REQ-308";
const run = "RUN-308";

test("work items list preserves filters and pins evidence to the chosen run", async ({ page }, info) => {
  const { errors, writes } = await installWorkspacePages(page);
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({
    language: "zh-CN", timeZone: "Asia/Tokyo", dateStyle: "iso", hourCycle: "h23",
  })));
  const recent = Date.now();
  const items = [
    ["为工作区增加批量归档和撤销", "running", "prd", "开发", 4, 24810],
    ["修复通知重试后重复发送的问题", "proposed", "issue", "", 0, 0],
    ["工作流执行记录增加按阶段检索", "running", "prd", "验证", 3, 18742],
    ["统一深色模式下的状态颜色", "paused", "refactor", "审查", 2, 9824],
    ["清理工作区初始化时的重复请求", "completed", "issue", "验收", 5, 42185],
    ["导出历史记录时保留筛选条件", "clarifying", "prd", "", 0, 0],
    ["将项目切换改为异步加载", "failed", "refactor", "测试", 2, 6720],
    ["移动端折叠导航栏", "completed", "prd", "验收", 3, 3190],
  ].map(([objective, status, kind, stage, agents, tokens], i) => {
    const end = recent - i * 30000;
    const stamp = new Date(end).toISOString();
    return {
      request_id: "REQ-" + (312 - i), run_id: agents ? "RUN-" + (312 - i) : "", task_id: i ? "ZF-" + (108 - i) : "",
      objective, status, kind, revision: 1, updated_at: stamp,
      observations: agents ? { agents, tokens, started_at: new Date(end - (i + 1) * 173000).toISOString(),
        ended_at: status === "completed" || status === "failed" ? stamp : "",
        last_stage: stage, stages: ["理解", "方案", stage] } : {},
    };
  });
  let detailCalls = 0;
  await page.route("**/workflow-requests?observations=true", route => route.fulfill({ json: { items } }));
  await page.route("**/workflow-requests/" + request, route => {
    detailCalls++;
    return route.fulfill({ json: {
      result: items[4], links: { run_id: run }, proposal: {}, operation: {}, artifacts: {},
      requirement: { objective: items[4].objective, acceptance: ["同一项目只请求一次初始化数据"] },
      lifecycle: { submitted: true, terminal: "run.completed",
        activity: [{ id: "event", type: "run.completed", ts: items[4].updated_at, stage: "验收", task: "ZF-104" }],
        refs: { completion_receipt_ref: { ref: "receipts/308.json" }, plan_package_ref: "plans/308.json" },
        shipped: { final_commit: "e81d997", target_branch: "dev" } },
    } });
  });
  await page.goto(project + "issues");
  await page.locator(".wi-tabs").getByRole("button", { name: /工作流/ }).click();
  const list = page.getByTestId("workflow-index");
  await expect(list.locator(".wfi-row")).toHaveCount(items.length);
  await expect(page.locator(".rail-nav-button.active")).toContainText("工作项");
  await expect(list.locator(".wfi-row").nth(1)).toContainText("—");
  expect(detailCalls).toBe(0);
  await page.screenshot({ path: info.outputPath("list-zh.png") });
  await list.getByRole("button", { name: /待处理/ }).click();
  await expect(list.locator(".wfi-row")).toHaveCount(3);
  await list.getByRole("button", { name: /全部/ }).click();
  await list.getByRole("combobox").selectOption("tokens");
  await expect(list.locator(".wfi-row").first()).toContainText(request);
  await list.getByRole("searchbox").fill(run);
  await expect(list.getByRole("button", { name: /全部\s*1$/ })).toBeVisible();
  await expect(list.locator(".wfi-row")).toHaveCount(1);
  await list.locator(".wfi-link").click();
  await expect(page).toHaveURL(/expected_run=RUN-308/);
  await expect(page.getByTestId("workflow-artifacts")).toContainText("receipts/308.json");
  await expect(page.getByTestId("workflow-artifacts")).toContainText("e81d997");
  await page.screenshot({ path: info.outputPath("detail-zh.png") });
  await page.getByTestId("workflow-plan-activity").click();
  await expect(page.getByTestId("workflow-activity")).toContainText("ZF-104");
  await page.locator(".wfr-back").click();
  await expect(list.getByRole("searchbox")).toHaveValue(run);
  await expect(list.getByRole("combobox")).toHaveValue("tokens");
  await expect(page).not.toHaveURL(/request=|section=|expected_run=/);
  await list.getByRole("searchbox").clear();
  await page.evaluate(() => { document.documentElement.dataset.theme = "dark"; });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await list.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await expect(list.locator(".wfi-link").first()).toBeInViewport();
  await page.screenshot({ path: info.outputPath("mobile-dark.png") });
  await page.goto(project + "workflows&request=" + request + "&expected_run=older");
  await expect(page.getByRole("alert").filter({ hasText: "no longer matches" })).toBeVisible();
  await expect(page.getByTestId("workflow-artifacts")).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("empty or unavailable lists are retryable and never open an unrelated request", async ({ page }) => {
  await installWorkspacePages(page);
  let mode = 0;
  await page.route("**/workflow-requests?observations=true", route => mode === 0
    ? route.fulfill({ status: 503, json: { detail: "unavailable" } })
    : route.fulfill({ json: { items: mode === 1 ? [] : [{ request_id: "NEW", task_id: "different", status: "proposed" }] } }));
  await page.goto(project + "workflows&task=absent");
  const list = page.getByTestId("workflow-index");
  await expect(list.getByRole("alert")).toBeVisible();
  mode++;
  await list.getByRole("button", { name: "Retry" }).click();
  await expect(list.getByText("No workflows")).toBeVisible();
  mode++;
  await list.getByRole("button", { name: "Refresh workflows" }).click();
  await expect(list.getByRole("link", { name: /NEW/ })).toBeVisible();
  await expect(page.getByTestId("workflow-proposal-page")).toHaveCount(0);
  await list.getByRole("button", { name: "Features" }).click();
  await expect(page).toHaveURL(/page=features/);
});

test("a pending request list never counts a completed child as a workflow", async ({ page }) => {
  const execution = { request_id: request, workflow_run_id: run };
  await installUiFixture(page, { snapshot: {
    archive_tasks: [{ id: "child", title: "Archived child", status: "done", task_card: { execution } }],
  } });
  const row = { request_id: request, task_id: "root", run_id: run,
    objective: "Cloud sandbox deployment, approval and recovery for multiple independent environments. ".repeat(4) };
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  let reveal!: () => void;
  const titles = new Promise<void>(resolve => { reveal = resolve; });
  await page.route("**/workflow-titles", async route => {
    await titles;
    await route.fulfill({ json: { derived_state: "pending", items: [{ ...row, status: "completed" }] } });
  });
  await page.route("**/workflow-requests?observations=true", async route => {
    await ready;
    await route.fulfill({ json: { items: [{ ...row, status: "running" }] } });
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(project + "workflows");
  const index = page.getByTestId("workflow-index");
  await expect(index.locator(".wfi-loading")).toBeVisible();
  await expect(index.locator(".wfi-empty")).toHaveCount(0);
  await expect(index.getByText(/Checking current run status/)).toHaveCount(0);
  reveal();
  await expect(index.locator(".wfi-state")).toHaveText(/Checking|核实中/);
  await expect(index.locator(".wfi-loading")).toHaveCount(0);
  await expect(index).not.toContainText("Archived child");
  await expect(index.locator(".wi-quick")).not.toContainText("0");
  release();
  await expect(index.locator(".wfi-state")).toHaveText(/Running|运行中/);
  await expect(index.locator(".wfi-row")).toHaveCount(1);
  await expect(index.getByRole("link", { name: /Cloud sandbox/ })).toBeVisible();
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 800 });
    expect(await index.locator(".wi-quick, .wfi-list, .wfi-row").evaluateAll(nodes =>
      nodes.every(el => el.scrollWidth <= el.clientWidth + 1))).toBe(true);
    await expect(index.getByRole("button", { name: /Completed/ })).toBeInViewport();
    const title = index.locator(".wfi-title strong");
    expect(await title.evaluate(el => el.clientHeight <= 2 * parseFloat(getComputedStyle(el).lineHeight) + 1)).toBe(true);
  }
});
