import { test, expect } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("browser check needs a reviewed checkout and restores the receipt after reload", async ({page}) => {
  await installUiFixture(page);
  await page.route("**/main-bot/providers", route => route.fulfill({json:{providers:[
    {id:"codex-headless",available:true,reasons:{browser:"",team:"",chat:""}},
    {id:"antigravity-headless",available:false,reasons:{browser:"missing_cli",team:"missing_cli",chat:"missing_cli"}},
  ]}}));
  const id = (name: string) => page.getByTestId(name);
  const tree = { id: "linked", name: "test", path: "/board", head: "abcdef012", branch: "test" };
  const binding = { backend:"codex-headless", scenario:"issue-board.reset.v1", node: "test-node", head: tree.head, tree: "tree-123", checkout_id: tree.id,
    policy: { runtime: "native", container_engine: "podman", recording: "off", timeout_seconds: 300 } };
  const run = { id: "r1", backend: "codex-headless", status: "passed", binding, created: "2026-12-14T01:00:00Z" };
  let starts = 0;
  let fallback = false;
  const steps = ["seed","filter","clear","reload"].map((op,i)=>({
    op, items:i===1 ? 1 : 2, ok:true, elapsed_ms:10, dataHash:"abc"+i, status:"", owner:"",
    png:"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  }));
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    browser_enabled: true, default_thread_id: "parent", project_id: "ui-review", conversation_id: "kanban-agent:ui-review",
    threads: [{thread_id:"parent", title:"Orders", bucket:"active"}], counts:{}, child_activities:[],
  }}));
  await page.route("**/main-bot/checkouts*", route => route.fulfill({json: {
    default_id: tree.id, host: "test-node", worktrees: [tree], branches: [tree.branch],
  }}));
  await page.route("**/main-bot/threads/parent/team", route => route.fulfill({json:{members:[]}}));
  await page.route("**/main-bot/threads/parent/browser", async route => {
    const body = route.request().postDataJSON();
    switch(body.action) {
      case "preview": return route.fulfill({json: {...binding, scenario:body.scenario}});
      case "start":
        expect(body).toMatchObject({ binding, backend: run.backend, confirmed: true, checkout_id: tree.id });
        expect(body.request_id).toBeTruthy();
        starts++;
        return route.fulfill({json: run});
      case "read": return route.fulfill({json: {...run, status: fallback ? "fallback" : "failed", stale: true, digest: "sha256:receipt", attempts: fallback ? [
        {mode:"model",engine:"agent-browser",status:"blocked",reason:"Missing agent-browser",duration_ms:12},
        {mode:"fallback",engine:"playwright",status:"passed",duration_ms:40,steps},
        {mode:"independent",engine:"playwright",status:"passed",duration_ms:40,steps},
      ] : [
        {mode:"model",engine:"agent-browser",status:"failed",duration_ms:30,
          steps:[steps[0],steps[1],{...steps[2],ok:false,items:1}]},
        {mode:"fallback",engine:"playwright",status:"passed",duration_ms:40,steps},
      ]}});
      default: return route.fulfill({json: {enabled:true, runs:starts ? [run] : []}});
    }
  });
  await page.goto("/?project=ui-review&page=chat");
  await page.locator(".agent-attach-btn").click();
  await id("browser-open").click();
  await expect(id("browser-backend").locator('option[value="antigravity-headless"]')).toHaveJSProperty("disabled", true);
  await id("browser-scenario").selectOption("issue-board.persist.v1");
  await id("browser-preview").click();
  await expect(id("browser-checks")).toContainText("Verify identity, content and status");
  await id("browser-checks").getByRole("button", {name:"Cancel",exact:true}).click();
  await id("browser-scenario").selectOption("issue-board.reset.v1");
  await id("browser-preview").click();
  await expect(id("browser-checks")).toContainText("test-node");
  expect(starts).toBe(0);
  await id("browser-start").click();
  await expect(id("browser-read")).toBeVisible();
  await page.reload();
  if (!(await id("team-panel").isVisible())) {
    await id("mb-header-more-btn").click();
    await id("mb-menu-team").click();
  }
  await id("browser-read").click();
  await expect(page.locator(".zb-proof")).toContainText("Historical evidence only");
  const current=id("browser-current-step");
  await expect(current).toHaveText("Clear · Failed");
  await expect(id("browser-step").nth(2)).toHaveAttribute("aria-pressed","true");
  await id("browser-step").nth(1).click();
  await expect(current).toHaveText("Filter · Passed");
  await page.getByRole("button",{name:/Fallback · playwright/}).click();
  await expect(current).toHaveText("Reload · Passed");
  await page.setViewportSize({width:390,height:844});
  await page.getByRole("button",{name:/Model · agent-browser/}).click();
  await expect(current).toHaveText("Clear · Failed");
  await expect(page.locator(".zb-frame img")).toHaveAttribute("alt","Clear");
  expect(await page.locator(".zb-proof").evaluate(el=>el.scrollWidth-el.clientWidth)).toBe(0);
  await page.locator(".zb-proof").getByRole("button",{name:"Close",exact:true}).click();
  fallback = true;
  await id("browser-read").click();
  await expect(current).toHaveText("Reload · Passed");
  await expect(page.getByRole("button",{name:/Fallback · playwright/})).toHaveAttribute("aria-pressed","true");
  await expect(page.locator(".zb-fallback")).toContainText("No model actions ran");
  await page.getByRole("button",{name:/Model · agent-browser/}).click();
  await expect(page.locator(".zb-layout")).toContainText("No steps run");
  await expect(page.locator(".zb-frame")).toContainText("Missing agent-browser");
  expect(await page.locator(".zb-proof").evaluate(el=>el.scrollWidth-el.clientWidth)).toBe(0);
  expect(starts).toBe(1);
});
