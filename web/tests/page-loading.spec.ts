import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("Inbox to Automations keeps native progress bars out of page loads", async ({ page }, info) => {
  const { errors } = await installUiFixture(page, { snapshot: { tasks: [] } });
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/projects/ui-review/integrations", async route => {
    await pending;
    await route.fulfill({ json: {
      project: "ui-review", connections: [], bindings: [], items: [], repositories: {}, audit: [], rules: [],
    } });
  });
  let offline = true;
  await page.route(/\/schedules(?:\?.*)?$/, async route => {
    await pending;
    if (offline) return route.fulfill({ status: 503, json: { detail: "Schedules offline" } });
    await route.fulfill({ json: {
      jobs: [], runs: [], run_count: 0, hours: Array(24).fill(0), scheduler: { available: true },
      errors: {}, bound: [], profiles: [], routes: [], templates: [], as_of: new Date().toISOString(),
    } });
  });
  // A lazy route can mount and remove its fallback between two locator checks.
  await page.addInitScript(() => {
    const observer = new MutationObserver(records => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node instanceof Element && (node.matches("progress:not([value])") || node.querySelector("progress:not([value])"))) {
            document.documentElement.dataset.sawLoadingBar = "true";
          }
        }
      }
    });
    observer.observe(document, { childList: true, subtree: true });
  });
  const rail = (name: string) => page.getByRole("button", { name, exact: true });
  await page.goto("/?project=ui-review&page=inbox");
  await expect(page.getByTestId("inbox-queue-item").first()).toBeVisible();
  await rail("Tasks").click();
  await expect(rail("Tasks")).toHaveAttribute("aria-current", "page");
  await rail("Work items").click();
  await expect(page.locator(".wi-results")).toBeVisible();
  await page.screenshot({ path: info.outputPath("work-items.png") });
  await expect(page.locator(".wi-results").getByRole("status")).toContainText("Loading work items");
  await rail("Automations").click();
  await expect(page.locator(".sc")).toBeVisible();
  await page.screenshot({ path: info.outputPath("automations.png") });
  await expect(page.locator(".sc").getByRole("status")).toContainText("Loading");
  await page.screenshot({ path: info.outputPath("slow-automations.png") });
  release();
  await expect(page.locator(".sc").getByRole("alert")).toContainText("Schedules offline");
  await expect(page.locator(".sc").getByRole("status")).toHaveCount(0);
  offline = false;
  await page.getByRole("button", { name: "Reload", exact: true }).click();
  await expect(page.locator(".sc-empty")).toContainText("No automations yet");
  await rail("Work items").click();
  await expect(page.getByText("No issues yet")).toBeVisible();
  await expect(page.locator(".wi-results").getByRole("status")).toHaveCount(0);
  await expect(page.locator("html")).not.toHaveAttribute("data-saw-loading-bar", "true");
  expect(errors).toEqual([]);
});
