import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

const token = process.env.ZF_WEB_ACTION_TOKEN_FOR_TEST ?? "";
const channelId = "ch-product-contract-e2e";

type Snapshot = {
  project?: { project_id?: string };
};

type ChannelDetail = {
  messages?: Array<Record<string, unknown>>;
  pinned_message_ids?: string[];
  unread_count?: number;
  consensus?: Record<string, Record<string, unknown>>;
  discussion_attention?: Record<string, Record<string, unknown>>;
  result_receipts?: Array<Record<string, unknown>>;
};

test.describe.configure({ mode: "serial", timeout: 120_000 });

async function json<T>(
  request: APIRequestContext,
  path: string,
): Promise<T> {
  const response = await request.get(path);
  const body = await response.json().catch(() => ({}));
  expect(
    response.ok(),
    `${path}: ${response.status()} ${JSON.stringify(body)}`,
  ).toBeTruthy();
  return body as T;
}

async function projectId(request: APIRequestContext): Promise<string> {
  const snapshot = await json<Snapshot>(request, "/api/snapshot");
  const id = String(snapshot.project?.project_id ?? "");
  expect(id).not.toBe("");
  return id;
}

async function openChannel(
  page: Page,
  id: string,
): Promise<void> {
  await page.addInitScript(({ actionToken }) => {
    window.localStorage.setItem("zf.webActionToken", actionToken);
  }, { actionToken: token });
  await page.goto(
    `/?project=${encodeURIComponent(id)}&page=channels`
      + `&channel=${encodeURIComponent(channelId)}`,
  );
  await expect(page.locator(".channel-page")).toContainText(
    "Product contract E2E",
    { timeout: 30_000 },
  );
}

function messageRow(page: Page, text: string) {
  return page.locator(".agent-turn-group").filter({ hasText: text }).last();
}

