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
      capabilities: { native_steer: true }, turns: [{ turn_id: "running-turn", current_attempt_id: "live", state: "running", backend: "codex-headless" }],
      messages: [], interactions: [], queue: [], threads: [], artifacts: [],
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("agent-model-picker")).toContainText("GPT-6.2-Sol");
  return fixture;
}

test("Harness retains the project's Codex while signed out, then rechecks without losing the draft", async ({ page }, info) => {
  const { writes, errors } = await installUiFixture(page);
  await page.route("**/workspace/onboarding", route => route.fulfill({ json: {
    completed: true, show_welcome: false, primary_backend: "claude-code",
  } }));
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", default_thread_id: "test-thread", threads: [], counts: {}, child_activities: [],
  } }));
  let signedIn = false;
  await page.route("**/main-bot/providers", route => route.fulfill({ json: { default_backend: "codex-headless", providers: [
    { id: "claude-headless", available: true },
    { id: "codex-headless", available: signedIn, reasons: { chat: signedIn ? "" : "login_required" } },
  ] } }));
  await page.route("**/main-bot/model-catalog?**", route => {
    const backend = new URL(route.request().url()).searchParams.get("backend");
    return route.fulfill({ json: { backend, models: [{ model: "test", label: backend === "codex-headless" ? "Codex test" : "Claude test", efforts: [] }] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const trigger = page.getByTestId("agent-model-picker");
  await expect(trigger).toContainText("Codex · Sign in required");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Keep this draft");
  await expect(page.getByTestId("mb-send-btn")).toBeDisabled();
  await draft.press("Enter");
  await trigger.click();
  const panel = page.getByRole("dialog", { name: "Choose agent and model" });
  const codex = panel.getByRole("button", { name: "Codex · Sign in required" });
  await expect(codex).toBeDisabled();
  await expect(codex).toContainText("Codex");
  await expect(codex).toHaveAttribute("aria-pressed", "true");
  await expect(panel.getByText("Use agent default")).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "Claude", exact: true })).toBeEnabled();
  await panel.screenshot({ path: info.outputPath("codex-signed-out.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await panel.screenshot({ path: info.outputPath("codex-signed-out-mobile.png") });
  signedIn = true;
  await panel.getByRole("button", { name: "Check again" }).click();
  await expect(trigger).toContainText("Codex test");
  await page.keyboard.press("Escape");
  await expect(draft).toHaveValue("Keep this draft");
  await expect(page.getByTestId("mb-send-btn")).toBeEnabled();
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

for (const [primary, workspace, label] of [
  ["claude-headless", "codex", "Claude"],
  ["codex-headless", "claude-code", "Codex"],
]) {
  test(`new chats use the project ${label} primary for the catalog and first message`, async ({ page }) => {
    const { writes, errors } = await installUiFixture(page);
    await page.route("**/workspace/onboarding", route => route.fulfill({ json: {
      completed: true, show_welcome: false, primary_backend: workspace,
    } }));
    await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
      project_id: "ui-review", default_thread_id: "kanban:ui-review", counts: {}, threads: [], child_activities: [],
    } }));
    await page.route("**/main-bot/providers", route => route.fulfill({ json: {
      default_backend: primary,
      providers: ["codex-headless", "claude-headless"].map(id => ({ id, available: true })),
    } }));
    const catalogs = new Set<string>();
    await page.route("**/main-bot/model-catalog?**", route => {
      const backend = new URL(route.request().url()).searchParams.get("backend") || "";
      catalogs.add(backend);
      return route.fulfill({ json: { backend, models: [{ model: backend + "-test", label: "Test", efforts: [] }] } });
    });
    await page.goto("/?project=ui-review&page=chat");
    await expect(page.getByTestId("agent-model-picker")).toHaveAccessibleName(new RegExp(label + " · Test"));
    expect([...catalogs]).toEqual([primary]);
    await page.getByTestId("mb-composer-textarea").fill("Hello");
    await page.getByTestId("mb-send-btn").click();
    await expect.poll(() => writes.find(w => w.path.endsWith("/chat-orchestrator"))?.body.payload)
      .toMatchObject({ backend: primary, model: primary + "-test" });
    expect(errors).toEqual([]);
  });
}

test("new chats inherit the saved primary, existing threads keep their last assistant and manual choice", async ({ page }) => {
  const { writes, errors } = await installUiFixture(page);
  let primary = "codex";
  let latest = "";
  let failed = false;
  await page.route("**/api/web-session", route => route.fulfill({ json: { mode: "controller_session", actions_enabled: true } }));
  await page.route("**/workspace/onboarding", route => {
    if (route.request().method() === "POST") primary = route.request().postDataJSON().primary_backend;
    return route.fulfill({ json: {
      completed: true, show_welcome: false, primary_backend: primary,
      backends: ["codex", "qoder"].map(id => ({ id, detected: true })), preflight: [],
    } });
  });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", default_thread_id: "orders", counts: {}, child_activities: [],
    threads: [{ thread_id: "orders", bucket: "active", title: "Orders", latest_backend: latest }],
  } }));
  await page.route("**/main-bot/providers", route => failed ? route.fulfill({ status: 503, json: {} }) :
    route.fulfill({ json: { default_backend: latest ? "qoder-headless" : "",
      providers: ["codex", "qoder", "claude"].map(id => ({ id: id + "-headless", available: true })) } }));
  await page.route("**/main-bot/model-catalog?**", route => {
    const backend = new URL(route.request().url()).searchParams.get("backend");
    return route.fulfill({ json: { backend, models: [{ model: "test", label: "Test", efforts: [] }] } });
  });
  await page.goto("/?project=ui-review&page=chat&setup=providers");
  await page.getByTestId("welcome-assistant").selectOption("qoder");
  await page.getByTestId("welcome-finish").click();
  const trigger = page.getByTestId("agent-model-picker");
  await expect(trigger).toHaveAccessibleName(/Qoder · Test/);
  expect(primary).toBe("qoder");
  latest = "claude-headless";
  await page.goto("/?project=ui-review&page=chat");
  await expect(trigger).toHaveAccessibleName(/Claude · Test/);
  await trigger.click();
  await page.getByRole("button", { name: "Codex", exact: true }).click();
  await page.getByRole("button", { name: "Codex · Test", exact: true }).click();
  failed = true;
  await page.reload();
  await expect(trigger).toHaveAccessibleName(/Codex · Could not check providers/);
  await page.getByTestId("mb-composer-textarea").fill("Draft");
  await expect(page.getByTestId("mb-send-btn")).toBeDisabled();
  failed = false;
  await trigger.click();
  await expect(trigger).toHaveAccessibleName(/Codex · Test/);
  expect({ writes, errors }).toEqual({ writes: [], errors: [] });
});

