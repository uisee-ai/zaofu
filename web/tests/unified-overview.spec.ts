import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });
const url = "/?project=ui-review&page=project";
const endpoint = "**/ui-review/agent-monitoring";
const at = (minute: string) => "2026-12-14T05:" + minute + ":00Z";
function projection() {
  const agents = ["developer", "tester", "reviewer", "planner", "developer", "reviewer"].map((role, i) => ({
    instance_id: role + (i < 4 ? "-1" : "-2"), parent_role: role, role_type: "worker", backend: "codex",
    task_id: ["UI-102", "UI-103", "UI-101", "UI-106", "UI-104", ""][i],
    lifecycle_state: i === 5 ? "idle" : i === 4 ? "waiting" : "running",
    last_heartbeat: at("29"),
  }));
  const attempts = agents.slice(0, 5).map((a, i) => ({
    instance_id: a.instance_id, task_id: a.task_id, workflow_run_id: "run-A", operation_id: "op-" + i,
    attempt_id: "attempt-" + i, started_at: at(["01", "06", "09", "13", "03"][i]), waiting_since: i === 4 ? at("22") : "",
  }));
  const groups = attempts.map((a, i) => ({
    role_instance: a.instance_id, stage_id: ["implementation", "testing", "review", "planning", "implementation"][i],
    workflow_run_id: a.workflow_run_id, operation_id: a.operation_id, attempt_id: a.attempt_id,
    total_tokens: 10240 + i * 1000, input_tokens: 9000 + i * 1000, output_tokens: 1000,
    cache_read_tokens: 240, cache_creation_tokens: 0, cache_creation_1h_tokens: 0, sample_count: 1,
  }));
  return { project_id: "ui-review", status: "ready", source_seq: 4, source_version: "fixture",
    generated_at: at("30"), agents, agent_live: {}, agent_cockpit: { summary: {} },
    metrics_snapshot: {}, fleet_stats: { role_efficiency: [] }, cost: { total_usd: 0, per_role: {} },
    execution_usage: { since: "2026-12-08T00:00:00Z", heartbeat_start: "2026-12-14T04:31:00Z",
      heartbeat_counts: [], active_attempts: attempts, unattributed_samples: 0, groups: [
        ...groups, { ...groups[0], attempt_id: "old", total_tokens: 500000, input_tokens: 498760 },
        { ...groups[1], workflow_run_id: "run-B", total_tokens: 720000, input_tokens: 718760 },
      ] } };
}

async function load(page: Page) {
  const result = await installWorkspacePages(page);
  await page.route(endpoint, route => route.fulfill({ json: projection() }));
  await page.goto(url);
  await expect(page.locator(".ov-lane")).toHaveCount(5);
  return result;
}

