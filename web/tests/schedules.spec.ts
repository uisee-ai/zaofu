import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });
const center = ".sc-center";
const path = "/?project=ui-review&page=automations";
const reports = ["daily-brief", "weekly-review", "project-monitor"];

async function install(page: Page, options: { existing?: boolean; locked?: boolean; offline?: boolean } = {}) {
  const { errors, writes } = await installUiFixture(page, { locked: options.locked });
  const requests = { legacy: 0, history: 0 };
  const previews: Record<string, unknown>[] = [];
  page.on("request", (r) => {
    if (new URL(r.url()).pathname.endsWith("/automations")) requests.legacy++;
  });
  await page.route(/\/schedules(?:\/report-history)?(?:\?.*)?$/, (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.pathname.endsWith("/report-history")) {
      requests.history++;
      if (requests.history === 1) return route.fulfill({ status: 503, json: { detail: "Offline" } });
      return route.fulfill({ json: { project_id: "ui-review", runs: [{
        automation_id: "weekly-review", at: new Date().toISOString(), event_id: "evt-1", run_id: "saved-1",
        status: "completed", outputs: [{ summary: "Review blocked acceptance" }],
      }] } });
    }
    if (options.offline) return route.fulfill({ status: 503, json: { detail: "Schedules offline" } });
    if (req.method() === "POST") {
      const body = req.postDataJSON();
      if (body.operation === "preview") {
        previews.push(body.job);
        return route.fulfill({ json: { job: body.job, next: [] } });
      }
      writes.push({ path: url.pathname, body });
      return route.fulfill({ json: { run: { occurrence: "slot-1" } } });
    }
    const weekly = {
      name: "Saved weekly report", id: "saved-weekly", revision: 2, owner: "team",
      kind: "report", template: "weekly-review", version: "0", report: "weekly-review", mode: "interval", interval: 60, timezone: "UTC", enabled: true,
      notify: "none", notify_on: "attention", format: "summary", catchup: 1, overlap: "latest", retries: 0,
    };
    return route.fulfill({ json: {
      jobs: options.existing ? [weekly] : [], runs: [], run_count: 0, hours: Array(24).fill(0),
      errors: {}, bound: [], profiles: [], routes: [], templates: reports.map((id) => ({ id, version: "1", kind: "report", report: id })),
      as_of: new Date().toISOString(), writable: !options.locked, enabled: true, feishu: false,
      scheduler: { available: true }, policy: "fixture",
    } });
  });
  await page.goto(path);
  return { requests, errors, writes, previews, view: page.locator(center) };
}

