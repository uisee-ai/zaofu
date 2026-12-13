import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 603, height: 823 }, locale: "en-US" });

test("narrow chat retains its draft across context, threads and desktop resize", async ({ page }, info) => {
  await installUiFixture(page);
  await page.route("**/main-bot/overview*", r => r.fulfill({ json: {
    project_id: "ui-review", default_thread_id: "orders", conversation_id: "kanban-agent:ui-review",
    threads: [], counts: {}, child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/*/recovery*", r => r.fulfill({ json: {
    thread_id: "orders", pending: [], runs: [], workers: [], requirements: [], reviews: [], ci: [],
  } }));
  await page.goto("/?project=ui-review&page=chat");
  const panel = page.getByTestId("mb-right-surface");
  const sidebar = page.getByTestId("mb-sidebar");
  const composer = page.getByRole("textbox", { name: "Message ZaoFu" });
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  await composer.fill("Check ORDER-243");
  await button("Open context panel").click();
  await expect(panel).toBeVisible();
  await page.getByTestId("mb-surface-tab-operations").click();
  await page.getByTestId("mb-pane-operations").getByRole("button", { name: "Evidence" }).click();
  await expect(page.getByTestId("mb-evidence")).toBeVisible();
  await page.screenshot({ path: info.outputPath("narrow-operations.png") });
  await page.keyboard.press("Escape");
  await expect(panel).not.toBeVisible();
  await expect(composer).toHaveValue("Check ORDER-243");
  await button("Show thread sidebar").click();
  await expect(sidebar).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sidebar).not.toBeVisible();
  await page.setViewportSize({ width: 390, height: 790 });
  await button("Open context panel").click();
  await page.getByTestId("mb-surface-tab-diff").click();
  await expect(page.getByTestId("mb-pane-diff")).toBeVisible();
  await panel.getByRole("button", { name: "Close context panel" }).click();
  await expect(composer).toHaveValue("Check ORDER-243");
  await page.setViewportSize({ width: 1440, height: 960 });
  await expect(sidebar).toBeVisible();
  await button("Open context panel").click();
  await expect(panel).toBeVisible();
  await expect(composer).toBeVisible();
  await page.setViewportSize({ width: 603, height: 823 });
  await expect(sidebar).not.toBeVisible();
  await expect(panel).toBeVisible();
  await panel.getByRole("button", { name: "Close context panel" }).click();
  await expect(composer).toHaveValue("Check ORDER-243");
});
