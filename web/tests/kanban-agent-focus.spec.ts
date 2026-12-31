import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("Main Agent keeps a visible focus ring without shifting the composer while typing", async ({ page }) => {
  test.setTimeout(90_000);
  const { writes, errors } = await installUiFixture(page);
  await page.route("**/webchat/runtime**", route => route.fulfill({ json: {
    schema_version: "webchat-runtime.v1", project_id: "ui-review", conversation_id: "kanban:ui-review", thread_id: "main",
    capabilities: { actions: [], controls: [], native_steer: false, steer_fallback: "queue", completion_authority: true },
    turns: [], interactions: [], queue: [], threads: [], artifacts: [], messages: [],
    tool_catalog: { schema_version: "agent-tool-catalog.v1", digest: "fixture", surface: "kanban_agent", credentials_exposed: false, items: [] },
  } }));
  for (const [width, theme] of [[1440, "light"], [390, "dark"]] as const) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/?project=ui-review&page=board");
    await page.evaluate(value => { document.documentElement.dataset.theme = value; }, theme);
    if (width < 600) await page.getByRole("button", { name: "Open navigation" }).click();
    await page.getByRole("button", { name: "Chat", exact: true }).click({ timeout: 6000 });
    const composer = page.getByTestId("mb-composer");
    const input = composer.getByTestId("mb-composer-textarea");
    await expect(input).toBeVisible({ timeout: 30_000 });
    await expect(input).toBeEnabled();
    const settle = () => composer.evaluate(async node => {
      await Promise.all(node.getAnimations().map(animation => animation.finished));
    });
    await input.blur();
    const appearance = () => composer.evaluate(element => ({
      borderColor: getComputedStyle(element).borderColor,
      boxShadow: getComputedStyle(element).boxShadow,
    }));
    await settle();
    const idle = await appearance();
    const bounds = await composer.boundingBox();
    await input.focus();
    await expect(input).toBeFocused();
    await expect.poll(appearance).not.toEqual(idle);
    await settle();
    const previousStyle = await appearance();
    expect(previousStyle.boxShadow).not.toBe(idle.boxShadow);
    expect(await composer.boundingBox()).toEqual(bounds);
    await input.fill("Test message");
    await expect(input).toHaveValue("Test message");
    await expect(input).toHaveCSS("outline-style", "none");
    await expect(composer).toHaveCSS("border-color", previousStyle.borderColor);
    await expect(composer).toHaveCSS("box-shadow", previousStyle.boxShadow);
  }
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
