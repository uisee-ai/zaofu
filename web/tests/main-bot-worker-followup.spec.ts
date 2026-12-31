import { test, expect } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

for (const accepted of [false, true]) {
test(accepted ? "lost follow-up response reconciles one dispatch and preserves pending acceptance"
  : "unconfirmed follow-up retries the same request only after explicit review", async ({ page }) => {
  let reconciled = false;
  let receipt = "";
  const reads: string[] = [];
  const fixture = await installUiFixture(page);
  const attempts: Record<string, string>[] = [];
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    counts: {}, threads: [], git_hooks: {}, child_activities: [
      { report_id: "other", thread_id: "other", role: "other worker", summary: "private to another thread" },
      { report_id: "evt-original", thread_id: "orders", role: "dev-1", task_id: "T1", status: "terminal",
        dispatch_id: "D1", checkout_id: "linked", head: "7654321", branch: "feature", summary: "Zero quantity = 0",
        task_status: "in_progress", follow_ups: !reconciled && attempts.length < 2 ? [] : [{
          turn_id: "follow-1", question: "Try a negative quantity", answer: "Actual -7. Requirement unmet.", state: "completed",
        }] },
    ],
  } }));
  await page.route("**/main-bot/worker-reports/evt-original/follow-ups", (route) => {
    attempts.push(route.request().postDataJSON());
    if (!receipt) receipt = route.request().headers()["x-zf-receipt-id"];
    return attempts.length === 1
      ? route.fulfill({ status: 503, json: { detail: "Transport timeout" } })
      : route.fulfill({ status: 202, json: { ok: true, turn_id: "follow-1" } });
  });
  await page.route("**/main-bot/threads/orders/receipts/*", (route) => {
    expect(route.request().method()).toBe("GET");
    reads.push(route.request().url().split("/").pop()!);
    reconciled = accepted;
    return route.fulfill({ json: accepted ? { kind: "dispatch", status: "accepted", turn_id: "follow-1" } : { status: "unknown" } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await page.getByRole("button", { name: /Background activity.*0 active.*1 total/ }).click();
  const report = page.getByTestId("mb-worker-report");
  await expect(report).toHaveCount(1);
  await expect(report).toContainText("Select the original worktree");
  await expect(report.getByRole("button")).toHaveCount(0);
  await page.getByRole("combobox", { name: "Worktree" }).selectOption("linked");
  const input = report.getByRole("textbox");
  await input.fill("Try a negative quantity");
  await report.getByRole("button", { name: "Follow up read-only" }).click();
  await expect(report.getByRole("alert")).toContainText("Transport timeout");
  await expect(input).toHaveValue("Try a negative quantity");
  await input.press("Enter");
  await expect(report.getByRole("alert")).toContainText("Check the unconfirmed request");
  expect(attempts).toHaveLength(1);
  const panel = page.getByTestId("mb-receipts");
  await panel.getByRole("button", { name: "Check results" }).click();
  if (accepted) {
    await expect(panel).toContainText("follow-1");
    await panel.getByRole("button", { name: "Done" }).click();
  } else {
    await expect(panel).toContainText("Result unknown");
    await panel.getByRole("button", { name: "Allow a new request" }).click();
    await input.press("Enter");
  }
  expect(reads).toEqual([receipt]);
  await expect(report).toContainText("Actual -7");
  await expect(report).toContainText("Acceptance pending");
  await expect(report).toContainText("Zero quantity = 0");
  expect(attempts).toHaveLength(accepted ? 1 : 2);
  expect(attempts[0]).toMatchObject({ checkout_id: "linked", head: "7654321", thread_id: "orders", request_id: expect.any(String) });
  if (!accepted) expect(attempts[1]).toEqual(attempts[0]);
  expect(fixture.errors).toEqual([]);
});
}
