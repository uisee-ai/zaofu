import { expect, test, type Page } from "@playwright/test";
import type { WebChatQueueItem } from "../src/api/types";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review" };
const options = { backend: "codex-headless", permission_profile: "project_writer", checkout_id: "primary" };

function queued(id: string, message: string, patch: Partial<WebChatQueueItem> = {}): WebChatQueueItem {
  const now = new Date().toISOString();
  return { ...scope, thread_id: "orders", queue_id: id, message, state: "queued", request: options,
    created_at: now, updated_at: now, idempotency_key: id, ...patch };
}

async function openQueue(page: Page, queue: WebChatQueueItem[], leases = new Set<string>()) {
  const fixture = await installUiFixture(page);
  const deletes: string[] = [];
  const owners = new Map<string, string>();
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...scope, default_thread_id: "orders", counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: "orders", title: "Orders", bucket: "working" },
      { thread_id: "other", title: "Other", bucket: "working" }],
  } }));
  await page.route("**/main-bot/model-catalog?**", route => route.fulfill({ json: {
    backend: "codex-headless", models: [{ model: "gpt", label: "GPT", default: true, efforts: ["medium"] }],
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const thread_id = new URL(route.request().url()).searchParams.get("thread_id");
    return route.fulfill({ json: {
      ...scope, thread_id, capabilities: { native_steer: true }, queue_leased_ids: [...leases],
      turns: [{ ...scope, thread_id, turn_id: "current", current_attempt_id: "attempt", state: "running",
        backend: options.backend, permission_profile: options.permission_profile, request: { payload: { checkout_id: options.checkout_id } } }],
      queue: queue.filter(item => item.thread_id === thread_id),
      interactions: [], messages: [], artifacts: [], threads: [],
    } });
  });
  await page.route("**/main-bot/queue/*/edit-lease", route => {
    const id = route.request().url().split("/").at(-2)!;
    const { owner, release } = route.request().postDataJSON();
    if (release) {
      expect(owner).toEqual(owners.get(id));
      leases.delete(id);
      owners.delete(id);
    } else {
      expect(owner).toMatch(/^web-[0-9a-f]{32}$/);
      expect(leases.has(id)).toBe(false);
      leases.add(id);
      owners.set(id, owner);
    }
    return route.fulfill({ json: { ok: true, queue_id: id, leased: leases.has(id) } });
  });
  await page.route("**/webchat/queue/*", route => {
    expect(route.request().method()).toBe("DELETE");
    const id = route.request().url().split("/").at(-1)!;
    deletes.push(id);
    queue.find(item => item.queue_id === id)!.state = "cancelled";
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openThreadSidebar(page);
  await expect(page.getByTestId("mb-thread-item-orders")).toHaveClass(/is-active/);
  await expect(page.getByTestId("mb-stop-btn")).toBeVisible();
  return { ...fixture, owners, leases, deletes, input: page.getByTestId("mb-composer-textarea"), track: page.getByTestId("mb-queue-track") };
}

test("only pending follow-ups appear and their order and edited text survive reload", async ({ page }, info) => {
  const queue = ["completed", "claimed", "failed", "cancelled"].map(state => queued(state, "Old message", { state }));
  const { input, track, leases, owners, deletes, errors } = await openQueue(page, queue);
  await expect(track).toHaveCount(0);
  let seq = 0;
  await page.route("**/webchat/queue", route => {
    const request = route.request().postDataJSON();
    expect(new URL(route.request().url()).pathname).toBe("/api/projects/ui-review/webchat/queue");
    expect(request).toMatchObject({ conversation_id: scope.conversation_id, thread_id: "orders", source_turn_id: "current" });
    const item = queued(String(++seq), request.message, { request });
    queue.push(item);
    return route.fulfill({ json: { ok: true, created: true, item } });
  });
  await page.route("**/main-bot/queue/reorder", route => {
    const body = route.request().postDataJSON();
    expect(body).toMatchObject({ conversation_id: scope.conversation_id, thread_id: "orders" });
    const ids: string[] = body.queue_ids;
    expect([...ids].sort()).toEqual(["1", "2"]);
    queue.sort((a, b) => ids.indexOf(a.queue_id) - ids.indexOf(b.queue_id));
    return route.fulfill({ json: { ok: true, queue_ids: ids } });
  });
  await page.route("**/main-bot/queue/1", route => {
    expect(route.request().method()).toBe("PATCH");
    expect(route.request().postDataJSON().owner).toEqual(owners.get("1"));
    expect(leases.delete("1")).toBe(true);
    const item = queue.find(entry => entry.queue_id === "1")!;
    item.message = route.request().postDataJSON().message;
    return route.fulfill({ json: { ok: true, item } });
  });

  const messages = ["Check the summary", "Review the tax calculation for all supported combinations of discounts"];
  for (const text of messages) {
    await input.fill(text);
    await expect(page.getByTestId("mb-queue-btn")).toBeEnabled();
    await input.press("Enter");
    await expect(track).toContainText(text);
  }
  const rows = track.locator(".mb-queue-msg");
  await expect(rows).toHaveText(messages);
  await expect(page.getByTestId("mb-queue-promote-1")).toBeEnabled();
  const grip = page.getByTestId("mb-queue-drag-1");
  await expect(grip).toBeEnabled();
  await grip.dragTo(page.getByTestId("mb-queue-item-2"));
  await expect(rows).toHaveText([...messages].reverse());
  await expect(grip).toBeEnabled();
  await grip.press("ArrowUp");
  await expect(rows).toHaveText(messages);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await track.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBeTruthy();
  await page.screenshot({ path: info.outputPath("queue-mobile.png") });
  await page.getByTestId("mb-queue-item-1").getByRole("button", { name: "Edit queued message" }).click();
  const editor = track.getByRole("textbox");
  await editor.fill("Check tax");
  await editor.press("Shift+Enter");
  await editor.pressSequentially("Then shipping");
  await editor.dispatchEvent("keydown", { key: "Enter", isComposing: true });
  await expect(editor).toHaveValue("Check tax\nThen shipping");
  await editor.press("Enter");
  await expect(rows.first()).toHaveText("Check tax Then shipping");
  await page.reload();
  await expect(rows).toHaveText(["Check tax Then shipping", messages[1]]);
  for (const id of ["1", "2"]) {
    await page.getByTestId(`mb-queue-item-${id}`).getByRole("button", { name: "Remove from queue" }).click();
    await expect(page.getByTestId(`mb-queue-item-${id}`)).toHaveCount(0);
  }
  await expect(track).toHaveCount(0);
  expect(deletes).toEqual(["1", "2"]);
  expect(errors).toEqual([]);
});

test("send now targets the exact queue item and attempt, preserves the draft and never reposts", async ({ page }) => {
  const first = queued("text", "Check only discounts");
  const file = queued("file", "See the invoice", { request: { ...options, attachments: [{ kind: "file", path: "invoice.ts" }] } });
  const incompatible = [
    { checkout_id: "linked" }, { permission_profile: "workspace_writer" },
    { backend: "antigravity-headless" }, { attachment_refs: ["attachment"] },
  ].map((patch, idx) => queued("incompatible" + idx, "For later", { request: { ...options, ...patch } }));
  const { input, track, deletes, writes, errors } = await openQueue(page, [
    first, file, queued("last", "Do not skip the invoice"), ...incompatible,
  ]);
  const attempts: Record<string, unknown>[] = [];
  await page.route("**/webchat/turns/current/control", route => {
    attempts.push(route.request().postDataJSON());
    if (attempts.length === 2) first.state = "completed";
    return route.fulfill({ json: { ok: true, receipt: { status: attempts.length === 1 ? "unavailable" : "delivered" } } });
  });
  await input.fill("Independent draft");
  await input.press("Control+Shift+Enter");
  await expect(page.getByTestId("mb-status-banner")).toContainText("still queued");
  await expect(track).toContainText(first.message);
  await page.getByTestId("mb-queue-promote-text").click();
  await expect(track).not.toContainText(first.message);
  await expect(page.getByTestId("mb-queue-promote-file")).toHaveCount(0);
  for (const { queue_id } of incompatible) {
    await expect(page.getByTestId(`mb-queue-item-${queue_id}`)).toHaveCount(1);
    await expect(page.getByTestId(`mb-queue-promote-${queue_id}`)).toHaveCount(0);
  }
  await expect(page.getByTestId("mb-queue-promote-last")).toBeEnabled();
  await input.press("Control+Shift+Enter");
  await expect(input).toHaveValue("Independent draft");
  await expect(track).toContainText(file.message);
  expect(attempts).toHaveLength(2);
  for (const attempt of attempts) expect(attempt).toMatchObject({
    operation: "steer", expected_attempt_id: "attempt", native_steer: true, message: first.message, queue_id: first.queue_id,
  });
  expect(deletes).toEqual([]);
  expect(writes.filter(write => write.path.endsWith("/queue") || write.path.endsWith("/chat-orchestrator"))).toEqual([]);
  expect(errors).toEqual([]);
});

test("switching threads releases the edit lock and isolates unconfirmed delivery notices", async ({ page }) => {
  const other = { thread_id: "other", state: "claimed" };
  const { track, leases, input, writes, deletes, errors } = await openQueue(page, [
    queued("a", "Original order"), queued("locked", "Being edited elsewhere"),
    queued("pending", "In flight", { ...other, steer_status: "pending" }),
    queued("unknown", "Check delivery", { ...other, steer_status: "unknown" }),
    queued("next", "Pending new request", { thread_id: "other" }),
  ], new Set(["locked"]));
  await expect(page.getByTestId("mb-queue-item-locked").getByRole("button", { name: "Edit queued message" })).toHaveCount(0);
  await track.getByRole("button", { name: "Edit queued message" }).click();
  await track.getByRole("textbox").fill("Uncommitted edit");
  expect(leases.has("a")).toBe(true);
  await page.getByTestId("mb-thread-item-other").getByText("Other").click();
  await expect(track.getByText("Delivery unconfirmed")).toHaveCount(2);
  await expect.poll(() => leases.has("a")).toBe(false);
  await expect(page.getByTestId("mb-queue-item-pending").getByRole("button")).toHaveCount(0);
  await input.press("Control+Shift+Enter");
  await track.getByRole("button", { name: "Dismiss after checking delivery" }).click();
  await expect(track.getByText("Delivery unconfirmed")).toHaveCount(1);
  expect(deletes).toEqual(["unknown"]);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  await expect(track).toContainText("Original order");
  await expect(track.getByRole("textbox")).toHaveCount(0);
  await expect(track).not.toContainText("Delivery unconfirmed");
  expect(writes.filter(write => write.path.endsWith("/control"))).toEqual([]);
  expect(errors).toEqual([]);
});

test("an expired edit keeps its draft until a fresh lease and explicit save", async ({ page }) => {
  const item = queued("leased", "Original text");
  const { track, leases, owners, errors } = await openQueue(page, [item]);
  const patches: string[] = [];
  await page.route("**/main-bot/queue/leased", route => {
    const { owner, message } = route.request().postDataJSON();
    expect(owner).toEqual(owners.get("leased"));
    patches.push(owner);
    leases.delete("leased");
    if (patches.length === 1) {
      item.message = "Another editor saved this";
      return route.fulfill({ status: 409, json: { detail: "expired" } });
    }
    item.message = message;
    return route.fulfill({ json: { ok: true, item } });
  });
  const reopen = track.getByRole("button", { name: "Edit queued message" });
  const editor = track.getByRole("textbox");
  await reopen.click();
  await editor.fill("My pending revision");
  await editor.press("Enter");
  await expect(track).toContainText("Edit expired");
  await expect(track).toContainText("Another editor saved this");
  await expect(editor).toHaveValue("My pending revision");
  await reopen.click();
  await expect(editor).toBeEditable();
  expect(patches).toHaveLength(1);
  await track.getByRole("button", { name: "Save" }).click();
  await expect(track.locator(".mb-queue-msg")).toHaveText("My pending revision");
  expect(patches).toHaveLength(2);
  expect(patches[1]).not.toEqual(patches[0]);
  expect(errors).toEqual([]);
});
