import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

async function openPanel(page: Page) {
  await openThreadSidebar(page);
  await expect(page.getByTestId("mb-thread-item-cart")).toHaveClass(/is-active/);
  if (!await page.getByTestId("mb-right-surface").isVisible()) await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-surface-tab-operations").click();
  await page.getByTestId("mb-ops-recovery").click();
  await expect(page.getByTestId("mb-recovery-worker")).toHaveCount(2);
}

async function setup(page: Page, delivery?: { action: string }) {
  const { errors } = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review" };
  const answers: Record<string, unknown>[] = [];
  const retries: Record<string, unknown>[] = [];
  const pending = ["orders", "cart"].map((thread_id, i) => ({
    id: "approval-" + thread_id, revision: i + 2, thread_id, turn_id: "turn-" + i, digest: "digest-" + i,
    kind: "tool_approval", question: "Edit " + thread_id + ".ts", scope: "workspace-" + thread_id,
    created_at: "2026-12-01T00:0" + i + ":00Z",
  }));
  if (delivery) {
    pending.length = 0;
    await page.route("**/operator/inbox", route => route.fulfill({ json: {
      summary: { action_required_pending: delivery.action ? 1 : 0 },
    } }));
  }
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...scope, default_thread_id: "cart", counts: {}, child_activities: [], git_hooks: {},
    threads: ["cart", "orders"].map(thread_id => ({ thread_id, title: thread_id, bucket: "needs_you" })),
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const thread_id = new URL(route.request().url()).searchParams.get("thread_id");
    const interactions = pending.filter(row => row.thread_id === thread_id).map(row => ({
      ...row, interaction_id: row.id, request_digest: row.digest, currentness: { thread_id },
      request: { origin: "provider_tool", input: { operation: row.question }, tool: "edit",
        backend: "codex-headless", workspace: row.scope, session_allowed: row.thread_id !== "orders" },
      status: "pending",
    }));
    return route.fulfill({ json: { ...scope, thread_id, interactions, turns: [], queue: [], threads: [], messages: [], artifacts: [] } });
  });
  await page.route("**/webchat/interactions/approval-orders/answer", route => {
    answers.push(route.request().postDataJSON());
    pending.shift();
    return route.fulfill({ json: { ok: true, consumed: true, resume: { status: "resolved_recorded" } } });
  });
  await page.route(/\/main-bot\/threads\/[^/]+\/recovery(?:\?.*)?$/, route => {
    const thread_id = route.request().url().split("/").at(-2);
    const event_id = retries.length ? "evt-retry" : "";
    return route.fulfill({ json: {
      ...scope, thread_id, pending, runs: [{ run_id: "run-orders", status: "running", request_id: "req-1", request_revision: 2,
        delivery_review: delivery?.action ? { event_id: "evt-review", summary: "dev · a12345678901", action: delivery.action } : undefined }],
      workers: [
        { operation_id: "impl", task_id: "T1", role: "builder", stage: "impl", status: "settled",
          verdict: "passed", cost_usd: 0.23, commit: "aabbcc", event_id: "evt-built" },
        { operation_id: "verify", run_id: "run-orders", task_id: "T1", role: "checker", stage: "verify",
          status: "settled", verdict: "abstained", reason: "Verification timed out", failed: true, input_hash: "verify-input",
          cost_usd: null, commit: "aabbcc", event_id: "evt-timeout", evidence_ref: "results/timeout.json",
          retry: { operation_id: "verify", run_id: "run-orders", version: "preview-2", next_stage: "verify",
            status: event_id ? "already_requested" : "preview", next_operation_generation: 3, event_id } },
      ],
      requirements: [{ task_id: "T1", title: "Correct order total", status: "in_progress", files: ["orders.ts"] }],
      reviews: [{ branch: "amount", head: "aabbcc", checkout_id: "orders", paths: ["orders.ts"], file_count: 1,
        additions: 2, deletions: 1, checks: [{ path: "total.test.cjs", status: "passed", stale: true, artifact_ref: "checks/old" }] }],
      ci: [],
    } });
  });
  await page.route("**/main-bot/threads/*/recovery/retry", route => {
    retries.push(route.request().postDataJSON());
    return route.fulfill({ json: { status: "requested", event_id: "evt-retry" } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openPanel(page);
  return { answers, retries, errors };
}

test("after reload an earlier decision opens its original thread and exact version", async ({ page }, info) => {
  const { answers, errors } = await setup(page);
  await page.reload();
  await openPanel(page);
  const older = page.getByTestId("mb-decision-approval-orders");
  await expect(older).toContainText("workspace-orders");
  await expect(older).toContainText("v2");
  await older.click();
  await expect(page.getByTestId("mb-thread-item-orders")).toHaveClass(/is-active/);
  const card = page.getByTestId("mb-approval-card-approval-orders");
  await expect(card).toHaveAttribute("data-recovery-focus", "true");
  await expect(card).toContainText("Edit orders.ts");
  await expect(card).toContainText("codex-headless · workspace-orders · edit");
  await expect(card.getByTestId("mb-approve-session-btn")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("older-request.png") });
  expect(answers).toHaveLength(0);
  await card.getByTestId("mb-approve-once-btn").click();
  await expect(older).toHaveCount(0);
  await expect(page.getByTestId("mb-decision-approval-cart")).toBeVisible();
  expect(answers).toEqual([expect.objectContaining({
    revision: 2, request_digest: "digest-0", currentness: { thread_id: "orders" },
  })]);
  expect(errors).toEqual([]);
});

test("execution, retry confirmation and evidence review remain separate", async ({ page }, info) => {
  const { retries, errors } = await setup(page);
  const workers = page.getByTestId("mb-recovery-worker");
  await expect(workers.first()).toContainText("USD 0.23");
  await expect(workers.last()).toContainText("Unknown");
  await workers.last().getByRole("button", { name: "Retry verification" }).click();
  const form = page.getByTestId("mb-retry-confirm");
  await expect(form).toContainText("Keep the build");
  await expect(form.getByRole("button", { name: "Confirm retry" })).toBeDisabled();
  await form.getByRole("textbox").fill("Timeout repaired");
  expect(retries).toHaveLength(0);
  await form.getByRole("button", { name: "Confirm retry" }).click();
  await expect(workers.last()).toContainText("evt-retry");
  expect(retries).toEqual([{ operation_id: "verify", run_id: "run-orders", version: "preview-2",
    next_stage: "verify", confirmed: true, reason: "Timeout repaired" }]);
  const review = page.getByTestId("mb-delivery-review");
  await review.locator("summary").click();
  await expect(review).toContainText("Correct order total");
  await expect(review).toContainText("Outdated");
  await expect(review).toContainText("No linked CI");
  await expect(review).toContainText("Manual acceptance required");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await review.getByRole("button", { name: "Copy delivery summary" }).click();
  await expect(review).toContainText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("results/timeout.json");
  await page.screenshot({ path: info.outputPath("delivery-review.png") });
  expect(errors).toEqual([]);
});

test("run status links the single current delivery review and clears it on reconnect", async ({ page }, info) => {
  const review = { action: "approve_delivery" };
  const { answers, retries, errors } = await setup(page, review);
  const panel = page.getByTestId("mb-recovery");
  const link = panel.getByRole("link", { name: /Approve local merge/ });
  const badge = page.getByRole("button", { name: "Inbox", exact: true }).locator(".rail-nav-badge");
  await expect(badge).toHaveText("1");
  await expect(panel).toContainText("Needs your decision · 1");
  await expect(panel).not.toContainText("No pending decisions");
  await expect(link).toContainText("dev · a12345678901");
  await expect(link).toHaveAttribute("href", "/?project=ui-review&page=workflows&request=req-1&expected_run=run-orders");
  await page.screenshot({ path: info.outputPath("pending-delivery.png") });
  review.action = "confirm_delivery";
  await panel.getByRole("button", { name: "Refresh" }).click();
  await expect(panel.getByRole("link", { name: /Verify delivery/ })).toHaveCount(1);
  await expect(link).toHaveCount(0);
  const reads: string[] = [];
  page.on("request", req => {
    const path = new URL(req.url()).pathname;
    if (path.endsWith("/operator/inbox") || path.endsWith("/recovery")) reads.push(path);
  });
  review.action = "";
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(badge).toHaveCount(0, { timeout: 2500 });
  await expect(panel).toContainText("Needs your decision · 0");
  await expect(panel).toContainText("No pending decisions");
  await expect(panel.getByRole("link")).toHaveCount(0);
  expect(reads).toContain("/api/projects/ui-review/operator/inbox");
  expect(reads).toContain("/api/projects/ui-review/main-bot/threads/cart/recovery");
  expect(reads.every(path => path.startsWith("/api/projects/ui-review/"))).toBe(true);
  await page.screenshot({ path: info.outputPath("cleared-delivery.png") });
  expect([...answers, ...retries, ...errors]).toEqual([]);
});