test("Channel product contract stays durable across Web actions and reload", async ({
  page,
  request,
}) => {
  expect(token).not.toBe("");
  const id = await projectId(request);
  const detailPath = (
    `/api/projects/${encodeURIComponent(id)}/channels/`
    + encodeURIComponent(channelId)
  );
  const consoleErrors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => consoleErrors.push(error.message));

  await openChannel(page, id);
  await page.getByTestId("channel-progress-toggle").click();
  const discussionAttention = page.getByTestId("channel-flow-discussion");
  await expect(page.getByTestId("channel-discussion-attention")).toHaveCount(0);
  await expect(page.getByTestId("channel-header-members")).toBeVisible();
  await expect(page.getByTestId("channel-participant-rail")).toHaveCount(0);
  await expect(discussionAttention).toBeVisible();
  const initialDetail = await json<ChannelDetail>(request, detailPath);
  expect(initialDetail.discussion_attention?.main?.state).toBe("needs_input");

  await discussionAttention.click();
  const attentionDrawer = page.getByTestId("channel-discussion-activity");
  await expect(attentionDrawer).toContainText("Needs input");
  await expect(attentionDrawer).toContainText("Review result");
  await expect(attentionDrawer).not.toContainText("Open debate");
  await expect(attentionDrawer).not.toContainText("debating");
  await attentionDrawer.getByRole("button", { name: "Review result" }).click();
  await expect(page.locator(".channel-consensus-control")).toBeVisible();
  await expect(page.getByRole("button", { name: "批准 PRD" })).toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByTestId("channel-prd-preview")).toBeVisible();
  const mobileLayout = await page.evaluate(() => {
    const timeline = document.querySelector<HTMLElement>(".channel-timeline");
    const composer = document.querySelector<HTMLElement>(".channel-composer");
    return {
      documentHeight: document.documentElement.scrollHeight,
      viewportHeight: window.innerHeight,
      timelineClientHeight: timeline?.clientHeight ?? 0,
      composerBottom: composer?.getBoundingClientRect().bottom ?? 0,
    };
  });
  expect(mobileLayout.documentHeight).toBeLessThanOrEqual(
    mobileLayout.viewportHeight + 2,
  );
  expect(mobileLayout.timelineClientHeight).toBeGreaterThan(20);
  expect(mobileLayout.composerBottom).toBeLessThanOrEqual(
    mobileLayout.viewportHeight + 1,
  );
  await page.setViewportSize({ width: 1280, height: 720 });

  await page.getByRole("button", { name: "收起预览" }).click();
  await page.getByRole("button", { name: "More", exact: true }).click();
  await page.getByTestId("channel-more-settings").click();
  await expect(page.getByRole("combobox", { name: "Discussion mode" })).toHaveValue("conversation");
  await page.getByRole("button", { name: "Close drawer" }).click();
  const userText = "Define a durable Channel product contract.";
  const userRow = messageRow(page, userText);
  await expect(userRow).toBeVisible();

  await userRow.getByRole("button", { name: "Pin message" }).click();
  await expect.poll(async () => {
    const detail = await json<ChannelDetail>(request, detailPath);
    return detail.pinned_message_ids?.length ?? 0;
  }).toBe(1);

  await userRow.getByRole("button", { name: "Reply to message" }).click();
  await expect(page.getByTestId("channel-reply-target")).toContainText(
    "operator",
  );
  const composer = page.getByRole("textbox", {
    name: "Message Product contract E2E",
  });
  await composer.fill("Owner reply preserves the exact parent message.");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".channel-page")).toContainText(
    "Owner reply preserves the exact parent message.",
  );
  await expect.poll(async () => {
    const detail = await json<ChannelDetail>(request, detailPath);
    return (detail.messages ?? []).some((message) => (
      message.text === "Owner reply preserves the exact parent message."
      && Boolean(message.reply_to_message_id)
    ));
  }).toBeTruthy();

  let failedOnce = false;
  await page.route(
    "**/api/projects/*/actions/channel-post-message",
    async (route) => {
      if (!failedOnce) {
        failedOnce = true;
        await route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({
            ok: false,
            status: "temporary_unavailable",
            reason: "forced product-contract retry",
          }),
        });
        return;
      }
      await route.continue();
    },
  );
  const retryText = "CHANNEL_PRODUCT_E2E_RETRY_DRAFT";
  await composer.fill(retryText);
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".channel-composer-error")).toContainText(
    "forced product-contract retry",
  );
  await page.reload();
  const restoredComposer = page.getByRole("textbox", {
    name: "Message Product contract E2E",
  });
  await expect(restoredComposer).toContainText(retryText);
  await page.unroute("**/api/projects/*/actions/channel-post-message");
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.locator(".channel-page")).toContainText(retryText);

  // Mark the conversation only after the asynchronous default responder has replied.
  // A later message is legitimately unread.
  await expect.poll(async () => {
    const { messages = [] } = await json<ChannelDetail>(request, detailPath);
    const sent = messages.findIndex(row => row.text === retryText);
    return sent >= 0 && messages.slice(sent + 1).some(row => row.member_id === "product-pm");
  }).toBeTruthy();
  await page.getByTitle("Search messages").click();
  await page.getByRole("button", { name: "Mark Read" }).click();
  await expect.poll(async () => {
    const detail = await json<ChannelDetail>(request, detailPath);
    return Number(detail.unread_count ?? -1);
  }).toBe(0);

  await page.getByTestId("channel-flow-prd").click();
  await expect(page.locator(".channel-page")).toContainText(
    "不会创建任务或开始执行",
  );
  await page.getByRole("button", { name: "批准 PRD" }).click();
  await expect.poll(async () => {
    const detail = await json<ChannelDetail>(request, detailPath);
    return Boolean(detail.consensus?.main?.human_confirmed);
  }).toBeTruthy();

  await page.getByTitle("More").click();
  await page.getByRole("button", {
    name: "Workflow",
    exact: true,
  }).click();
  // The historical receipt has no current PRD-to-Task binding. Keep it in Diagnostics.
  await expect(page.locator(".channel-drawer")).toContainText("Workflow · Not started");
  await expect(page.locator(".channel-drawer")).not.toContainText("TASK-PRODUCT-E2E");
  await page.getByRole("button", { name: "Close drawer" }).click();
  await page.getByTestId("channel-more").click();
  await page.getByTestId("channel-more-diagnostics").click();
  await expect(page.locator(".channel-drawer")).toContainText("Linked results");
  await expect(page.locator(".channel-drawer")).toContainText(
    "workflow terminal",
  );
  await expect(page.locator(".channel-drawer")).toContainText(
    "TASK-PRODUCT-E2E",
  );
  const detail = await json<ChannelDetail>(request, detailPath);
  expect(detail.result_receipts).toHaveLength(1);
  expect(
    consoleErrors.filter((line) => (
      !line.includes("favicon")
      && !line.includes("503 (Service Unavailable)")
    )),
  ).toEqual([]);
});

test("a late failed post cannot replace a newer retry draft", async ({ page, request }) => {
  const id = await projectId(request);
  await openChannel(page, id);
  let releaseFirst!: () => void;
  const delayed = new Promise<void>(resolve => { releaseFirst = resolve; });
  let count = 0;
  await page.route("**/api/projects/*/actions/channel-post-message", async route => {
    const index = ++count;
    if (index === 1) await delayed;
    await route.fulfill({ status: 503, json: { ok: false, reason: `Failed post ${index}` } });
  });
  const editor = page.getByRole("textbox", { name: "Message Product contract E2E" });
  const send = page.getByRole("button", { name: "Send message" });
  await editor.fill("Original text");
  await send.click();
  await expect.poll(() => count).toBe(1);
  await editor.fill("Latest text");
  await send.click();
  await expect(page.locator(".channel-composer-error")).toContainText("Failed post 2");
  releaseFirst();
  await expect(editor).toHaveAttribute("aria-busy", "false");
  await expect(page.locator(".channel-composer-error")).toContainText("Failed post 2");
  await page.reload();
  await expect(editor).toContainText("Latest text");
  await expect(page.locator(".channel-composer-error")).toContainText("Failed post 2");
});
