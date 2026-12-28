import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const rail = (page: Page, name: RegExp) => page.locator(".project-rail").getByRole("button", { name });
const schedules = /\/schedules(?:\?.*)?$/;

function overview(version: number, count = 1) {
  const jobs = Array.from({ length: count }, (_, i) => ({
    id: "weekly-" + i, name: "Review " + version + "-" + i, revision: version, kind: "workflow",
    mode: "manual", enabled: false, owner: "team",
  }));
  return {
    jobs, templates: [], errors: {}, bound: [], profiles: [], routes: [], policy: "fixture",
    as_of: new Date().toISOString(), hours: Array(24).fill(0), writable: true, enabled: true,
    scheduler: { available: true }, run_count: 0, runs: [],
  };
}

function hold() {
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  return { wait, release };
}

test("one read per visit, return before the network and refresh before writes", async ({ page }, info) => {
  const { errors } = await installUiFixture(page, { manyInbox: true });
  let requests = 0, inbox = 0, links = 0;
  const pending = hold();
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/operator/inbox")) inbox++;
    if (path.endsWith("/main-bot/decision-links")) links++;
  });
  await page.route(schedules, async route => {
    const version = ++requests;
    if (version === 2) await pending.wait;
    await route.fulfill({ json: overview(version, 25) });
  });
  await page.goto("/?project=ui-review&page=inbox");
  const list = page.locator(".operator-inbox-list");
  await expect(list).toHaveAttribute("aria-busy", "false");
  await list.evaluate(el => { el.scrollTop = 180; });
  const target = rail(page, /^Automations$/);
  await target.hover();
  await target.focus();
  expect(requests).toBe(0);
  await target.click();
  const panel = page.locator(".sc-center");
  const create = panel.locator("header .sc-main");
  await expect(create).toBeEnabled();
  await expect(panel.getByText("Review 1-0", { exact: true })).toBeVisible();
  const scroll = page.locator('[data-page="automations"] > .projection-scroll');
  await scroll.evaluate(el => { el.scrollTop = 220; });
  await expect(scroll).toHaveJSProperty("scrollTop", 220);
  expect([requests, inbox, links]).toEqual([1, 1, 1]);
  await rail(page, /^Inbox/).click();
  await expect(list).toHaveAttribute("aria-busy", "false");
  await expect(list).toHaveJSProperty("scrollTop", 180);
  await target.click();
  await expect(panel).toHaveAttribute("aria-busy", "true");
  await expect(panel.getByText("Review 1-0", { exact: true })).toBeVisible();
  await expect(create).toBeDisabled();
  await expect(scroll).toHaveJSProperty("scrollTop", 220);
  await expect(panel.getByRole("status")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("return.png") });
  pending.release();
  await expect(panel.getByText("Review 2-0", { exact: true })).toBeVisible();
  await expect(create).toBeEnabled();
  expect([requests, inbox, links]).toEqual([2, 2, 2]);
  expect(errors).toEqual([]);
});

test("a failed refresh drops the snapshot and changing credentials starts empty", async ({ page }) => {
  await installUiFixture(page);
  let requests = 0;
  const denied = hold(), changed = hold();
  await page.route(schedules, async route => {
    const version = ++requests;
    if (version === 2) {
      await denied.wait;
      return route.fulfill({ status: 403, json: { detail: "Access denied" } });
    }
    if (version === 4) await changed.wait;
    await route.fulfill({ json: overview(version) });
  });
  await page.goto("/?project=ui-review&page=automations");
  const panel = page.locator(".sc-center");
  await expect(panel).toHaveAttribute("aria-busy", "false");
  await rail(page, /^Inbox/).click();
  await expect(page.locator(".operator-inbox-list")).toBeVisible();
  await rail(page, /^Automations$/).click();
  await expect(panel).toHaveAttribute("aria-busy", "true");
  denied.release();
  await expect(page.locator(".sc").getByRole("alert")).toContainText("Access denied");
  await expect(panel).toHaveCount(0);
  await page.getByRole("button", { name: "Reload", exact: true }).click();
  await expect(panel).toContainText("Review 3-0");
  await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "zf.webActionToken" })));
  await expect.poll(() => requests).toBe(4);
  await expect(panel).toHaveCount(0);
  changed.release();
  await expect(panel).toContainText("Review 4-0");
});

test("Work items and Inbox share in-flight reads and restore only unexpired results", async ({ page }) => {
  await installUiFixture(page, { snapshot: { tasks: [] } });
  const pending = hold(), inboxRefresh = hold(), expired = hold();
  let requests = 0, inbox = 0;
  await page.route(/\/operator\/inbox$/, async route => {
    if (++inbox === 2) await inboxRefresh.wait;
    await route.fallback();
  });
  await page.route("**/projects/ui-review/integrations", async route => {
    const version = ++requests;
    if (version === 2) await pending.wait;
    if (version === 3) await expired.wait;
    await route.fulfill({ json: {
      project: "ui-review", connections: [], bindings: [], items: [], repositories: {}, audit: [], rules: [],
    } });
  });
  await page.goto("/?project=ui-review&page=inbox");
  const list = page.locator(".operator-inbox-list");
  await expect(list).toHaveAttribute("aria-busy", "false");
  const work = rail(page, /^Work items$/);
  await work.click();
  const results = page.locator(".wi-results");
  await expect(results).toContainText("No issues yet");
  await rail(page, /^Inbox/).click();
  await expect(list).toHaveAttribute("aria-busy", "true");
  await expect(page.getByTestId("inbox-queue-item").first()).toBeVisible();
  inboxRefresh.release();
  await expect(list).toHaveAttribute("aria-busy", "false");
  await work.click();
  await expect(results).toHaveAttribute("aria-busy", "true");
  await expect(results).toContainText("No issues yet");
  await rail(page, /^Inbox/).click();
  await expect(list).toHaveAttribute("aria-busy", "false");
  await work.click();
  await expect(results).toHaveAttribute("aria-busy", "true");
  pending.release();
  await expect(results).toHaveAttribute("aria-busy", "false");
  expect(requests).toBe(2);
  await rail(page, /^Inbox/).click();
  await expect(list).toHaveAttribute("aria-busy", "false");
  await page.clock.setFixedTime(new Date(Date.now() + 20_000));
  await work.click();
  await expect.poll(() => requests).toBe(3);
  await expect(results).not.toContainText("No issues yet");
  expired.release();
  await expect(results).toContainText("No issues yet");
});