test("Automations only offers reports in Templates and opens a disabled draft", async ({ page }, info) => {
  const { requests, errors, writes, previews, view } = await install(page);
  await expect(view.locator("nav button")).toHaveText(["All tasks", "Agent tasks", "Workflow tasks", "Templates", "Executions"]);
  await expect(view.locator(".sc-empty")).toContainText("No automations yet");
  await expect(view.locator(".sc-stats")).toHaveCount(0);
  await view.getByRole("button", { name: "Set up workflow" }).click();
  await expect(page.getByRole("dialog").locator("[name=strategy]")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".automation-directory")).toHaveCount(0);
  await expect(view).not.toContainText("Daily brief");
  await page.screenshot({ path: info.outputPath("schedules-desktop.png") });
  const create = view.getByRole("button", { name: "New schedule" });
  const editor = page.getByRole("dialog", { name: "Configure schedule" });
  await create.click();
  await expect(editor.locator(".sc-segments button[aria-pressed=true]")).toHaveText("Agent tasks");
  await expect(editor.locator("[name=report]")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await view.getByRole("button", { name: "Workflow tasks" }).click();
  await create.click();
  await expect(editor.locator("[name=strategy]")).toBeVisible();
  await page.keyboard.press("Escape");
  await view.getByRole("button", { name: "Browse templates" }).click();
  await expect(view.locator("article h3")).toHaveText(["Daily brief", "Weekly review", "Project monitor"]);
  await view.locator("article").filter({ hasText: "Weekly review" }).getByRole("button").click();
  await expect(editor.locator("[name=name]")).toHaveValue("Weekly review");
  await expect(editor.locator("[name=enabled]")).not.toBeChecked();
  await expect.poll(() => previews[0]).toMatchObject({ report: "weekly-review", mode: "cron", cron: "0 17 * * 5", enabled: false, notify: "none" });
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  const tabRows = await view.locator("nav button").evaluateAll((buttons) => buttons.map((b) => b.offsetTop));
  expect(new Set(tabRows).size).toBe(1);
  expect(await view.locator("nav").evaluate((nav) => nav.scrollWidth <= nav.clientWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("templates-mobile.png") });
  expect(requests).toEqual({ legacy: 0, history: 0 });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Automations shows the schedule retained by a template upgrade", async ({ page }) => {
  const { view, writes, previews, errors } = await install(page, { existing: true });
  await view.getByRole("button", { name: "Templates" }).click();
  const weekly = view.locator("article").filter({ hasText: "Weekly review" });
  await expect(weekly).toContainText("Every 60 min · UTC");
  await weekly.getByRole("button", { name: "Compare update" }).click();
  await expect.poll(() => previews[0]).toMatchObject({
    id: "saved-weekly", version: "1", timezone: "UTC", mode: "interval", interval: 60, enabled: false,
  });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Automations keeps saved reports and requires confirmation to run one", async ({ page }, info) => {
  const { view, writes, requests, errors } = await install(page, { existing: true });
  await expect(view.locator(".sc-row")).toHaveText([/Saved weekly report/]);
  await view.getByRole("button", { name: "Agent tasks" }).click();
  await expect(view.locator(".sc-row")).toHaveCount(0);
  await view.getByRole("button", { name: "All tasks" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await view.getByTitle("Configure schedule").click();
  await expect(page.getByRole("dialog")).toContainText("Weekly review");
  await page.keyboard.press("Escape");
  await page.screenshot({ path: info.outputPath("saved-mobile.png") });
  await view.getByTitle("Run now").click();
  expect(writes).toEqual([]);
  await page.getByRole("dialog").getByRole("button", { name: "Run now" }).click();
  await expect(view.getByRole("status").filter({ hasText: "Action recorded" })).toContainText("Accepted");
  expect(writes).toHaveLength(1);
  expect(writes[0].body).toMatchObject({ operation: "run", id: "saved-weekly", revision: 2 });
  expect(requests).toEqual({ legacy: 0, history: 0 });
  expect(errors).toEqual([]);
});

test("Automations loads saved summaries on demand, with retry and no write access", async ({ page }, info) => {
  const { view, writes, requests, errors } = await install(page, { existing: true, locked: true });
  await expect(view.getByTitle("Run now")).toBeDisabled();
  await expect(view.getByRole("button", { name: "New schedule" })).toBeDisabled();
  await view.getByRole("button", { name: "Executions", exact: true }).first().click();
  const archive = view.locator(".sc-archive");
  await expect(archive).toBeVisible();
  expect(requests.history).toBe(0);
  await archive.locator(":scope > summary").click();
  await expect(archive.getByRole("alert")).toBeVisible();
  await archive.getByRole("button", { name: "Retry" }).click();
  await archive.getByText("Weekly review", { exact: true }).click();
  await expect(archive).toContainText("Completed");
  await expect(archive.getByText("Review blocked acceptance")).toBeVisible();
  await page.screenshot({ path: info.outputPath("history.png") });
  await view.getByRole("searchbox").fill("unrelated");
  await expect(archive.getByText("Weekly review", { exact: true })).toHaveCount(0);
  expect(requests).toEqual({ legacy: 0, history: 2 });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Automations never falls back to report controls when the service is unavailable", async ({ page }) => {
  const { requests, writes, errors } = await install(page, { offline: true });
  await expect(page.locator(".sc").getByRole("alert")).toContainText("Schedules offline");
  await expect(page.getByRole("button", { name: "Reload" })).toBeVisible();
  await expect(page.locator(".automation-directory")).toHaveCount(0);
  expect(requests).toEqual({ legacy: 0, history: 0 });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Automations filters the execution overview and keeps mobile rows readable", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  const queries: URLSearchParams[] = [];
  await page.route(/\/schedules(?:\?.*)?$/, route => {
    const req = route.request();
    expect(req.method()).toBe("GET");
    const params = new URL(req.url()).searchParams;
    queries.push(params);
    const empty = params.get("status") === "failed";
    const job = { id: "weekly", kind: "workflow", name: "Weekly release approval", mode: "manual", revision: 2, enabled: false };
    return route.fulfill({ json: {
      jobs: [job], templates: [], errors: {}, bound: [], profiles: [], routes: [], policy: "fixture",
      as_of: new Date().toISOString(), hours: Array(24).fill(0), writable: true, enabled: true, scheduler: { available: true },
      run_count: empty ? 0 : 502,
      execution_summary: { completed: empty ? 0 : 500, failed: 0, pending_approvals: empty ? 0 : 2,
        dispatched: 0, no_dispatch: 0, timed: empty ? 0 : 500, average_ms: empty ? null : 142, metered: 0, tokens: null },
      runs: empty ? [] : [{ ...job, trigger: "timer", status: "waiting", occurrence: "o-1", proposed: 2,
        scheduled_at: new Date().toISOString(), trace_id: "evt-123", delivery: "delivered" }],
    } });
  });
  await page.goto(path);
  const view = page.locator(center);
  await expect(page.getByRole("heading", { level: 1, name: "Automations" })).toBeVisible();
  await view.locator(".sc-row").getByTitle("Executions").click();
  await expect.poll(() => queries.at(-1)?.get("job_id")).toBe("weekly");
  await expect(view.getByLabel("Filter by task")).toHaveValue("weekly");
  await expect(view.locator(".sc-measures strong")).toHaveText(["502", "100%", "142 ms", "—"]);
  await expect(view.locator(".sc-outcomes")).toContainText("Pending proposals 2");
  await view.getByLabel("Time range").selectOption("custom");
  await expect(view.getByRole("status")).toContainText("Choose a date");
  await expect(view.locator(".sc-measures")).toHaveCount(0);
  await view.getByLabel("Date", { exact: true }).fill("2026-12-15");
  await expect.poll(() => queries.at(-1)?.get("since")).toBe(await page.evaluate(() => new Date("2026-12-15T00:00:00").toISOString()));
  await expect(view.locator(".sc-run")).toHaveCount(1);
  await view.getByLabel("Time range").selectOption("7d");
  await expect.poll(() => {
    const latest = queries.at(-1)!;
    return Date.parse(latest.get("until") || "") - Date.parse(latest.get("since") || "");
  }).toBeGreaterThan(6 * 86400000);
  await view.getByLabel("Status", { exact: true }).selectOption("failed");
  await expect(view.locator(".sc-measures strong")).toHaveText(["0", "—", "—", "—"]);
  await view.getByRole("button", { name: "Reset" }).click();
  await expect.poll(() => queries.at(-1)?.toString()).toBe("");
  await page.setViewportSize({ width: 390, height: 844 });
  const reset = view.getByRole("button", { name: "Reset" });
  expect(await reset.evaluate(button => {
    const icon = button.querySelector("svg")!.getBoundingClientRect();
    const rect = button.getBoundingClientRect();
    return icon.left >= rect.left && icon.right <= rect.right;
  })).toBe(true);
  const row = view.locator(".sc-run");
  await expect(row).toContainText("Weekly release approval");
  await expect(row).toContainText("Approval needed");
  await expect(row).toContainText("Delivered");
  expect(await row.evaluate(el => el.getBoundingClientRect().top)).toBeLessThan(844);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: info.outputPath("executions-mobile.png") });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
