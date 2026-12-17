import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const kimi = "kimi-k2.8-code";
const gpt = "gpt-6-astra";

test.beforeEach(async ({ page }) => {
  await installUiFixture(page, { snapshot: { runtime: { mode: "live", live: true,
    actions: { mutation_enabled: true, allowed: ["chat-orchestrator", "terminal-session-create", "channel-update-member-permission"] },
    web_session: { mode: "local_trusted", actions_enabled: true },
    agent_surface: { configured_backend: "claude-headless", model_clients: ["claude-code", "codex"], permission_profile: "read_only", allowed_actions: ["chat-orchestrator"],
      backends: [{ id: "claude-headless", title: "Claude", available: true, source: "headless" }] },
  } } });
  await page.route("**/webchat/model-catalog**", route => route.fulfill({ json: {
    backend: "claude-headless", session_defaults: { model: kimi, effort: null, source: "runtime_profile" },
    models: [kimi, gpt].map(model => ({ model, label: model, default: model === kimi, efforts: [], default_effort: "" })),
  } }));
});

for (const width of [1280, 390]) {
  test(`Claude Kanban shows the Profile default and retains a selected model at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 720 });
    await page.goto("/?project=ui-review&page=board&task=UI-101");
    const chat = page.getByRole("region", { name: "Task conversation" });
    const trigger = chat.getByRole("button", { name: "Model and thinking effort" });
    await expect(trigger).toContainText(kimi);
    await trigger.click();
    const menu = chat.getByRole("dialog", { name: "Model and thinking effort" });
    await menu.getByRole("button", { name: "Choose model" }).click();
    await menu.getByRole("button", { name: gpt }).click();
    await expect(trigger).toContainText(gpt);
    await page.keyboard.press("Escape");
    await expect(menu).toBeHidden();
    await expect(trigger).toBeFocused();
    await page.reload();
    await expect(trigger).toContainText(gpt);
  });
}

test("Web Terminal sends the selected model and shows a budget refusal", async ({ page }) => {
  let requested = "";
  await page.route("**/terminal-sessions", route => {
    if (route.request().method() === "POST") {
      requested = route.request().postDataJSON().model;
      return route.fulfill({ status: 403, json: { reason: "user_budget_not_configured" } });
    }
    return route.fulfill({ json: { enabled: true, backend: "herdr", allowed_providers: ["codex"], model_clients: ["codex"],
      capability: { available: true, version: "fixture" }, sessions: [] } });
  });
  await page.goto("/?project=ui-review&page=board");
  await page.getByRole("button", { name: "Toggle Terminal" }).click();
  const drawer = page.getByRole("complementary", { name: "Coding Agent Terminal" });
  await drawer.getByRole("button", { name: "New terminal", exact: true }).click();
  await drawer.getByRole("combobox", { name: "codex model" }).selectOption(gpt);
  await drawer.getByRole("button", { name: "New Codex terminal" }).click();
  await expect.poll(() => requested).toBe(gpt);
  await expect(drawer.getByText("user_budget_not_configured").first()).toBeVisible();
});

test("a Channel member can change model without changing permissions", async ({ page }) => {
  const channel = "ch-model-qa";
  const detail = { channel_id: channel, name: "QA", status: "open", discussion: {}, messages: [], members: [
    { member_id: "analyst", display_name: "Analyst", provider: "claude-code", backend: "claude-headless",
      member_type: "agent", status: "active", permission_profile: "read_only" },
  ] };
  await page.route("**/api/projects/*/channels**", route => route.fulfill({ json:
    new URL(route.request().url()).pathname.endsWith("/channels") ? { channels: [detail] } : detail }));
  await page.goto("/?project=ui-review&page=channels&channel=" + channel);
  await page.getByTestId("channel-header-members").click();
  await page.getByTitle("Actions for Analyst").click();
  await page.getByRole("combobox", { name: "claude-code model" }).selectOption(gpt);
  const post = page.waitForRequest(request => request.method() === "POST" && request.postData()?.includes(gpt) === true);
  await page.getByRole("button", { name: "Set member model" }).click();
  const body = (await post).postDataJSON();
  expect(JSON.stringify(body)).toContain("analyst");
  expect(JSON.stringify(body)).not.toContain("permission_profile");
});
