import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1220, height: 840 }, locale: "en-US" });

async function runningChat(page: Page, live = true) {
  const fixture = await installUiFixture(page);
  const project = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review" };
  const control: Record<string, unknown>[] = [];
  const queued: Record<string, unknown>[] = [];
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...project, default_thread_id: "one", counts: {}, git_hooks: {}, child_activities: [],
    threads: ["one", "two"].map(thread_id => ({ thread_id, title: thread_id, bucket: "working" })),
  } }));
  await page.route("**/main-bot/model-catalog?**", route => route.fulfill({ json: {
    backend: "codex-headless", models: [{ model: "gpt", label: "GPT", default: true, efforts: ["medium"] }],
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const thread_id = new URL(route.request().url()).searchParams.get("thread_id");
    return route.fulfill({ json: {
      ...project, thread_id, capabilities: { native_steer: live }, messages: [], interactions: [], queue: [],
      turns: [{ ...project, thread_id, turn_id: "turn-" + thread_id, state: "running",
        current_attempt_id: "attempt-" + thread_id, backend: "codex-headless" }],
    } });
  });
  await page.route("**/webchat/turns/*/control", route => {
    control.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, receipt: { status: "delivered" } } });
  });
  await page.route("**/webchat/queue", route => {
    queued.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, item: { queue_id: "queued" } } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const draft = page.getByTestId("mb-composer-textarea");
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  await expect(page.getByTestId("agent-model-picker")).toContainText("GPT");
  return { ...fixture, draft, control, queued };
}