test("one picker browses agents, favorites a model and dispatches the selected model and effort", async ({ page }, info) => {
  const { writes, errors } = await openAgent(page);
  const trigger = page.getByTestId("agent-model-picker");
  const add = page.getByRole("button", { name: "Add to message" });
  const shield = page.getByTestId("mb-permission-trigger");
  await expect(page.getByRole("button", { name: "Chat", exact: true })).toHaveAttribute("aria-current", "page");
  const ring = page.getByRole("button", { name: "Context usage" });
  const send = page.getByTestId("mb-send-btn");
  const positions = await Promise.all([add, shield, trigger, ring, send].map(async (item) => (await item.boundingBox())!.x));
  expect(positions).toEqual([...positions].sort((a, b) => a - b));
  await expect(page.locator(".mb-control-bar")).toHaveCSS("border-top-width", "0px");
  await shield.click();
  const permissions = page.getByTestId("mb-permission-select");
  await expect(page.getByRole("dialog", { name: "Choose agent and model" })).toHaveCount(0);
  await page.getByRole("dialog", { name: "Permissions" }).getByRole("button", { name: "Full Access" }).click();
  await expect(shield).toBeFocused();
  await expect(shield).toHaveAccessibleName("Permissions · Full Access");
  await add.click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Attach file" }).click();
  await (await chooser).setFiles({ name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("Review notes") });
  await expect(page.getByTestId("mb-composer-chips")).toContainText("notes.txt");

  await trigger.click();
  const panel = page.getByRole("dialog", { name: "Choose agent and model" });
  await expect(permissions).toHaveValue("full");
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
    backend: "antigravity-headless", model: "gemini-carbon", reasoning_effort: "high", thinking_level: "high", permission_profile: "workspace_writer",
  });
  expect(errors).toEqual([]);
});

