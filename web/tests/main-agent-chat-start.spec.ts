import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "start" };

async function openNewChat(page: Page, language: "zh-CN" | "en") {
  await page.addInitScript(language => {
    localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language }));
  }, language);
  const fixture = await installUiFixture(page);
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...scope, default_thread_id: scope.thread_id, counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.goto("/?project=ui-review&page=chat");
  const start = page.getByTestId("mb-start-project");
  await expect(start).toHaveText("ZaoFu Studio");
  await expect(start.locator("img")).toHaveJSProperty("naturalWidth", 48);
  await expect(page.getByTestId("mb-start-actions")).toBeVisible();
  await expect(page.getByTestId("mb-starter-card")).toHaveCount(0);
  await expect(page.getByTestId("mb-welcome-canvas")).toHaveCount(0);
  await expect(page.locator(".mb-center-column")).not.toContainText(/ZaoFu Agent ·|L[1-4] ·|\$zf-committee/);
  return { ...fixture, start, draft: page.getByTestId("mb-composer-textarea"),
    suggestions: page.getByTestId("mb-start-actions"), composer: page.getByTestId("mb-composer") };
}

test("localized shortcuts only prefill an empty draft without moving the composer", async ({ page }, info) => {
  await page.setViewportSize({ width: 1440, height: 920 });
  const { draft, suggestions, composer, errors, writes } = await openNewChat(page, "zh-CN");
  await expect(draft).toHaveAttribute("placeholder", "描述任务，或直接提问…");
  await expect(page.getByRole("combobox", { name: "工作树" })).toBeVisible();
  const bounds = (await page.locator(".mb-center-column").boundingBox())!;
  const before = (await composer.boundingBox())!;
  expect(Math.abs(before.y + before.height / 2 - bounds.y - bounds.height / 2)).toBeLessThan(70);
  await page.screenshot({ path: info.outputPath("chat-start-zh.png") });
  const choices = suggestions.getByRole("button");
  await expect(choices).toHaveText(["了解项目", "评审改动", "拆解需求", "讨论方案"]);
  for (const [i, pattern] of [/主要模块和入口/, /未提交的改动/, /验收标准/, /^\$zf-committee 请/].entries()) {
    await choices.nth(i).click();
    await expect(draft).toBeFocused();
    await expect(draft).toHaveValue(pattern);
    await expect(suggestions).toBeHidden();
    await draft.fill("");
  }
  await draft.fill("请保留我的草稿");
  await expect(suggestions).toBeHidden();
  expect(Math.abs((await composer.boundingBox())!.y - before.y)).toBeLessThan(3);
  await page.getByTestId("mb-permission-trigger").click();
  await expect(draft).toHaveValue("请保留我的草稿");
  await page.keyboard.press("Escape");
  await draft.fill("");
  await composer.locator('input[type="file"]').setInputFiles("package.json");
  const chips = page.getByTestId("mb-composer-chips");
  await expect(chips).toContainText("package.json");
  await expect(suggestions).toBeHidden();
  await chips.getByRole("button").click();
  await expect(suggestions).toBeVisible();
  await page.getByRole("button", { name: "/ 命令", exact: true }).click();
  await expect(draft).toHaveValue("/");
  await draft.fill("");
  await page.getByRole("button", { name: "@ 文件", exact: true }).click();
  await expect(draft).toHaveValue("@");
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

test("narrow English start keeps the same draft input after the first message", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { start, draft, suggestions, composer, errors, writes } = await openNewChat(page, "en");
  await expect(suggestions.getByRole("button")).toHaveText(["Explore project", "Review changes", "Plan a task", "Discuss options"]);
  expect(await suggestions.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath("chat-start-en-mobile.png") });
  const original = await draft.elementHandle();
  await suggestions.getByRole("button", { name: "Explore project" }).click();
  await expect(draft).toHaveValue(/^Walk me through/);
  const content = await draft.inputValue();
  expect(writes).toEqual([]);
  await page.route("**/webchat/runtime?**", route => route.fulfill({ json: {
    ...scope, messages: [{ role: "user", message_id: "q", content, created_at: "2026-12-14T01:00:00Z" }],
    turns: [], interactions: [], queue: [], threads: [], artifacts: [], turn_parts: {},
  } }));
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => writes.find(item => item.path.endsWith("/chat-orchestrator"))?.body.payload)
    .toMatchObject({ message: content });
  await expect(page.getByTestId("mb-timeline")).toContainText(content);
  await expect(start).toHaveCount(0);
  await expect(suggestions).toHaveCount(0);
  expect(await draft.evaluate((el, previous) => el === previous, original)).toBe(true);
  const bounds = (await page.locator(".mb-center-column").boundingBox())!;
  expect((await composer.boundingBox())!.y).toBeGreaterThan(bounds.y + bounds.height / 2);
  expect(errors).toEqual([]);
});

test("short windows keep permissions and the full command list reachable", async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 580 });
  const { draft, errors, writes } = await openNewChat(page, "en");
  await page.route("**/main-bot/skills-commands?**", route => route.fulfill({ json: {
    skills: [], commands: Array.from({ length: 8 }, (_, i) => ({ name: `/command${i}`, description: "Command" })),
  } }));
  await page.getByTestId("mb-permission-trigger").click();
  await expect(page.getByRole("dialog", { name: "Permissions" })).toBeInViewport({ ratio: 1 });
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "/ Commands", exact: true }).click();
  const menu = page.getByTestId("mb-autocomplete-popover");
  await expect(menu).toBeInViewport({ ratio: 1 });
  await menu.getByRole("option").last().click();
  await expect(draft).toHaveValue("/command7 ");
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});
