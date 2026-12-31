import { expect, test, type Locator } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 1000 }, locale: "en-US" });
test.describe.configure({ timeout: 60_000 });

async function expectOverviewIcon(rail: Locator, name = "Overview") {
  const icon = rail.getByRole("button", { name, exact: true }).locator("svg.lucide-layout-dashboard");
  await expect(icon).toBeVisible();
  await expect(icon).toHaveAttribute("stroke-width", "1.8");
  await expect(icon).toHaveAttribute("stroke", "currentColor");
  expect(await icon.boundingBox()).toMatchObject({ width: 16, height: 16 });
}

async function expectSteedMark(rail: Locator) {
  const mark = rail.getByRole("heading", { name: "ZaoFu", exact: true }).locator("img.rail-brand-mark");
  await expect(mark).toHaveAttribute("src", "/assets/zaofu-steed-48.png");
  await expect(mark).toHaveJSProperty("naturalWidth", 48);
  await expect(mark).toBeInViewport({ ratio: 1 });
  expect(await mark.boundingBox()).toMatchObject({ width: 22, height: 22 });
}

for (const [locale, title] of [["en-US", "Agent Monitor"], ["zh-CN", "执行监控"]] as const) {
  test.describe(locale, () => {
    test.use({ locale });

    test("overview owns the localized monitor tab and preserves it after reload", async ({ page }, info) => {
      await installUiFixture(page);
      await page.goto("/?project=ui-review&page=board");
      const rail = page.locator(".project-rail");
      await expect(rail.getByRole("button", { name: locale === "zh-CN" ? "对话" : "Chat", exact: true })).toBeVisible();
      const overview = locale === "zh-CN" ? "概览" : "Overview";
      const home = rail.getByRole("button", { name: overview, exact: true });
      const tab = page.locator(".ov-nav").getByRole("button", { name: title, exact: true });
      await expect(rail.getByRole("button", { name: title, exact: true })).toHaveCount(0);
      await home.click();
      await tab.click();
      await expect(page).toHaveURL(/page=project&overview=agents/);
      await expect(page.locator(".topbar h1")).toHaveText(overview);
      await page.reload();
      await expect(home).toHaveAttribute("aria-current", "page");
      await expect(tab).toHaveAttribute("aria-pressed", "true");
      await expect(page.locator('[data-page="project"] .ov-monitor')).toHaveAccessibleName(title);
      await home.click();
      await expect(page.locator(".ov-stats")).toBeVisible();
      await expect(page).not.toHaveURL(/overview=agents/);
      await expectOverviewIcon(rail, overview);
      await rail.screenshot({ path: info.outputPath("overview-" + locale + ".png"), animations: "disabled" });
    });
  });
}