test("text-only sends require native support and stay restricted on an agent change", async ({ page }) => {
  const { writes } = await openAgent(page);
  await page.route("**/main-bot/providers", route => route.fulfill({ json: { providers: [
    { id: "codex-headless", available: true, text_only: false },
    { id: "claude-headless", available: true, text_only: true },
  ] } }));
  const picker = page.getByTestId("agent-model-picker");
  const tier = page.getByTestId("mb-permission-select");
  const input = page.getByTestId("mb-composer-textarea");
  await picker.click();
  await expect(tier.locator('option[value="text"]')).toHaveJSProperty("disabled", true);
  await page.getByRole("button", { name: "Claude", exact: true }).click();
  await page.getByRole("button", { name: "Claude · Gemini Neon", exact: true }).click();
  await tier.selectOption("text");
  await page.keyboard.press("Escape");
  await input.fill("A single question");
  await page.getByTestId("mb-send-btn").click();
  const sent = () => writes.filter(w => w.path.endsWith("/chat-orchestrator"));
  await expect.poll(() => sent()[0]?.body.payload).toMatchObject({
    backend: "claude-headless", text_only: true, permission_profile: "read_only",
  });
  await picker.click();
  await page.getByRole("button", { name: "Codex", exact: true }).click();
  await page.getByRole("button", { name: "Codex · GPT-6.2-Sol", exact: true }).click();
  await expect(tier).toHaveValue("text");
  await page.keyboard.press("Escape");
  await input.fill("Do not promote this message");
  await page.getByTestId("mb-send-btn").click();
  await expect(page.getByText("Text only is unavailable for this agent.", { exact: true })).toBeVisible();
  expect(sent()).toHaveLength(1);
});

test("local reload restores this chat's model, effort and Plan without a verified Gateway identity", async ({ page }) => {
  await openAgent(page);
  const picker = page.getByTestId("agent-model-picker");
  const tier = page.getByTestId("mb-permission-select");
  await picker.click();
  await tier.selectOption("plan");
  await page.getByRole("button", {name: "Codex · GPT-6.2-Astra", exact: true}).click();
  await page.getByRole("button", {name: "High", exact: true}).click();
  await page.reload();
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Astra · high/);
  await picker.click();
  await expect(tier).toHaveValue("plan");
  await tier.selectOption("full");
  await page.reload();
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Astra · high/);
  await picker.click();
  await expect(tier).toHaveValue("ask");
});

test("switching providers and models restores this chat's selected effort", async ({ page }) => {
  await openAgent(page);
  const picker = page.getByTestId("agent-model-picker");
  const panel = page.locator(".agent-picker-panel");
  const pick = async (agent: string, name: string, effort?: string) => {
    await picker.click();
    await panel.getByRole("button", {name:agent, exact:true}).click();
    await panel.getByRole("button", {name:agent + " · " + name, exact:true}).click();
    if (effort) await panel.getByRole("button", {name:effort, exact:true}).click();
    else await page.keyboard.press("Escape");
  };
  await pick("Codex","GPT-6.2-Astra","High");
  await pick("Codex","GPT-6.2-Sol","Low");
  await pick("Antigravity","Gemini Carbon","Low");
  await page.reload();
  await expect(picker).toHaveAccessibleName(/Gemini Carbon · low/);
  await pick("Codex","GPT-6.2-Astra");
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Astra · high/);
  await page.reload();
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Astra · high/);
  await pick("Codex","GPT-6.2-Sol");
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Sol · low/);
});

