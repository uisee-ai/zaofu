import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("background replies and workflows stay unread through reload without replacing the current draft", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  const project_id = "ui-review";
  const running = {
    thread_id: "orders", title: "Orders", bucket: "working", latest_turn_id: "answers",
    latest_state: "running", latest_updated_at: "2026-12-13T02:45:00Z",
  };
  const workflow = {
    id: "started", event_id: "start", request_id: "req", thread_id: "cart", run_id: "run", status: "running",
    ts: "2026-12-13T02:45:00Z", summary: "Check cart", files: [], evidence_refs: [], unverified: [],
    preview: { status: "missing" },
  };
  let conversation = running;
  let result = workflow;
  let sequence = 7;
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id: "kanban-agent:ui-review", default_thread_id: "cart", counts: {},
    threads: [conversation, { thread_id: "cart", title: "Cart", bucket: "active" },
      { thread_id: "notes", title: "Notes", bucket: "active", latest_turn_id: "history",
        latest_state: "completed", latest_updated_at: "2026-12-12T02:45:00Z" }],
    child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/deliveries?detail_thread_id=*", route => route.fulfill({ json: {
    project_id, sequence, root: { branch: "main", head: "a".repeat(40) }, items: [result],
  } }));
  const cart = page.getByTestId("mb-thread-item-cart");
  const orders = page.getByTestId("mb-thread-item-orders");
  const notes = page.getByTestId("mb-thread-item-notes");
  const draft = page.getByTestId("mb-composer-textarea");
  await page.goto("/?project=ui-review&page=chat");
  const show = page.getByRole("button", { name: "Show thread sidebar" });
  await show.click();
  await expect(cart).toContainText("Running");
  await expect(notes).toHaveAttribute("data-unread", "false");
  await notes.getByText("Notes").click();
  await draft.fill("Keep my notes");
  await page.getByRole("button", { name: "Hide thread sidebar" }).click();
  await expect(show).toBeVisible();

  conversation = { ...running, latest_state: "completed", bucket: "active", latest_updated_at: "2026-12-13T02:46:00Z" };
  result = { ...workflow, id: "finished", status: "completed", event_id: "finish", ts: "2026-12-13T02:46:00Z" };
  sequence++;
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(show).toHaveAccessibleDescription("Unread updates");
  await show.click();
  await expect(orders).toContainText("New reply");
  await expect(cart).toContainText("Workflow completed");
  await expect(orders).toHaveAttribute("data-unread", "true");
  await expect(cart).toHaveAttribute("data-unread", "true");
  await expect(notes).toHaveClass(/is-active/);
  await expect(draft).toHaveValue("Keep my notes");
  await page.screenshot({ path: info.outputPath("unread-updates.png") });

  await page.reload();
  await show.click();
  await expect(notes).toHaveClass(/is-active/);
  await expect(orders).toHaveAttribute("data-unread", "true");
  await expect(cart).toHaveAttribute("data-unread", "true");
  await orders.getByText("Orders").click();
  await expect(orders).toHaveAttribute("data-unread", "false");
  await expect(cart).toHaveAttribute("data-unread", "true");
  await cart.getByText("Cart").click();
  await expect(cart).toHaveAttribute("data-unread", "false");
  await notes.getByText("Notes").click();

  // Replayed old responses cannot make already-read conversations unread again.
  conversation = { ...running, latest_turn_id: "old", bucket: "needs_you", latest_state: "failed" };
  result = { ...workflow, id: "obsolete", status: "failed" };
  sequence--;
  const refreshed = page.waitForResponse(r => new URL(r.url()).pathname.endsWith("/deliveries"));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await refreshed;
  await expect(cart).toContainText("Workflow completed");
  await expect(orders).toHaveAttribute("data-unread", "false");
  await expect(cart).toHaveAttribute("data-unread", "false");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
