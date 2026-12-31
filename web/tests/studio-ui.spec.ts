import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";
import { installWorkspacePages, pageAgents } from "./workspace-pages.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US", reducedMotion: "reduce" });

const providers = [
  { id: "codex-headless", available: true, commands: ["codex"], protocol: "stdio", resume: true, models: true, usage: true },
  { id: "qoder-headless", available: false, commands: ["qodercli"], protocol: "stdio", resume: false, models: true, usage: false },
];

async function checkWidth(page: Page, selector: string) {
  const overflow = await page.locator(selector).evaluate(el => Math.max(
    el.scrollWidth - el.clientWidth, document.documentElement.scrollWidth - innerWidth,
  ));
  expect(overflow).toBeLessThanOrEqual(1);
}

test("language, time zone and provider detection apply locally and survive refresh", async ({ page }, info) => {
  const { writes, errors } = await installUiFixture(page);
  let installed = false;
  await page.route("**/main-bot/providers", route => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: { providers: providers.map(p => ({ ...p, available: p.available || installed })) } });
  });
  await page.goto("/?project=ui-review&page=settings&settings=language");
  await page.getByLabel("Display language", { exact: true }).selectOption("zh-CN");
  await page.getByLabel("时区", { exact: true }).selectOption("Asia/Tokyo");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  await expect(page.getByLabel("时区", { exact: true })).toHaveValue("Asia/Tokyo");
  await page.screenshot({ path: info.outputPath("settings-language.png") });
  await page.locator(".general-settings-nav").getByText("提供方").click();
  const qoder = page.locator(".studio-providers li").filter({ hasText: "Qoder" });
  await expect(qoder).toContainText("未检测到命令");
  await expect(qoder).toContainText("qodercli");
  await page.screenshot({ path: info.outputPath("settings-providers.png") });
  installed = true;
  await page.getByRole("button", { name: "重新检测" }).click();
  await expect(qoder).toContainText("已检测到命令");
  await page.setViewportSize({ width: 390, height: 844 });
  await checkWidth(page, ".studio-providers");
  await page.locator(".general-settings-nav").getByText("语言", { exact: true }).click();
  await page.getByLabel("显示语言", { exact: true }).selectOption("system");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

test("focus preserves the rail, conversation list and draft, unavailable agents stay disabled", async ({ page }, info) => {
  const { writes, errors } = await installUiFixture(page, { snapshot: {
    runtime: { mode: "live", live: true, actions: { mutation_enabled: true, allowed: [] }, agent_surface: { backends: providers } },
  } });
  let detected = false;
  await page.route("**/main-bot/providers", route => route.fulfill({ json: {
    providers: providers.map(p => ({ ...p, available: detected || p.available })),
  } }));
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "cart",
    counts: {}, threads: [{ thread_id: "cart", title: "更新购物车", bucket: "active" }], child_activities: [], git_hooks: {},
  } }));
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("mb-thread-header")).toContainText("更新购物车");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("原文保持不变 · npm test");
  const rail = page.getByRole("region", { name: "Navigation rail" });
  const bounds = await rail.boundingBox();
  await page.getByTestId("mb-thread-toggle").click();
  const sidebar = page.getByTestId("mb-sidebar");
  await expect(sidebar).toBeVisible();
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-menu-focus").click();
  await expect(sidebar).toBeHidden();
  await expect(page.getByTestId("mb-exit-focus")).toBeVisible();
  expect(await rail.boundingBox()).toEqual(bounds);
  await page.screenshot({ path: info.outputPath("chat-focus.png") });
  await page.keyboard.press("Escape");
  await expect(sidebar).toBeVisible();
  await expect(draft).toHaveValue("原文保持不变 · npm test");
  await page.keyboard.press("Alt+Shift+f");
  await page.getByTestId("mb-exit-focus").click();
  await page.getByTestId("agent-model-picker").click();
  const panel = page.getByRole("dialog", { name: "Choose agent and model" });
  await expect(panel.getByRole("button", { name: "Qoder · Unavailable" })).toBeDisabled();
  await expect(panel.getByRole("link", { name: /Manage providers/ })).toHaveAttribute("href", /settings=providers/);
  await page.keyboard.press("Escape");
  detected = true;
  await page.getByTestId("agent-model-picker").click();
  await expect(panel.getByRole("button", { name: "Qoder", exact: true })).toBeEnabled();
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

const usage = (run: string, stage: string, attempt: string, tokens: number) => ({
  workflow_run_id: run, stage_id: stage, operation_id: "op-7", role_instance: "developer-1",
  attempt_id: attempt, input_tokens: tokens - 30, output_tokens: 20, cache_read_tokens: 8,
  cache_creation_tokens: 2, cache_creation_1h_tokens: 0, total_tokens: tokens, sample_count: 1,
});