test("a retired reasoning tier falls back visibly without changing Plan", async ({ page }) => {
  await openAgent(page);
  const picker = page.getByTestId("agent-model-picker");
  await picker.click();
  await page.getByTestId("mb-permission-select").selectOption("plan");
  await page.getByRole("button", {name:"Codex · GPT-6.2-Astra", exact:true}).click();
  await page.getByRole("button", {name:"High", exact:true}).click();
  await page.route("**/main-bot/model-catalog?**", route =>
    new URL(route.request().url()).searchParams.get("backend") !== "codex-headless" ? route.fallback() :
      route.fulfill({json:{backend:"codex-headless", models:[{
        label:"GPT-6.2-Astra", model:"gpt-6.2-astra", default:true, efforts:["low"], default_effort:"low",
      }]}}));
  await page.reload();
  await expect(picker).toHaveAccessibleName(/GPT-6.2-Astra · low/);
  await picker.click();
  await expect(page.getByTestId("effort-fallback")).toBeVisible();
  await expect(page.getByTestId("mb-permission-select")).toHaveValue("plan");
  await page.getByRole("button", {name:"Low", exact:true}).click();
  await picker.click();
  await expect(page.getByTestId("effort-fallback")).toHaveCount(0);
});

test("requirements append to the current draft without starting a turn", async ({page}) => {
  const {writes} = await openAgent(page);
  const box = page.getByTestId("mb-composer-textarea");
  await box.fill("Reset filters");
  await page.getByRole("button", {name:"Add to message", exact:true}).click();
  await page.getByTestId("brief-open").click();
  const form = page.getByTestId("brief-form");
  await form.getByLabel("Users").fill("Operators");
  await form.getByLabel("Acceptance criteria").fill("Clear both selects");
  await form.getByRole("button", {name:"Add to draft"}).click();
  const expected = "Reset filters\n\n- Users · Operators\n- Acceptance criteria · Clear both selects";
  await expect(box).toHaveValue(expected);
  await page.reload();
  await expect(box).toHaveValue(expected);
  await box.fill("");
  await page.reload();
  await expect(box).toHaveValue("");
  expect(writes.filter(item=>item.path.includes("chat-orchestrator"))).toHaveLength(0);
});