test("single icon respects composition, menus, newline, alternate preview, queued and direct input", async ({ page }, info) => {
  const { draft, control, queued, errors } = await runningChat(page);
  const primary = page.locator(".mb-control-bar .mb-send-btn");
  await expect(primary).toHaveCount(1);
  await expect(primary).toHaveAccessibleName("Stop current generation");
  await expect(primary).toHaveText("");
  await expect(page.getByTestId("mb-queue-track")).toHaveCount(0);
  await draft.press("Enter");
  await draft.fill("核对金额");
  for (const key of ["Enter", "Escape"]) {
    await draft.dispatchEvent("keydown", { key, isComposing: true, bubbles: true });
    await draft.dispatchEvent("keydown", { key, keyCode: 229, bubbles: true });
  }
  await draft.press("Shift+Enter");
  await expect(draft).toHaveValue("核对金额\n");
  await page.getByRole("button", { name: "Add to message" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Attach file" })).toHaveCount(0);
  await expect(primary).toHaveAccessibleName("Queue follow-up message");
  await expect(primary).toHaveText("");
  await page.keyboard.down("Control");
  await expect(primary).toHaveAccessibleName("Steer current run");
  await page.keyboard.up("Control");
  await expect(primary).toHaveAccessibleName("Queue follow-up message");
  expect(control).toEqual([]);
  expect(queued).toEqual([]);
  await draft.press("Enter");
  await expect(draft).toHaveValue("");
  expect(queued).toMatchObject([{ message: "核对金额", source_turn_id: "turn-one", thread_id: "one" }]);
  await expect(page.getByTestId("mb-queue-track")).toHaveCount(0);
  await draft.fill("Include tax");
  await draft.press("Meta+Enter");
  await expect(draft).toHaveValue("");
  expect(control).toMatchObject([{ operation: "steer", expected_attempt_id: "attempt-one", message: "Include tax" }]);
  await draft.fill("keep draft");
  await draft.press("Escape");
  await expect.poll(() => control.map(item => item.operation)).toEqual(["steer", "cancel"]);
  await expect(draft).toHaveValue("keep draft");
  await page.screenshot({ path: info.outputPath("stopping.png") });
  expect(errors).toEqual([]);
});

test("device preference survives reload and switches both keyboard and button defaults", async ({ page }) => {
  const { control, queued, draft } = await runningChat(page);
  await page.goto("/?project=ui-review&page=settings&settings=chat");
  const choice = page.getByLabel("Enter while the agent is responding");
  await expect(choice).toHaveValue("queue");
  await choice.selectOption("steer");
  await page.reload();
  await expect(choice).toHaveValue("steer");
  await page.getByRole("button", { name: "Chat", exact: true }).click();
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  await draft.fill("now");
  await expect(page.getByTestId("mb-steer-btn")).toBeEnabled();
  await draft.press("Enter");
  await expect(draft).toHaveValue("");
  await draft.fill("later");
  await page.keyboard.down("Control");
  await page.getByTestId("mb-queue-btn").click();
  await page.keyboard.up("Control");
  await expect(draft).toHaveValue("");
  expect(queued).toMatchObject([{ message: "later" }]);
  expect(control).toMatchObject([{ operation: "steer", message: "now" }]);
});

test("a text file queues its contents and an image alone queues its name and attachment", async ({ page }) => {
  const { control, queued } = await runningChat(page);
  await page.getByRole("button", { name: "Add to message" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Attach file" }).click();
  await (await chooser).setFiles({ name: "lines.txt", mimeType: "text/plain", buffer: Buffer.from("new context") });
  await expect(page.getByTestId("mb-composer-chips")).toContainText("lines.txt");
  await page.getByTestId("mb-composer-textarea").press("Control+Enter");
  await expect.poll(() => queued.length).toBe(1);
  expect(queued[0].message).toBe("new context");
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  await page.route("**/webchat/artifacts", r => r.fulfill({ json: { artifact: { version_id: "picture" } } }));
  await page.getByRole("button", { name: "Add to message" }).click();
  const photo = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Attach file" }).click();
  await (await photo).setFiles({ name: "capture.png", mimeType: "image/png", buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/aRcAAAAASUVORK5CYII=", "base64") });
  await expect(page.getByTestId("mb-queue-btn")).toBeEnabled();
  await page.getByTestId("mb-composer-textarea").press("Control+Enter");
  await expect.poll(() => queued.length).toBe(2);
  expect(queued[1]).toMatchObject({ message: "capture.png", image_inputs: [{ artifact_ref: "artifact://picture" }] });
  expect(control).toEqual([]);
});

test("missing live support falls back visibly and a late ack cannot affect another chat", async ({ page }) => {
  const { control, draft } = await runningChat(page, false);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const calls: string[] = [];
  await page.route("**/webchat/queue", async route => {
    calls.push(route.request().postDataJSON().thread_id);
    await pending;
    await route.fulfill({ json: { ok: true, item: { queue_id: "original" } } });
  });
  await draft.fill("one");
  await draft.press("Control+Enter");
  await expect(page.getByText(/Live updates unavailable/)).toBeVisible();
  await draft.press("Enter");
  await draft.fill("unsent");
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-two").getByText("two").click();
  await expect(draft).toHaveValue("");
  await draft.fill("two");
  release();
  await expect(page.getByTestId("mb-queue-btn")).toBeEnabled();
  await expect(draft).toHaveValue("two");
  await expect(page.getByTestId("mb-status-banner")).toHaveCount(0);
  await page.getByTestId("mb-thread-item-one").getByText("one").click();
  await expect(draft).toHaveValue("unsent");
  expect(calls).toEqual(["one"]);
  expect(control).toEqual([]);
});

test("double click cannot turn a follow-up into a stop and failed stops remain retryable", async ({ page }) => {
  const { control, draft, queued } = await runningChat(page);
  await draft.fill("keep working");
  await page.getByTestId("mb-queue-btn").dblclick();
  await expect(draft).toHaveValue("");
  expect(queued).toHaveLength(1);
  const stop = page.getByTestId("mb-stop-btn");
  await expect(stop).toBeEnabled();
  expect(control).toEqual([]);
  await page.route("**/webchat/turns/*/control", route => route.fulfill({ status: 409, json: { detail: "stale" } }), { times: 1 });
  await stop.click();
  await expect(page.getByTestId("mb-status-banner")).toBeVisible();
  await expect(stop).toBeEnabled();
  await stop.click();
  await expect.poll(() => control.map(row => row.operation)).toEqual(["cancel"]);
});

test("only an unresponsive stop exposes force stop and it targets the same attempt", async ({ page }) => {
  await page.clock.install();
  const { control } = await runningChat(page);
  const stop = page.getByTestId("mb-stop-btn");
  await stop.click();
  await expect(stop).toBeDisabled();
  await expect(page.getByTestId("mb-force-stop-btn")).toHaveCount(0);
  await page.clock.fastForward(10_001);
  await page.getByTestId("mb-force-stop-btn").click();
  await expect.poll(() => control.map(({ operation, expected_attempt_id }) => [operation, expected_attempt_id]))
    .toEqual([["cancel", "attempt-one"], ["force_stop", "attempt-one"]]);
});