test("old monitor links open Overview without losing project context", async ({ page }) => {
  const { writes, errors } = await installWorkspacePages(page);
  for (const alias of ["agents", "roles"]) {
    await page.goto("/?project=ui-review&page=" + alias);
    await expect(page.locator(".fleet-agent-open")).toHaveCount(2);
    await expect(page).toHaveURL(/project=ui-review&page=project&overview=agents/);
    await expect(page.locator(".project-rail [aria-current=page]")).toHaveAccessibleName("Overview");
    await expect(page.locator(".ov-nav [aria-pressed=true]")).toHaveText("Agent Monitor");
    await page.locator(".ov-nav").getByText("Token usage").click();
    await page.reload();
    await expect(page.locator(".ov-nav [aria-pressed=true]")).toHaveText("Token usage");
    await page.locator(".project-rail").getByRole("button", { name: "Traces", exact: true }).click();
    await expect(page).toHaveURL(/page=traces/);
    await expect(page).not.toHaveURL(/overview=/);
  }
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

test("overview drills into a live attempt without adding retries or other runs", async ({ page }, info) => {
  const { writes, errors } = await load(page);
  await expect(page.locator(".ov-stats strong")).toHaveText(["1 / 6", "4 / 6", "1", "1.28M"]);
  await expect(page.locator(".ov-strip")).toHaveCount(5);
  await expect(page.locator(".ov-strip em")).toHaveCount(1);
  await expect(page.locator(".ov-stats")).toContainText("Waiting for 8 min");
  await expect(page.locator(".ov-lane .ov-numeric").first()).toHaveText("10.2k");
  await expect(page.locator(".ov-lane .ov-numeric").nth(1)).toHaveText("11.2k");
  await page.screenshot({ animations: "disabled", path: info.outputPath("overview-en.png") });
  await page.locator(".ov-lane").first().click();
  const dialog = page.getByRole("dialog", { name: "Worker details" });
  await expect(dialog).toContainText("attempt-0");
  await expect(dialog).toContainText("10,240");
  await expect(dialog).not.toContainText("500,000");
  await page.screenshot({ animations: "disabled", path: info.outputPath("attempt.png") });
  await page.keyboard.press("Escape");
  await expect(page.locator(".ov-lane").first()).toBeFocused();
  await page.locator(".ov-request").click();
  await expect(dialog).toContainText("UI-104");
  await expect(dialog).toContainText("Waiting since");
  await page.keyboard.press("Escape");
  await page.locator(".ov-activity").getByText("List", { exact: true }).click();
  await expect(page.locator(".ov-lane")).toHaveCount(6);
  await page.locator(".ov-activity").getByText("Events", { exact: true }).click();
  await expect(page.locator(".ov-events")).toContainText("task · started");
  await page.locator(".ov-legend").getByText("implementation").click();
  await expect(page.locator(".monitor-stage[open] summary")).toContainText("implementation");
  await expect(page.locator(".monitor-total")).toContainText("1,281,200");
  await page.locator(".monitor-filter select").selectOption({ label: "Current attempts" });
  await expect(page.locator(".monitor-total")).toContainText("61,200");
  await page.locator(".monitor-filter input").check();
  await expect(page.locator(".monitor-stage summary")).toHaveCount(5);
  await page.locator(".ov-nav").getByText("Agent Monitor").click();
  await expect(page.locator(".fleet-agent-open")).toHaveCount(6);
  await expect(page.locator(".ov-monitor")).toContainText("Runtime signals");
  await page.getByRole("button", { name: "developer-1 · Attempt tokens · 10,240" }).click();
  await expect(dialog).toContainText("attempt-0");
  await page.keyboard.press("Escape");
  await expect(page.locator(".monitor-totals dd")).toHaveText(["4", "1", "1", "0"]);
  await page.locator(".ov-nav").getByText("Project overview").click();
  await expect(page.locator(".ov-stats")).toBeVisible();
  await page.locator(".ov-lane").first().click();
  await dialog.getByText("Open trace").click();
  await expect(page).toHaveURL(/page=traces/);
  await expect(page).toHaveURL(/obs_q=UI-102/);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("unavailable, stale and older monitoring do not imply zero usage or current work", async ({ page }) => {
  const { errors, writes } = await installWorkspacePages(page);
  let mode = "failure";
  await page.route(endpoint, route => {
    if (mode === "failure") return route.fulfill({ status: 503, json: { detail: "retry" } });
    const data = projection();
    if (mode === "other") return route.fulfill({ json: { ...data, project_id: "other-project" } });
    if (mode === "old") return route.fulfill({ json: { ...data, execution_usage: undefined } });
    if (mode === "stale") return route.fulfill({ json: { ...data, agents: data.agents.map(a => ({ ...a, stale: true })) } });
    data.execution_usage.groups = data.execution_usage.groups.filter(g => g.attempt_id !== "attempt-0");
    return route.fulfill({ json: data });
  });
  await page.goto(url);
  await expect(page.locator(".ov-notice")).toContainText("Monitoring unavailable");
  await expect(page.locator(".ov-stats strong")).toHaveText(["1 / 6", "—", "—", "—"]);
  mode = "other";
  await page.reload();
  await expect(page.locator(".ov-notice")).toContainText("Monitoring unavailable");
  await expect(page.locator(".ov-lane")).toHaveCount(0);
  await expect(page.locator(".ov-stats strong")).toHaveText(["1 / 6", "—", "—", "—"]);
  mode = "stale";
  await page.locator(".ov-notice button").click();
  await expect(page.locator(".ov-notice")).toContainText("Live status is unconfirmed");
  await expect(page.locator(".ov-stats strong")).toHaveText(["1 / 6", "—", "—", "1.28M"]);
  mode = "old";
  await page.locator(".ov-notice button").click();
  await expect(page.locator(".ov-stats strong")).toHaveText(["1 / 6", "4 / 6", "1", "—"]);
  await expect(page.locator(".ov-strip")).toHaveCount(0);
  mode = "missing";
  await page.reload();
  await expect(page.locator(".ov-strip")).toHaveCount(5);
  await expect(page.locator(".ov-numeric").first()).toHaveText("—");
  await page.locator(".ov-lane").first().click();
  await expect(page.locator(".ov-detail")).toContainText("No matching usage report");
  await page.locator(".ov-detail").getByRole("button", { name: /UI-102/ }).click();
  await expect(page).toHaveURL(/page=task/);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("localized overview adapts to narrow displays and dark mode", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({
    language: "zh-CN", timeZone: "Asia/Tokyo", hourCycle: "h23", theme: "system",
  })));
  const { writes, errors } = await load(page);
  await expect(page.locator(".ov-activity h3")).toHaveText("执行动态");
  await expect(page.locator(".ov-axis")).toContainText("14:30");
  for (const [width, scheme] of [[1440, "light"], [1280, "dark"], [390, "light"], [360, "dark"]] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.setViewportSize({ width, height: width < 500 ? 844 : 960 });
    const content = page.getByTestId("overview-dashboard");
    expect(await content.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    expect(await page.locator(".ov-lane").evaluateAll(rows => rows.every(el => el.scrollWidth <= el.clientWidth + 1))).toBe(true);
    await page.screenshot({ animations: "disabled", path: info.outputPath("overview-zh-" + width + ".png") });
  }
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.locator(".ov-nav").getByText("执行监控").click();
  await expect(page.locator(".agent-fleet-table tbody tr").first()).toContainText("codex");
  await expect(page.locator(".fleet-agent-open")).toHaveCount(6);
  await expect(page.locator(".project-rail")).not.toContainText("执行监控");
  await expect(page.locator(".agent-fleet-table thead")).toContainText("输入 + 输出 Token");
  await expect(page.locator(".agent-fleet-table thead")).toContainText("本次 Token");
  await page.screenshot({ animations: "disabled", path: info.outputPath("roster-zh.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator(".ov-nav [aria-pressed=true]")).toHaveText("执行监控");
  expect(await page.locator(".ov-monitor").evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ animations: "disabled", path: info.outputPath("monitor-mobile.png") });
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.locator(".ov-nav").getByText("Token 用量").click();
  await expect(page.locator(".monitor-total")).toContainText("1,281,200");
  await page.locator(".monitor-stage summary").first().click();
  await page.screenshot({ animations: "disabled", path: info.outputPath("usage-zh.png") });
  await page.setViewportSize({ width: 360, height: 844 });
  expect(await page.locator(".monitor-insights").evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});