test("compact composer changes the primary action and keeps steering out of Add", async ({ page }) => {
  const { writes } = await openAgent(page, true);
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  await expect(page.getByTestId("mb-queue-btn")).toHaveCount(0);
  await expect(page.getByTestId("mb-steer-btn")).toHaveCount(0);
  await page.getByRole("button", { name: "Add to message" }).click();
  await expect(page.getByTestId("mb-steer-btn")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Attach credential reference" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Secret vault" })).toHaveCount(0);
  await page.getByRole("button", { name: /Context usage/ }).click();
  await expect(page.getByTestId("mb-quick-compact-btn")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByTestId("mb-composer-textarea").fill("Review the tests first");
  await expect(page.getByTestId("mb-stop-btn")).toHaveCount(0);
  await expect(page.getByTestId("mb-queue-btn")).toBeVisible();
  await page.keyboard.down("Control");
  await page.getByTestId("mb-steer-btn").click();
  await page.keyboard.up("Control");
  await expect.poll(() => writes.find((w) => w.path.includes("running-turn"))?.body).toMatchObject({
    operation: "steer", message: "Review the tests first",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByTestId("agent-model-picker").click();
  const bounds = await page.getByRole("dialog", { name: "Choose agent and model" }).boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
});

test("drafts reopen from the palette and only an opaque credential reference enters chat", async ({ page }) => {
  const { writes } = await openAgent(page);
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Review after lunch");
  await draft.press("Control+s");
  await expect(draft).toHaveValue("");
  await page.keyboard.press("Control+k");
  await page.getByRole("button", { name: "Prompt stash", exact: true }).click();
  await page.getByTestId("mb-stash-popover").getByRole("button", { name: "Review after lunch" }).click();
  await expect(draft).toHaveValue("Review after lunch");

  const reference = "secret-ref:0123456789abcdef0123456789abcdef";
  await page.route("**/main-bot/secrets", (route) => route.fulfill({ status: 201, json: { secret_ref: reference } }));
  await page.goto("/?project=ui-review&page=settings&settings=credentials");
  await page.getByLabel("Credential name").fill("demo");
  await page.getByLabel("Credential value").fill("fixture value");
  await page.getByRole("button", { name: "Save credential" }).click();
  await expect(page.getByLabel("Credential reference")).toHaveValue(reference);
  await expect(page.getByLabel("Credential value")).toHaveValue("");
  await page.getByRole("button", { name: "Chat", exact: true }).click();
  await expect(draft).toHaveValue("Review after lunch");
  await draft.fill("");
  await page.getByRole("button", { name: "Add to message" }).click();
  await page.getByRole("button", { name: "Attach credential reference" }).click();
  await page.getByLabel("Credential reference").fill("fixture value");
  await expect(page.getByRole("button", { name: "Attach reference" })).toBeDisabled();
  await page.getByLabel("Credential reference").fill(reference);
  await page.getByRole("button", { name: "Attach reference" }).click();
  await expect(page.getByTestId("mb-composer-chips")).toContainText("Credential");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect.poll(() => writes.find((w) => w.path.endsWith("/chat-orchestrator"))?.body.payload)
    .toMatchObject({ message: `Secret reference (Credential): ${reference}` });
});

test("selecting a worktree binds the branch label, persists across reload, and routes the next message", async ({ page }) => {
  const { writes } = await openAgent(page);
  const bar = page.getByRole("group", { name: "Git workspace" });
  const worktree = bar.getByRole("combobox", { name: "Worktree" });
  const branch = bar.getByRole("button", { name: /^Branch ·/ });
  await expect(branch).toHaveText("main");
  await worktree.selectOption("linked");
  await expect(branch).toHaveText("feature");
  await page.reload();
  await expect(worktree).toHaveValue("linked");
  await expect(branch).toHaveText("feature");
  await page.getByTestId("mb-composer-textarea").fill("Check selected workspace");
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => writes.find((write) => write.path.endsWith("/chat-orchestrator"))?.body.payload)
    .toMatchObject({ checkout_id: "linked" });
});

test("a refused steer keeps the draft and explicitly queues the next turn once", async ({ page }) => {
  const { errors } = await openAgent(page, true);
  const bar = page.getByRole("group", { name: "Git workspace" });
  await expect(bar.getByRole("button", { name: "Branch · main" })).toBeDisabled();
  await expect(bar.getByRole("combobox", { name: "Worktree" })).toBeDisabled();
  const input = page.getByTestId("mb-composer-textarea");
  const queues: Record<string, unknown>[] = [];
  await page.route("**/webchat/turns/running-turn/control", (route) =>
    route.fulfill({ json: { ok: true, receipt: { status: "unavailable" } } }));
  await page.route("**/webchat/queue", (route) => {
    queues.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, item: { queue_id: "queued" } } });
  });
  await input.fill("Check quantity 4");
  await input.press("Control+Enter");
  await expect(page.getByTestId("mb-status-banner")).toContainText("Retry or queue");
  await expect(input).toHaveValue("Check quantity 4");
  expect(queues).toHaveLength(0);
  await page.getByTestId("mb-queue-btn").click();
  await expect(input).toHaveValue("");
  expect(queues).toHaveLength(1);
  expect(queues[0]).toMatchObject({
    idempotency_key: expect.any(String), source_turn_id: "running-turn",
    thread_id: "test-thread", message: "Check quantity 4", checkout_id: "primary",
  });
  expect(errors).toEqual([]);
});

