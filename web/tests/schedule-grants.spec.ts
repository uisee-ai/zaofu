import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

test("Agent permission follows the preview and cannot be carried across changes", async ({ page }, info) => {
  const { errors } = await installUiFixture(page);
  await page.route("**/main-bot/providers", route => route.fulfill({ json: { providers: [
    { id: "codex-headless", available: true, login: "authenticated" },
    { id: "claude-headless", available: false, reasons: { chat: "login_required" } },
  ] } }));
  await page.route("**/main-bot/model-catalog?*", route => route.fulfill({ json: {
    backend: "codex-headless", models: [
      { model: "test-codex", label: "Test Codex", efforts: ["low", "high"], default_effort: "high" },
    ], session_defaults: { effort: "high" },
  } }));
  const writes: unknown[] = [];
  await page.route(/\/schedules(?:\?.*)?$/, route => {
    const req = route.request();
    if (req.method() === "POST") {
      const body = req.postDataJSON();
      if (body.operation === "preview") {
        return route.fulfill({ json: { job: body.job, next: [], agent_digest: body.job.agent?.effort } });
      }
      writes.push(body);
      return route.fulfill({ json: { job: { ...body.job, id: "demo", revision: 1 } } });
    }
    return route.fulfill({ json: {
      jobs: [], runs: [], run_count: 0, hours: Array(24).fill(0), follows: [], templates: [], routes: [],
      errors: {}, bound: [], profiles: [], writable: true, enabled: true, scheduler: { available: true },
      task_grants: true, policy: "current", as_of: new Date().toISOString(),
    } });
  });
  await page.goto("/?project=ui-review&page=automations");
  await page.getByRole("button", { name: "New schedule" }).click();
  const drawer = page.locator("dialog.sc-drawer");
  const input = (name: string) => drawer.locator(`[name="${name}"]`);
  const button = (name: string) => drawer.getByRole("button", { name, exact: true });
  await drawer.getByRole("button", { name: /^(Agent tasks|Prompts)$/ }).click();
  await input("name").fill("Daily note");
  await input("provider").selectOption("codex");
  await expect(input("provider").locator('[value="claude"]')).toHaveJSProperty("disabled", true);
  await input("model").selectOption("test-codex");
  await expect(input("effort")).toHaveValue("high");
  await expect(input("max_runs")).toHaveValue("1");
  await input("prompt").fill("Summarize this project");
  await input("mode").selectOption("manual");
  await button("Review changes").click();
  await expect(button("Save")).toBeDisabled();
  await expect(button("Save & run")).toBeDisabled();
  await input("authorize_agent").check();
  await input("effort").selectOption("low");
  await button("Review changes").click();
  await expect(button("Save")).toBeDisabled();
  await expect(input("authorize_agent")).not.toBeChecked();
  expect(writes).toEqual([]);
  await page.setViewportSize({ width: 390, height: 844 });
  await input("authorize_agent").check();
  await expect(button("Save")).toBeEnabled();
  expect(await drawer.evaluate(d => d.scrollWidth - d.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: info.outputPath("grant-mobile.png") });
  await button("Save").click();
  await expect(drawer).toHaveCount(0);
  expect(writes).toEqual([expect.objectContaining({
    operation: "save", authorize_agent: "low", policy: "current",
    job: expect.objectContaining({ agent: expect.objectContaining({ provider: "codex", effort: "low" }) }),
  })]);
  expect(errors).toEqual([]);
});


test("Inbox keeps schedule notifications out of decisions and links to their execution", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  let reads = 0;
  await page.route("**/schedules?notices=true", route => {
    expect(route.request().method()).toBe("GET");
    reads++;
    return route.fulfill({ json: { total: 1, notices: [{
      name: "Account summary", status: "completed", occurrence: "notice-1", delivery_event_id: "evt-notice",
      finished_at: "2026-12-15T05:00:00Z",
    }] } });
  });
  await page.goto("/?project=ui-review&page=inbox");
  const notice = page.locator(".operator-inbox-mode").getByRole("button", { name: "Automations" });
  await expect(notice).toBeVisible();
  expect(reads).toBe(0);
  await expect(page.getByText("Account summary")).toHaveCount(0);
  await notice.click();
  const dialog = page.getByRole("dialog", { name: "Automation notifications" });
  await expect(dialog).toContainText("Account summary");
  await expect(dialog).toContainText("evt-notice");
  await expect(dialog.getByRole("link")).toHaveAttribute("href", "?project=ui-review&page=automations&occurrence=notice-1");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  expect(reads).toBe(1);
  expect(errors).toEqual([]);
});