test("monitor separates runs, attempts, unknown attribution and gaps in heartbeats", async ({ page }, info) => {
  const { writes, errors } = await installWorkspacePages(page);
  await page.route("**/ui-review/agent-monitoring", route => route.fulfill({ json: {
    project_id: "ui-review", status: "ready", source_seq: 4, source_version: "fixture",
    generated_at: "2026-12-13T01:00:00Z", agents: pageAgents, agent_live: {}, agent_cockpit: { summary: {} },
    metrics_snapshot: {}, fleet_stats: { role_efficiency: [] }, cost: { total_usd: 0, per_role: {} },
    execution_usage: { since: "2026-12-07T00:00:00Z", heartbeat_start: "2026-12-13T00:01:00Z",
      heartbeat_counts: Array.from({ length: 60 }, (_, i) => i === 58 ? null : 1 + Math.floor(i / 8) % 4),
      unattributed_samples: 1, groups: [
        usage("run-A", "implementation", "one", 2600), usage("run-A", "implementation", "two", 400),
        usage("run-B", "review", "one", 1500), usage("", "", "", 120),
      ] },
  } }));
  await page.goto("/?project=ui-review&page=agents");
  const monitor = page.locator(".monitor-insights");
  await expect(monitor.locator("dd")).toHaveText(["1", "1", "0", "0"]);
  await page.screenshot({ path: info.outputPath("monitor-live.png") });
  await page.locator(".ov-nav").getByText("Token usage").click();
  await expect(monitor.locator(".monitor-total")).toContainText("4,620");
  await monitor.locator("summary").first().click();
  await expect(monitor.locator(".monitor-entry:visible")).toHaveCount(2);
  await expect(monitor.getByText(/Attempt two/)).toBeVisible();
  await page.screenshot({ path: info.outputPath("monitor-usage.png") });
  await monitor.locator("select").selectOption({ label: "run-A" });
  await expect(monitor.locator(".monitor-total")).toContainText("3,000");
  await monitor.getByRole("checkbox").check();
  await expect(monitor.locator("summary")).toContainText("developer-1");
  await monitor.locator("select").selectOption({ label: "Unattributed" });
  await expect(monitor.locator(".monitor-total")).toContainText("120");
  await page.locator(".ov-nav").getByText("Agent Monitor").click();
  await monitor.getByText("Activity").click();
  const slider = monitor.getByRole("slider");
  await slider.press("ArrowLeft");
  await expect(slider).toHaveAttribute("aria-valuetext", /No samples/);
  await page.screenshot({ path: info.outputPath("monitor-activity.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN", theme: "dark" })));
  await page.reload();
  await page.locator(".ov-nav").getByText("Token 用量").click();
  await monitor.locator("summary").first().click();
  await expect(monitor.getByText(/尝试 two/)).toBeVisible();
  await checkWidth(page, ".monitor-insights");
  await page.screenshot({ path: info.outputPath("monitor-zh-mobile.png") });
  await page.locator(".ov-nav").getByText("执行监控").click();
  await monitor.getByText("活动时间线").click();
  await checkWidth(page, ".monitor-insights");
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

test("an older projection reports unavailable usage instead of zero", async ({ page }) => {
  await installWorkspacePages(page);
  await page.goto("/?project=ui-review&page=agents");
  await page.locator(".ov-nav").getByText("Token usage").click();
  await expect(page.getByText("Detailed monitoring data is unavailable.")).toBeVisible();
  await expect(page.locator(".monitor-total")).toHaveCount(0);
});

test("workflow, delivery and trace views localize controls while preserving project text", async ({ page }, info) => {
  const { writes, errors } = await installWorkspacePages(page);
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({
    language: "zh-CN", timeZone: "Asia/Tokyo", dateStyle: "iso", hourCycle: "h23",
  })));
  await page.goto("/?project=ui-review&page=workflows");
  await page.locator(".wfi-link").filter({ hasText: "REQ-UI" }).click();
  await expect(page.getByTestId("workflow-plan-graph")).toHaveText("执行图");
  await expect(page.locator(".workflow-goal-context")).toContainText("Align the workspace");
  await page.screenshot({ path: info.outputPath("workflows-zh.png") });
  await page.goto("/?project=ui-review&page=delivery");
  await expect(page.locator(".delivery-overview")).toBeVisible();
  await page.screenshot({ path: info.outputPath("delivery-zh.png") });
  await page.goto("/?project=ui-review&page=traces");
  const table = page.getByRole("table", { name: "追踪索引" });
  await expect(table).toContainText("trace-ui");
  await expect(table).toContainText("UI-102");
  await expect(page.getByRole("searchbox", { name: "搜索追踪" })).toBeVisible();
  await page.screenshot({ path: info.outputPath("traces-zh.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await checkWidth(page, ".board-panel");
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});