test("a stale attempt keeps the draft and does not ask to poll a missing receipt", async ({ page }) => {
  await openAgent(page, true);
  await page.route("**/webchat/turns/running-turn/control", (route) =>
    route.fulfill({ status: 409, json: { detail: "active attempt changed" } }));
  const input = page.getByTestId("mb-composer-textarea");
  await input.fill("Use the new quantity");
  await input.press("Control+Enter");
  await expect(page.getByTestId("mb-status-banner")).toContainText("active turn changed");
  await expect(input).toHaveValue("Use the new quantity");
  await expect(page.getByTestId("mb-delivery-check")).toHaveCount(0);
  await expect(page.getByTestId("mb-queue-btn")).toBeEnabled();
});

test("an uncertain steer rechecks the original receipt and never clears newer input", async ({ page }) => {
  const { errors } = await openAgent(page, true);
  const attempts: Record<string, unknown>[] = [];
  let acknowledge!: () => void;
  const hold = new Promise<void>((resolve) => { acknowledge = resolve; });
  await page.route("**/webchat/turns/running-turn/control", async (route) => {
    attempts.push(route.request().postDataJSON());
    await route.fulfill({ json: { receipt: { status: "pending" } } });
  });
  let checks = 0;
  await page.route("**/main-bot/threads/*/receipts/*", async (route) => {
    expect(route.request().method()).toBe("GET");
    checks++;
    await hold;
    await route.fulfill({ json: { kind: "steer", status: "provider_received", turn_id: "running-turn" } });
  });
  const input = page.getByTestId("mb-composer-textarea");
  await input.fill("Use the new quantity");
  await input.press("Control+Enter");
  const check = page.getByTestId("mb-delivery-check");
  await expect(check).toBeVisible();
  await expect(page.getByTestId("mb-queue-btn")).toBeDisabled();
  await expect(input).toHaveValue("Use the new quantity");
  await check.getByRole("button", { name: "Check results" }).click();
  await expect.poll(() => checks).toBe(1);
  await input.fill("Unrelated new draft");
  acknowledge();
  await expect(page.getByTestId("mb-status-banner")).toContainText("Delivered to the active turn");
  expect(attempts[0].idempotency_key).toBeTruthy();
  expect(attempts).toHaveLength(1);
  await expect(input).toHaveValue("Unrelated new draft");
  expect(errors).toEqual([]);
});

test("the goal banner reflects saved revisions and a failed save keeps the command", async ({ page }) => {
  await openAgent(page);
  let attempt = 0;
  let goal = "";
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [{ thread_id: "test-thread", bucket: "active", title: "Order",
      goal_text: goal, goal_revision: attempt - 1 }], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/test-thread", (route) => {
    if (++attempt === 1) return route.fulfill({ status: 409, json: { detail: "Goal conflict" } });
    goal = route.request().postDataJSON().goal_text;
    return route.fulfill({ json: { ok: true } });
  });
  const input = page.getByTestId("mb-composer-textarea");
  await input.fill("/goal Reject negative quantities");
  await input.press("Enter");
  await expect(page.getByTestId("mb-status-banner")).toBeVisible();
  await expect(input).toHaveValue("/goal Reject negative quantities");
  await input.press("Enter");
  const banner = page.getByTestId("mb-goal-banner");
  await expect(banner).toContainText("v1 · Reject negative quantities");
  await page.reload();
  await expect(banner).toContainText("Reject negative quantities");
  await input.fill("/goal clear");
  await input.press("Enter");
  await expect(banner).toHaveCount(0);
  expect(goal).toBe("");
});

