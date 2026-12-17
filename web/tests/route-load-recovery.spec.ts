import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("a missing route module offers a manual reload without replaying writes", async ({ page }) => {
  const { writes } = await installUiFixture(page);
  let blocked = 0;
  await page.route(/\/(?:MainBotPage|ChannelPage)(?:-[^/]+\.js|\.tsx)(?:\?.*)?$/, async route => {
    if (blocked++ === 0) await route.abort("failed");
    else await route.continue();
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByRole("alert").filter({ hasText: "Could not load this view" })).toBeVisible();
  expect(blocked).toBe(1);
  await page.getByRole("button", { name: "Reload page" }).click();
  await expect(page.getByTestId("mb-composer-textarea")).toBeVisible();
  expect(new URL(page.url()).searchParams.get("page")).toBe("chat");
  expect(writes.filter(w => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
});