test("sidebar preserves menu order, navigates as icons, and remembers collapse", async ({ page }, info) => {
  const { writes, errors } = await installUiFixture(page);
  await page.goto("/?project=ui-review&page=board");
  await expect(page.locator(".task-card")).toHaveCount(6);
  const rail = page.getByRole("region", { name: "Navigation rail" });
  const menu = ["Chat", "Overview", "Inbox", "Tasks", "Work items", "Automations", "Loop", "Traces", "Open Channels", "New Channel", "Settings"];
  expect(await rail.locator(".rail-nav-button").evaluateAll((nodes) => nodes.map((node) => node.getAttribute("aria-label")))).toEqual(menu);
  expect((await rail.boundingBox())?.width).toBe(252);
  await expect(rail.getByLabel("Project", { exact: true })).toBeVisible();
  await expect(rail.getByRole("heading", { name: "ZaoFu", exact: true })).toHaveCSS("font-size", "13.5px");
  await expectSteedMark(rail);
  await page.screenshot({ path: info.outputPath("sidebar-expanded.png") });
  await expect(rail.locator("footer").getByRole("button", { name: "Settings", exact: true })).toBeVisible();
  await rail.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
  expect((await rail.boundingBox())?.width).toBe(52);
  await expectOverviewIcon(rail);
  expect((await page.locator(".topbar").boundingBox())?.x).toBe(52);
  expect((await page.locator(".board-column").first().boundingBox())?.x).toBe(76);
  await expect(rail.getByRole("button", { name: "Expand sidebar", exact: true })).toBeFocused();
  await expect(rail.locator('[aria-label="Agent Monitor"]')).toHaveCount(0);
  await expect(rail.getByRole("button", { name: "Chat", exact: true })).toHaveAttribute("title", "Chat");
  await expect(rail.locator(".rail-brand-name")).toBeHidden();
  await expectSteedMark(rail);
  await expect(rail.getByLabel("Project", { exact: true })).toBeHidden();
  await expect(rail.getByRole("button", { name: "Settings", exact: true })).toBeVisible();
  await rail.getByRole("button", { name: "Inbox", exact: true }).click();
  await expect(page.locator(".board-panel")).toHaveAttribute("data-page", "inbox");
  await rail.getByRole("button", { name: "Tasks", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".task-card")).toHaveCount(6);
  await page.reload();
  await expect(rail.getByRole("button", { name: "Expand sidebar", exact: true })).toBeVisible();
  expect((await rail.boundingBox())?.width).toBe(52);
  await page.screenshot({ path: info.outputPath("sidebar-collapsed.png") });
  await rail.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Appearance", exact: true }).click();
  await page.getByRole("button", { name: "Dark", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expectSteedMark(rail);
  await page.screenshot({ path: info.outputPath("sidebar-dark.png") });
  await rail.getByRole("button", { name: "Expand sidebar", exact: true }).click();
  expect((await rail.boundingBox())?.width).toBe(252);
  await expect(rail.getByLabel("Project", { exact: true })).toBeVisible();
  await expect(rail.getByRole("button", { name: "Collapse sidebar", exact: true })).toBeFocused();
  await page.reload();
  await expect(rail.getByRole("button", { name: "Collapse sidebar", exact: true })).toBeVisible();
  expect(writes).toEqual([]); expect(errors).toEqual([]);
});

test("mobile drawer closes by Escape, backdrop and navigation without losing desktop state", async ({ page }, info) => {
  const { writes, errors } = await installUiFixture(page);
  await page.goto("/?project=ui-review&page=board");
  await expect(page.locator(".task-card")).toHaveCount(6);
  await page.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  const open = page.getByRole("button", { name: "Open navigation", exact: true });
  const drawer = page.getByRole("dialog", { name: "Navigation rail" });
  await expectSteedMark(page.getByRole("region", { name: "Navigation rail" }));
  await page.screenshot({ path: info.outputPath("sidebar-mobile-header.png") });
  await open.click();
  await expect(drawer).toBeVisible();
  await expectSteedMark(drawer);
  await expectOverviewIcon(drawer);
  await expect(drawer.locator('[aria-label="Agent Monitor"]')).toHaveCount(0);
  expect(await drawer.boundingBox()).toEqual({ x: 0, y: 0, width: 280, height: 844 });
  await expect(drawer.locator(".rail-brand-name")).toBeVisible();
  await expect(drawer.getByLabel("Project", { exact: true })).toBeVisible();
  await expect(page.locator(".board-panel")).toHaveJSProperty("inert", true);
  const close = drawer.getByRole("button", { name: "Close navigation", exact: true });
  await expect(close).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await expect(drawer.getByRole("button", { name: "Settings", exact: true })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(close).toBeFocused();
  await page.screenshot({ path: info.outputPath("sidebar-mobile.png") });
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  await expect(open).toBeFocused();
  await expect(page.locator(".board-panel")).toHaveJSProperty("inert", false);
  await open.click();
  await page.mouse.click(350, 200);
  await expect(drawer).toBeHidden();
  await open.click();
  await drawer.getByRole("button", { name: "Settings", exact: true }).click();
  await expect(page.getByTestId("general-settings")).toBeVisible();
  await expect(drawer).toBeHidden();
  await expect(open).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await open.click();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await expect(drawer).toBeHidden();
  await expect(page.locator(".topbar")).toHaveJSProperty("inert", false);
  expect((await page.locator(".project-rail").boundingBox())?.width).toBe(52);
  await expect(page.getByRole("button", { name: "Expand sidebar", exact: true })).toBeVisible();
  expect(writes).toEqual([]); expect(errors).toEqual([]);
});

test("sidebar remains usable when preference storage is blocked", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === "zf.sidebarCollapsed.v1") throw new DOMException("Storage unavailable", "SecurityError");
      original.call(this, key, value);
    };
  });
  await page.goto("/?project=ui-review&page=board");
  await page.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
  await expect(page.getByRole("button", { name: "Expand sidebar", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Expand sidebar", exact: true }).click();
  await expect(page.getByRole("button", { name: "Collapse sidebar", exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("monitoring pages keep connection status and refresh in the rail", async ({ page }) => {
  await installWorkspacePages(page);
  const tools = page.locator(".workspace-tools");
  const connection = page.getByRole("button", { name: "Workspace connection · Workspace connected" });
  for (const route of ["behavior-loop", "workflows", "delivery", "traces", "runs", "events"]) {
    await page.goto("/?project=ui-review&page=" + route);
    await expect(page.locator(`[data-page="${route}"]`)).toBeVisible();
    await expect(connection).toBeVisible();
    await expect(tools.getByRole("button", { name: "Search workspace" })).toBeVisible();
    await expect(tools.getByRole("button", { name: "Toggle Terminal" })).toBeVisible();
    await expect(tools.getByRole("button")).toHaveCount(2);
    await expect(tools).not.toContainText(/synced|Workspace connected|Reconnecting/i);
  }
  await connection.click();
  await expect(page.getByRole("region", { name: "Dashboard data status" })
    .getByRole("button", { name: "Refresh workspace" })).toBeVisible();
});

test("chat keeps workspace tools in one header and a single connection control", async ({page}) => {
  await installUiFixture(page);
  await page.route("**/main-bot/overview*", route => route.fulfill({json:{
    project_id:"ui-review", default_thread_id:"orders", conversation_id:"kanban-agent:ui-review",
    threads:[], counts:{}, child_activities:[], git_hooks:{},
  }}));
  await page.goto("/?project=ui-review&page=chat");
  const header = page.getByTestId("mb-thread-header");
  const status = page.getByRole("button", {name:/Workspace connection/});
  const launch = page.getByRole("button", {name:"Search workspace", exact:true});
  const composer = page.getByRole("textbox", {name:"Message ZaoFu"});
  const search = page.getByTestId("cmd-palette-input");
  await expect(header).toBeVisible();
  await expect(page.locator(".topbar")).toHaveCount(0);
  await expect(header.getByRole("button", {name:"Toggle Terminal"})).toBeVisible();
  await expect(header.locator(".workspace-tools .lucide-refresh-cw")).toHaveCount(0);
  await expect(header.locator(".mb-diff-branch-label")).toHaveCount(0);
  await expect(status).toHaveCount(1);
  await status.click();
  const refresh = page.getByRole("button", {name:"Refresh workspace", exact:true});
  await expect(refresh).toBeVisible();
  await Promise.all([
    page.waitForRequest(request => request.url().includes("/health/summary")), refresh.click(),
  ]);
  await refresh.press("Escape");
  await expect(status).toBeFocused();
  await page.route("**/projects/ui-review/search?*", route => route.fulfill({json:{
    query:"Aerial", tasks:[{id:"A-805", title:"Aerial view", status:"pending"}], events:[], traces:[],
  }}));
  await launch.click();
  await expect(search).toBeFocused();
  await search.fill("Aerial");
  await search.press("Enter");
  await expect(page.getByRole("dialog").getByText(/Aerial view/)).toBeVisible();
  await expect(page).toHaveURL(/page=chat/);
  await search.press("Escape");
  await expect(launch).toBeFocused();
  await composer.fill("Retain this draft");
  await composer.press("Control+k");
  await expect(search).toBeFocused();
  await search.press("Escape");
  await expect(composer).toBeFocused();
  await expect(composer).toHaveValue("Retain this draft");
  await page.setViewportSize({width:390, height:844});
  await expect(launch).toHaveCount(1);
  await expect(launch).toBeInViewport();
  await expect(page.getByRole("button", {name:"Toggle Terminal"})).toBeInViewport();
  await expect(page.getByTestId("mb-header-more-btn")).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});