async function sandboxFailure(page: Page, diagnostic: Record<string, unknown> = {}) {
  const fixture = await openAgent(page);
  const turn = {
    turn_id: "blocked", state: "failed", backend: "codex-headless", permission_profile: "project_writer",
    terminal_reason: "Codex sandbox unsupported for sandbox=read-only. The command probe failed before model inference.",
  };
  await page.route("**/webchat/runtime?**", route => route.fulfill({ json: {
    turns: [turn], interactions: [], queue: [], threads: [], artifacts: [],
    messages: [{ role: "user", content: "Read the test file", message_id: "m1", refs: { turn_id: turn.turn_id } }],
  } }));
  await page.route("**/main-bot/turns/blocked/diagnostics", route => route.fulfill({ json: {
    ...turn, error_kind: "tool_sandbox", inference: "not_started", tool_execution: "blocked",
    web_authorization: "accepted", ...diagnostic,
  } }));
  await page.reload();
  await expect(page.getByTestId("mb-diagnostics-blocked")).toBeVisible();
  return fixture;
}

test("Codex sandbox failure offers permission review without granting or resending", async ({ page }) => {
  const { writes, errors } = await sandboxFailure(page);
  const review = page.getByRole("button", { name: "Review permissions" });
  const trigger = page.getByTestId("mb-permission-trigger");
  const box = page.getByTestId("mb-composer-textarea");
  const sent = () => writes.filter(w => w.path.endsWith("/chat-orchestrator"));
  await expect(review).toBeVisible();
  await expect(page.getByTestId("mb-diagnostics-blocked").locator("code")).toHaveText("zf doctor provider --backend codex");
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  await box.fill("My next question");
  await review.click();
  const tier = page.getByTestId("mb-permission-select");
  await expect(tier).toHaveValue("ask");
  await expect(tier).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(box).toHaveValue("My next question");
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  await review.click();
  await tier.selectOption("plan");
  await page.keyboard.press("Escape");
  await expect(review).toHaveCount(0);
  await trigger.click();
  await page.getByRole("button", {name: "Ask", exact: true}).click();
  await review.click();
  await tier.selectOption("full");
  await expect(page.locator(".agent-picker-permissions")).toContainText("without asking");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("mb-full-access")).toBeVisible();
  await expect(review).toHaveCount(0);
  expect(sent()).toHaveLength(0);
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => sent()[0]?.body.payload).toMatchObject({
    backend: "codex-headless", message: "My next question", permission_profile: "workspace_writer",
  });
  await page.reload();
  await expect(trigger).toHaveAccessibleName("Permissions · Ask");
  await expect(page.getByTestId("mb-full-access")).toHaveCount(0);
  expect(sent()).toHaveLength(1);
  expect(errors).toEqual([]);
});

for (const other of [
  { permission_profile: "read_only" }, { backend: "claude-headless" }, { turn_id: "older" },
  { inference: "observed" }, { error_kind: "provider_credentials" },
]) {
  test(`Codex permission review excludes ${JSON.stringify(other)}`, async ({ page }) => {
    const { writes } = await sandboxFailure(page, other);
    await page.getByTestId("mb-diagnostics-toggle-blocked").click();
    await expect(page.locator(".mb-diag-grid")).toBeVisible();
    await expect(page.getByRole("button", { name: "Review permissions" })).toHaveCount(0);
    await expect(page.locator(".mb-sandbox-help")).toHaveCount(0);
    expect(writes.filter(w => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
  });
}

test("Full Access shows the project boundary and can revoke extra directories", async ({ page }) => {
  await openAgent(page);
  let revoked = false;
  await page.route("**/threads/*/revoke-directories", route => {
    revoked = route.request().method() === "POST";
    return route.fulfill({ json: { revoked: 1 } });
  });
  const shield = page.getByTestId("mb-permission-trigger");
  await shield.click();
  await page.getByRole("dialog", { name: "Permissions" }).getByRole("button", { name: "Full Access" }).click();
  await shield.click();
  await expect(page.getByRole("dialog", { name: "Permissions" }).getByRole("button", { name: "Full Access" }))
    .toHaveAttribute("title", /Other directories require separate approval/);
  const scope = page.getByTestId("mb-directory-scope");
  await expect(scope).toContainText("Current project only");
  await scope.getByRole("button").click();
  await expect(scope).toContainText("Future reads require approval");
  expect(revoked).toBe(true);
});
