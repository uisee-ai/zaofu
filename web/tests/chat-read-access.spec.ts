import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

async function openSubagents(page: Page) {
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-menu-team").click();
}

test("guest chat waits for authorization and resumes without a reload", async ({ page }) => {
  const { errors } = await installUiFixture(page, { locked: true });
  const reads: string[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (/\/main-bot\/.*(deliveries|decision-links|model-catalog|service|decision-receipts|review|team)$/.test(path)) reads.push(path);
  });
  await page.route("**/main-bot/threads/*/team", r => r.fulfill({json: {members: []}}));
  await page.goto("/?project=ui-review&page=chat");
  await openSubagents(page);
  const locked = page.getByTestId("chat-access-required");
  await expect(locked).toContainText("Authorization required");
  await expect(page.getByTestId("team-panel")).toHaveCount(0);
  await page.getByTestId("mb-surface-tab-operations").click();
  await expect(locked).toBeVisible();
  const diff = page.getByTestId("mb-header-diff-pill");
  await expect(diff).not.toHaveAccessibleName(/clean/i);
  await diff.click();
  await expect(page.getByTestId("mb-pane-diff").getByTestId("chat-access-required")).toBeVisible();
  await page.evaluate(() => {
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("online"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(reads).toEqual([]);
  await openSubagents(page);
  await page.evaluate(() => {
    localStorage.setItem("zf.webActionToken", "fixture-credential");
    window.dispatchEvent(new StorageEvent("storage", { key: "zf.webActionToken" }));
  });
  await expect(page.getByTestId("team-panel")).toBeVisible();
  await expect.poll(() => reads.some(path => path.endsWith("/deliveries"))).toBe(true);
  await expect.poll(() => reads.some(path => path.endsWith("/decision-links"))).toBe(true);
  expect(errors).toEqual([]);
});

for (const locked of [true, false]) {
  test(`empty channel list has a truthful starting point, locked=${locked}`, async ({ page }) => {
    const { errors } = await installUiFixture(page, { locked });
    await page.route("**/channels*", r => r.fulfill({json: {channels: []}}));
    const conversations: string[] = [];
    page.on("request", request => {
      if (request.url().includes("/channels/ch-zaofu")) conversations.push(request.url());
    });
    await page.goto("/?project=ui-review&page=channels");
    const empty = page.getByTestId("channel-empty");
    await expect(empty).toContainText(locked ? "No channels visible" : "No channels yet");
    await expect(empty.getByRole("button")).toHaveCount(locked ? 0 : 1);
    await expect(page).not.toHaveURL(/channel=ch-zaofu/);
    expect(conversations).toEqual([]);
    await expect(page.locator('[title="Mention member"]')).toHaveCount(0);
    const rail = page.getByRole("region", { name: "Navigation rail" });
    await rail.getByRole("button", { name: "Chat", exact: true }).click();
    await expect(page).toHaveURL(/page=chat/);
    await rail.getByRole("button", { name: "Open Channels", exact: true }).click();
    await expect(empty).toContainText(locked ? "No channels visible" : "No channels yet");
    await expect(page).not.toHaveURL(/channel=ch-zaofu/);
    expect(conversations).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test("channel members use the selected language and do not suggest unreachable recipients", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const channel = {channel_id: "ch-review", name: "Review", status: "open", members: [], messages: [], seq: 1};
  await page.route("**/channels*", r => r.fulfill({json: {channels: [channel]}}));
  await page.route("**/channels/ch-review**", r => r.fulfill({json: channel}));
  await page.goto("/?project=ui-review&page=channels&channel=ch-review");
  await expect(page.locator('[title="Mention member"]')).toBeDisabled();
  await expect(page.locator(".channel-page")).toContainText("Open Members");
  await page.getByTestId("channel-header-members").click();
  await expect(page.getByText("Channel details", { exact: true })).toBeVisible();
  await expect(page.getByText("Current stage", { exact: true })).toBeVisible();
  await expect(page.locator(".channel-page")).not.toContainText(/群组详情|未配置|当前阶段|主持人/);
  expect(errors).toEqual([]);
});

test("denied reads stop for this credential and retry on credential change", async ({ page }) => {
  await installUiFixture(page);
  const reads = new Map<string, number>();
  await page.route(/\/main-bot\/(deliveries|decision-links|threads\/[^/]+\/(team|review))(\?.*)?$/, route => {
    const name = new URL(route.request().url()).pathname.split("/").at(-1)!;
    reads.set(name, (reads.get(name) || 0) + 1);
    return route.fulfill({ status: 403, json: { detail: "Permission denied" } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openSubagents(page);
  await expect(page.getByTestId("chat-access-required")).toBeVisible();
  await expect.poll(() => reads.size).toBe(4);
  const initial = new Map(reads);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("focus"));
    window.dispatchEvent(new Event("online"));
    window.dispatchEvent(new Event("zf:dashboard-session-ready"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await page.getByTestId("mb-header-diff-pill").click();
  await expect(page.getByTestId("chat-access-required")).toBeVisible();
  expect(reads).toEqual(initial);
  await openSubagents(page);
  await page.evaluate(() => window.dispatchEvent(new StorageEvent("storage", { key: "zf.webActionToken" })));
  await expect.poll(() => [...initial].every(([key, count]) => reads.get(key)! > count)).toBe(true);
});

test("mention picker excludes observers and includes available agents", async ({ page }) => {
  await installUiFixture(page);
  const members = [{member_id: "observer", member_type: "observer"}];
  const channel = {channel_id: "ch-review", name: "Review", status: "open", members, messages: [], seq: 1};
  await page.route("**/channels*", r => r.fulfill({json: {channels: [channel]}}));
  await page.route("**/channels/ch-review**", r => r.fulfill({json: channel}));
  await page.goto("/?project=ui-review&page=channels&channel=ch-review");
  const mention = page.locator('[title="Mention member"]');
  await expect(page.locator(".channel-page")).toContainText("Open Members");
  await expect(mention).toBeDisabled();
  members.push({member_id: "reviewer", member_type: "provider_agent"});
  await page.reload();
  await expect(mention).toBeEnabled();
  await mention.click();
  const picker = page.getByRole("listbox", { name: "Mention members" });
  await expect(picker).toContainText("reviewer");
  await expect(picker).not.toContainText("observer");
});

test("changing credentials drops team data and cannot advance the previous user's goals", async ({ page }) => {
  const { errors } = await installUiFixture(page, { locked: true });
  const credentials = (token: string) => page.evaluate(value => {
    if (value) localStorage.setItem("zf.webActionToken", value);
    else localStorage.removeItem("zf.webActionToken");
    window.dispatchEvent(new StorageEvent("storage", { key: "zf.webActionToken" }));
  }, token);
  const team = {
    members: [{ id: "private", name: "Private reviewer", backend: "codex-headless", branch: "main",
      role: "review", turns: [{ turn_id: "old", created: "2026-12-29T10:00:00Z", state: "completed",
        active: false, message: "Private review", answer: "Done", interactions: [] }] }],
    goals: [{ id: "old-goal", phase: "repair", member: "private", checkout_id: "root", expires: 2147483647 }],
  };
  let switched = false, nextReads = 0;
  const posts: string[] = [];
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/main-bot/threads/*/team", async route => {
    if (route.request().method() === "POST") {
      posts.push(route.request().postDataJSON().action);
      return route.fulfill({ json: { ok: true } });
    }
    if (!switched) return route.fulfill({ json: team });
    nextReads++;
    await ready;
    await route.fulfill({ json: { members: [] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openSubagents(page);
  await expect(page.getByTestId("chat-access-required")).toBeVisible();
  await credentials("first-user");
  await expect(page.getByTestId("team-summary")).toContainText("Private reviewer");
  await expect.poll(() => posts).toContain("delivery_tick");
  await credentials("");
  await expect(page.getByTestId("chat-access-required")).toBeVisible();
  await expect(page.getByTestId("team-summary")).toHaveCount(0);
  switched = true;
  posts.length = 0;
  await credentials("next-user");
  await expect.poll(() => nextReads).toBeGreaterThan(0);
  await expect(page.getByTestId("team-panel")).toHaveCount(0);
  await expect(page.getByTestId("team-summary")).toHaveCount(0);
  release();
  await expect(page.getByTestId("team-panel")).toBeVisible();
  expect(posts).toEqual([]);
  expect(errors).toEqual([]);
});
