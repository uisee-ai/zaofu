import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const desktop = { width: 1440, height: 960 };
test.use({ viewport: desktop, locale: "zh-CN" });

async function openChat(page: Page, handedOff = false) {
  const fixture = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review" };
  const cart = { thread_id: "cart", title: "购物车小计", bucket: "active",
    l1_read_only_lock: handedOff ? { read_only: true, task_id: "FEAT-101" } : null };
  const orders = { thread_id: "orders", title: "订单同步", bucket: "needs_you", pending_count: 1,
    latest_state: "waiting_input", latest_turn_id: "sync", latest_updated_at: "2026-12-13T02:45:00Z" };
  const threads = [cart, orders];
  const created: { scope_kind: string; title: string }[] = [];
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...scope, default_thread_id: cart.thread_id, counts: { needs_you: orders.pending_count },
    threads, child_activities: [], git_hooks: {},
  } }));
  await page.route("**/api/projects/ui-review/main-bot/threads", route => {
    if (route.request().method() !== "POST") return route.fallback();
    const body = route.request().postDataJSON();
    created.push(body);
    const thread = { ...body, thread_id: "new-" + created.length, bucket: "active" };
    threads.push(thread);
    return route.fulfill({ json: { ok: true, thread } });
  });
  await page.route("**/webchat/runtime?**", route => {
    if (new URL(route.request().url()).searchParams.get("thread_id") !== "cart") return route.fallback();
    const turn = { ...scope, thread_id: "cart", turn_id: "item", state: "completed", created_at: "2026-12-13T02:44:00Z" };
    return route.fulfill({ json: {
      ...scope, thread_id: "cart", turns: [turn], interactions: [], queue: [], threads: [], artifacts: [], turn_parts: {},
      messages: [
        { role: "user", message_id: "q", content: "商品数量改成 0 时，购物车应该怎么处理？", created_at: turn.created_at },
        { role: "assistant", message_id: "a", attachment_refs: [{ turn_id: turn.turn_id }], created_at: "2026-12-13T02:44:03Z",
          content: "建议移除该商品，立即更新小计和合计。保留 **5 秒撤销**，让用户可以恢复刚才的数量。" },
      ],
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const header = page.getByTestId("mb-thread-header");
  await expect(header).toContainText(cart.title);
  await expect(page.getByTestId("mb-turn-assistant")).toContainText("5 秒撤销");
  return { ...fixture, created, orders, header, toggle: page.getByTestId("mb-thread-toggle"),
    sidebar: page.getByTestId("mb-sidebar") };
}

test("one toggle opens three inline columns and reload always starts closed", async ({ page }, info) => {
  await page.addInitScript(() => localStorage.setItem("zf.chat.sidebar-pinned.v1", "1"));
  const { header, sidebar, toggle, writes, errors } = await openChat(page);
  await expect(sidebar).toBeHidden();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  const fullWidth = await header.evaluate(el => el.clientWidth);
  await page.screenshot({ path: info.outputPath("thread-collapsed.png") });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(sidebar).toBeVisible();
  await expect(page.getByTestId("mb-thread-pin-toggle")).toHaveCount(0);
  const nav = await page.getByRole("region", { name: "侧栏导航" }).boundingBox();
  const list = await sidebar.boundingBox();
  const chat = await header.boundingBox();
  expect(nav!.x + nav!.width).toBeLessThanOrEqual(list!.x + 1);
  expect(list!.x + list!.width).toBeLessThanOrEqual(chat!.x + 1);
  expect(chat!.width).toBeLessThan(fullWidth);
  await page.screenshot({ path: info.outputPath("thread-expanded.png") });

  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("如果用户撤销，恢复原数量。");
  await page.keyboard.press("Escape");
  await expect(sidebar).toBeVisible();
  await page.getByTestId("mb-thread-item-orders").getByText("订单同步").click();
  await expect(header).toContainText("订单同步");
  await expect(draft).toHaveValue("");
  await expect(sidebar).toBeVisible();
  await page.getByTestId("mb-thread-item-cart").getByText("购物车小计").click();
  await expect(draft).toHaveValue("如果用户撤销，恢复原数量。");
  await toggle.click();
  await expect(sidebar).toBeHidden();
  expect(await header.evaluate(el => el.clientWidth)).toBe(fullWidth);
  await expect(draft).toHaveValue("如果用户撤销，恢复原数量。");
  await toggle.press("Enter");
  await expect(sidebar).toBeVisible();
  await page.reload();
  await expect(header).toContainText("购物车小计");
  await expect(sidebar).toBeHidden();
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("desktop keeps the thread list open while typing and selecting a search result", async ({ page }) => {
  const { toggle, sidebar, header, errors } = await openChat(page);
  await page.route("**/main-bot/search?**", route => route.fulfill({ json: {
    items: [{ thread_id: "orders", thread_title: "订单同步", role: "user",
      message_id: "result", snippet: "请<mark>同步</mark>订单" }],
  } }));
  await page.getByTestId("mb-toggle-right-btn").click();
  await toggle.click();
  await expect(page.getByTestId("mb-right-surface")).toBeVisible();
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.click();
  await expect(draft).toBeFocused();
  await expect(sidebar).toBeVisible();
  await page.getByTestId("mb-fts-search-input").fill("同步");
  await page.getByTestId("mb-fts-search-results").getByText("订单同步").click();
  await expect(header).toContainText("订单同步");
  await expect(sidebar).toBeVisible();
  await toggle.click();
  await expect(sidebar).toBeHidden();
  await expect(page.getByTestId("mb-right-surface")).toBeVisible();
  expect(errors).toEqual([]);
});

test("the header creates project and scratch conversations only on explicit activation", async ({ page }, info) => {
  const { header, sidebar, created, writes, errors } = await openChat(page);
  const starters = page.getByTestId("mb-start-actions");
  await expect(starters).toHaveCount(0);
  const menu = page.getByTestId("mb-new-chat-menu-btn");
  const scratch = page.getByTestId("mb-new-scratch-btn");
  await expect(scratch).toBeHidden();
  await menu.press("Enter");
  await expect(scratch).toBeInViewport({ ratio: 0.99 });
  await page.screenshot({ path: info.outputPath("thread-new-menu.png") });
  await page.keyboard.press("Escape");
  await expect(scratch).toBeHidden();
  await expect(menu).toBeFocused();
  expect(created).toEqual([]);
  await page.getByTestId("mb-new-chat-btn").click();
  await expect(header.getByRole("heading")).toHaveText(/新对话|New chat/);
  await expect(starters).toBeVisible();
  await menu.click();
  await scratch.click();
  await expect(page.getByTestId("mb-header-promote-btn")).toBeVisible();
  await expect(starters).toBeVisible();
  await expect(scratch).toBeHidden();
  await expect(sidebar).toBeHidden();
  expect(created).toEqual([{ scope_kind: "project", title: "New chat" }, { scope_kind: "scratch", title: "Scratch" }]);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a pending count clears when a reply arrives and the unread indicator survives until selection", async ({ page }) => {
  const { orders, toggle, sidebar, errors } = await openChat(page);
  const badge = page.getByTestId("mb-thread-needs-count");
  await expect(badge).toHaveText("1");
  await expect(toggle).toHaveAttribute("data-unread", "false");
  Object.assign(orders, { pending_count: 0, bucket: "active", latest_state: "completed", latest_updated_at: "2026-12-13T02:46:00Z" });
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(toggle).toHaveAttribute("data-unread", "true");
  await expect(badge).toBeHidden();
  await expect(sidebar).toBeHidden();
  await toggle.click();
  const row = page.getByTestId("mb-thread-item-orders");
  await expect(row).toHaveAttribute("data-unread", "true");
  await row.getByText("订单同步").click();
  await expect(row).toHaveAttribute("data-unread", "false");
  await toggle.click();
  await expect(sidebar).toBeHidden();
  await expect(toggle).toHaveAttribute("data-unread", "false");
  expect(errors).toEqual([]);
});

test("mobile selection returns to chat without changing the desktop layout", async ({ page }, info) => {
  const { toggle, sidebar, header, errors } = await openChat(page);
  await toggle.click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(sidebar).toBeHidden();
  await expect(toggle).toBeInViewport();
  await page.screenshot({ path: info.outputPath("thread-mobile.png") });
  expect(await header.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  await toggle.click();
  await expect(sidebar).toBeVisible();
  await sidebar.getByTestId("mb-new-chat-menu-btn").click();
  await expect(sidebar.getByTestId("mb-new-scratch-btn")).toBeInViewport({ ratio: 0.99 });
  await page.keyboard.press("Escape");
  await expect(sidebar).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(toggle).toBeFocused();
  await toggle.click();
  await page.getByTestId("mb-thread-item-orders").getByText("订单同步").click();
  await expect(sidebar).toBeHidden();
  await expect(header).toContainText("订单同步");
  await page.setViewportSize(desktop);
  await expect(sidebar).toBeVisible();
  expect(errors).toEqual([]);
});

test("small desktops can switch between the list and context without clipping actions", async ({ page }, info) => {
  const { toggle, sidebar, header } = await openChat(page);
  await page.setViewportSize({ width: 1024, height: 800 });
  await toggle.click();
  await page.getByTestId("mb-toggle-right-btn").click();
  await expect(page.getByTestId("mb-right-surface")).toBeVisible();
  await expect(page.getByTestId("mb-sidebar")).toBeHidden();
  await page.getByTestId("mb-new-chat-menu-btn").click();
  await page.screenshot({ path: info.outputPath("thread-context.png") });
  await expect(page.getByTestId("mb-new-scratch-btn")).toBeInViewport({ ratio: 0.99 });
  expect(await header.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  await page.keyboard.press("Escape");
  await page.getByTestId("mb-toggle-right-btn").click();
  await expect(sidebar).toBeVisible();
  await page.getByTestId("mb-toggle-right-btn").click();
  await expect(sidebar).toBeHidden();
  await toggle.click();
  await expect(sidebar).toBeVisible();
  await expect(page.getByTestId("mb-right-surface")).toBeHidden();
});

test("handoff keeps the chat transcript readable and points to the receiving task", async ({ page }) => {
  const { writes } = await openChat(page, true);
  await expect(page.getByTestId("mb-composer-textarea")).toHaveCount(0);
  const task = page.getByRole("link", { name: "FEAT-101" });
  await expect(task).toBeVisible();
  await expect(task).toHaveAttribute("href", "?page=task&project=ui-review&task=FEAT-101");
  expect(writes.filter(w => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
});
