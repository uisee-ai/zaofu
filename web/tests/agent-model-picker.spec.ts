import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

async function openAgent(page: Page, running = false) {
  const fixture = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/model-catalog?**", (route) => {
    const backend = new URL(route.request().url()).searchParams.get("backend");
    const labels = backend === "codex-headless" ? ["GPT-6.2-Sol", "GPT-6.2-Astra", "GPT-6.1 Terra", "GPT-6.1-Sol", "GPT-6-Astra", "GPT-6-Luna", "GPT-6"] : ["Gemini Neon", "Gemini Carbon"];
    return route.fulfill({ json: { backend, models: labels.map((label, i) => ({
      model: label.toLowerCase().replaceAll(" ", "-"), label, default: i === 0,
      default_effort: "medium", efforts: i === 1 ? ["low", "high"] : ["low", "medium", "high", "xhigh"],
    })) } });
  });
  if (running) await page.route("**/webchat/runtime?**", async (route) => {
    await route.fulfill({ json: {
      capabilities: { native_steer: true }, turns: [{ turn_id: "running-turn", state: "running", backend: "codex-headless" }],
      messages: [], interactions: [], queue: [], threads: [], artifacts: [],
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("agent-model-picker")).toContainText("GPT-6.2-Sol");
  return fixture;
}

test("one picker browses agents, favorites a model and dispatches the selected model and effort", async ({ page }, info) => {
  const { writes, errors } = await openAgent(page);
  const trigger = page.getByTestId("agent-model-picker");
  const attach = page.getByRole("button", { name: "Attach file" });
  await expect(page.getByRole("button", { name: "Agent", exact: true })).toHaveAttribute("aria-current", "page");
  expect((await attach.boundingBox())!.x).toBeLessThan((await trigger.boundingBox())!.x);
  const chooser = page.waitForEvent("filechooser");
  await attach.click();
  await (await chooser).setFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("Review notes") });
  await expect(page.getByTestId("mb-composer-chips")).toContainText("notes.txt");

  await trigger.click();
  const panel = page.getByRole("dialog", { name: "Choose agent and model" });
  await expect(panel.getByRole("button", { name: "Show more" })).toBeVisible();
  await panel.getByRole("button", { name: "Show more" }).click();
  await expect(panel.getByRole("button", { name: "Codex · GPT-6", exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath("agent-picker-desktop.png") });
  await panel.getByRole("button", { name: "Antigravity", exact: true }).click();
  await panel.getByRole("textbox", { name: "Search models" }).fill("carbon");
  await panel.getByRole("button", { name: "Favorite model · Gemini Carbon" }).click();
  await page.keyboard.press("Escape");
  await expect(trigger).toContainText("GPT-6.2-Sol");
  await trigger.click();
  await panel.getByRole("button", { name: "Favorites", exact: true }).click();
  await panel.getByRole("button", { name: "Antigravity · Gemini Carbon" }).click();
  await expect(panel.getByRole("button", { name: "Medium", exact: true })).toHaveCount(0);
  await panel.getByRole("button", { name: "High", exact: true }).click();
  await expect(trigger).toContainText("Gemini Carbon");
  await expect(trigger).toContainText("High");

  await page.getByTestId("mb-composer-textarea").fill("Review this change");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect.poll(() => writes.find((w) => w.path.endsWith("/chat-orchestrator"))?.body.payload).toMatchObject({
    backend: "antigravity-headless", model: "gemini-carbon", reasoning_effort: "high", thinking_level: "high",
  });
  expect(errors).toEqual([]);
});

test("compact composer leaves stop and queue visible and places steering under More", async ({ page }) => {
  const { writes } = await openAgent(page, true);
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  await expect(page.getByTestId("mb-queue-btn")).toBeVisible();
  await expect(page.getByTestId("mb-steer-btn")).toHaveCount(0);
  await page.getByRole("button", { name: "More actions" }).click();
  await expect(page.getByTestId("mb-steer-btn")).toBeDisabled();
  await expect(page.getByRole("button", { name: "Secret vault" })).toBeVisible();
  await page.getByRole("button", { name: /Context usage/ }).click();
  await expect(page.getByTestId("mb-quick-compact-btn")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("mb-composer-textarea").fill("Review the tests first");
  await page.getByRole("button", { name: "More actions" }).click();
  await page.getByTestId("mb-steer-btn").click();
  await expect.poll(() => writes.find((w) => w.path.includes("running-turn"))?.body).toMatchObject({
    operation: "steer", message: "Review the tests first",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("agent-model-picker").click();
  const bounds = await page.getByRole("dialog", { name: "Choose agent and model" }).boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
});
