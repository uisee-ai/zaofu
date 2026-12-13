import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

async function openThread(page: Page) {
  const fixture = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    counts: {}, threads: [{ thread_id: "orders", title: "Orders", bucket: "active" },
      { thread_id: "other", title: "Other", bucket: "active" }], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/model-catalog?**", (route) => route.fulfill({ json: {
    backend: "codex-headless", models: [{ model: "gpt", label: "GPT", default: true, default_effort: "medium", efforts: ["medium"] }],
  } }));
  await page.goto("/?project=ui-review&page=chat");
  await openThreadSidebar(page);
  await expect(page.getByTestId("mb-thread-item-orders")).toHaveClass(/is-active/);
  return fixture;
}

test("lost response survives refresh, stays in its original thread and checking never resends", async ({ page }, info) => {
  const { errors } = await openThread(page);
  const sends: string[] = [];
  const reads: string[] = [];
  let client = "";
  let outcome = "unknown";
  await page.route("**/actions/chat-orchestrator", (route) => {
    const headers = route.request().headers();
    sends.push(headers["x-zf-receipt-id"]);
    client = headers["x-zf-client-id"];
    return route.abort("failed");
  });
  await page.route("**/main-bot/threads/orders/receipts/*", (route) => {
    expect(route.request().method()).toBe("GET");
    expect(route.request().headers()["x-zf-client-id"]).toBe(client);
    reads.push(route.request().url().split("/").at(-1)!);
    return route.fulfill({ json: { kind: "send", status: outcome, turn_id: outcome === "accepted" ? "turn-once" : "" } });
  });
  const text = "Private test input";
  await page.getByTestId("mb-composer-textarea").fill(text);
  await page.getByTestId("mb-send-btn").click();
  const panel = page.getByTestId("mb-receipts");
  await expect(panel).toBeVisible();
  expect(sends[0]).toMatch(/^[a-f0-9]{32}$/);
  const stored = await page.evaluate(() => Object.entries(localStorage).filter(([key]) => key.startsWith("zf.chat.receipt")));
  expect(JSON.stringify(stored)).not.toContain(text);
  await page.reload();
  await expect(panel).toBeVisible();
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-other").getByText("Other").click();
  await expect(panel).toHaveCount(0);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  await panel.getByRole("button", { name: "Check results" }).click();
  await expect(panel).toContainText("Result unknown");
  await page.getByTestId("mb-composer-textarea").fill(text);
  await page.getByTestId("mb-send-btn").click();
  await expect(page.getByTestId("mb-status-banner")).toContainText("Check the unconfirmed request");
  outcome = "accepted";
  await panel.getByRole("button", { name: "Check results" }).click();
  await expect(panel).toContainText("turn-once");
  await page.screenshot({ path: info.outputPath("receipt-recovered.png") });
  expect(sends).toHaveLength(1);
  expect(reads).toEqual([sends[0], sends[0]]);
  await panel.getByRole("button", { name: "Done" }).click();
  await expect(panel).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("bug report adds scoped steps to a draft and compares matching test identities", async ({ page }, info) => {
  const { errors, writes } = await openThread(page);
  const testCase = { path: "order.test.cjs", command: "node --test order.test.cjs", blob: "fixed-test" };
  const failed = { ...testCase, id: "first", status: "failed", head: "h", tree: "before", stale: true,
    summary: "10 != 21", created_at: "2026-01-01" };
  const passed = { ...failed, id: "second", status: "passed", tree: "after", stale: false,
    previous_failure_id: "first", summary: "21" };
  await page.route("**/main-bot/threads/orders/review?*", (route) => route.fulfill({ json: {
    checkout_id: "primary", head: "h", workspace_tree: "after", target_tree: "after", base_tree: "before",
    rows: [], checks: [passed, failed], tests: [testCase], turns: [], files: [], checkpoint_id: "",
  } }));
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  if (!await page.getByTestId("mb-right-surface").isVisible()) await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-surface-tab-operations").click();
  await page.getByTestId("mb-ops-bug").click();
  const panel = page.getByTestId("mb-bug-regression");
  await panel.getByLabel("Evidence source").selectOption("log");
  await panel.getByLabel("Bug evidence").fill("TOKEN=never-forward\nAssertionError: 10 != 21");
  await panel.getByLabel("Inputs and steps, one per line").fill("Price 7\nQuantity 3");
  await panel.getByLabel("Expected result").fill("Total 21");
  await expect(panel.getByTestId("mb-bug-pair")).toContainText("before");
  await panel.getByText("Review reproduction steps").click();
  await expect(panel).toContainText("AssertionError");
  await page.screenshot({ path: info.outputPath("bug-steps.png") });
  await panel.getByRole("button", { name: "Add reproduction steps to draft" }).click();
  const draft = page.getByTestId("mb-composer-textarea");
  for (const expected of ["Price 7", "Quantity 3", "Total 21", "AssertionError", "primary", "after"]) {
    await expect(draft).toHaveValue(new RegExp(expected));
  }
  await expect(draft).not.toHaveValue(/never-forward/);
  expect(writes.filter((entry) => /checks|chat-orchestrator/.test(entry.path))).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("Agent sees only selected bug material, verifies its version and never runs a test automatically", async ({ page }) => {
  const { errors, writes } = await openThread(page);
  const calls: Record<string, string>[] = [];
  await page.route("**/main-bot/threads/orders/review?*", (route) => route.fulfill({ json: {
    checkout_id: "primary", head: "h", workspace_tree: "before", target_tree: "before", base_tree: "before",
    rows: [], checks: [], tests: [], turns: [], files: [], checkpoint_id: "",
  } }));
  await page.route("**/main-bot/threads/orders/operations/analyze", (route) => {
    const body = route.request().postDataJSON();
    calls.push(body);
    if (body.verify_version) return route.fulfill({ json: { kind: "bug", version: "orders-review" } });
    return route.fulfill({ json: { kind: "bug", version: "orders-review", head: "h", tree: "before",
      artifact_ref: { ref: "advice/bug.json" }, advice: {
        steps: [body.image_data_url ? "Select the three items in the cart" : "Enter a price and quantity"],
        questions: ["Is tax enabled?"], tests: ["Assert the total is 21"] },
    } });
  });
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  if (!await page.getByTestId("mb-right-surface").isVisible()) await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-surface-tab-operations").click();
  await page.getByTestId("mb-ops-bug").click();
  const panel = page.getByTestId("mb-bug-regression");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Separate draft");
  await panel.getByLabel("Bug evidence").fill("7 x 3 shows 10");
  const png = await panel.getByLabel("Bug evidence").screenshot();
  await panel.getByLabel("Bug evidence").fill("TOKEN=private\n7 x 3 shows 10");
  await page.getByTestId("mb-composer").locator('input[type="file"]').setInputFiles({
    name: "cart.png", mimeType: "image/png", buffer: png,
  });
  const image = panel.getByRole("checkbox", { name: /Include screenshot/ });
  await expect(image).not.toBeChecked();
  const generate = panel.getByRole("button", { name: "Generate reproduction steps" });
  await generate.click();
  await expect(panel).toContainText("Enter a price and quantity");
  expect(calls[0]).toMatchObject({ kind: "bug", confirmed: true, checkout_id: "primary",
    backend: "codex-headless", model: "gpt", reasoning_effort: "medium" });
  expect(calls[0].image_data_url).toBeUndefined();
  expect(calls[0].objective).not.toMatch(/private|Separate draft|cart.png/);
  await image.check();
  await expect(panel).not.toContainText("Enter a price and quantity");
  await generate.click();
  await expect(panel).toContainText("Select the three items in the cart");
  expect(calls[1].image_data_url).toBe("data:image/png;base64," + png.toString("base64"));
  await expect(draft).toHaveValue("Separate draft");
  await panel.getByRole("button", { name: "Add reproduction steps to draft" }).click();
  await expect(draft).toHaveValue(/Separate draft[\s\S]*Select the three items[\s\S]*Is tax enabled/);
  expect(calls[2]).toEqual({ ...calls[1], verify_version: "orders-review", verify_ref: "advice/bug.json" });
  expect(writes.filter((entry) => /checks|chat-orchestrator/.test(entry.path))).toHaveLength(0);
  expect(errors).toEqual([]);
});
