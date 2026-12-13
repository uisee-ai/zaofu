import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("an accepted request awaiting the consumer does not claim the workflow started", async ({ page }) => {
  await page.goto("/?fixture=agent-session");
  const receipt = page.getByTestId("fx-workflow-request");
  await expect(receipt).toContainText("Workflow start requested");
  await expect(receipt).not.toContainText("Workflow started");
  await page.reload();
  await expect(receipt).toContainText("Workflow start requested");
  await expect(receipt.getByRole("button", { name: "Start workflow" })).toHaveCount(0);
});

for (const proposedBackend of [undefined, "claude-headless"]) {
  test(`pending proposal preserves its backend (${proposedBackend ?? "unspecified"})`, async ({ page }) => {
    const { errors } = await installUiFixture(page);
    await page.addInitScript(() => {
      localStorage.setItem("zf.webActionToken", "test-token");
      localStorage.setItem("zf.operatorBackend", "codex-headless");
    });
    await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
      project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
      threads: [{ thread_id: "orders", title: "Orders", bucket: "active" }],
      counts: {}, child_activities: [], git_hooks: {},
    } }));
    const submissions: Record<string, unknown>[] = [];
    await page.route("**/kanban-agent/pending-proposals", (route) => route.fulfill({
      json: {
        schema_version: "kanban-agent.pending-proposals.v1",
        items: submissions.length ? [] : [{
          proposal_event_id: "evt-backend-proposal",
          proposal_id: "backend-proposal",
          thread_key: "orders",
          action: "workflow-start",
          valid: true,
          title: "Start workflow",
          payload: { task_id: "TASK-PROPOSED", backend: proposedBackend },
        }],
      },
    }));
    await page.route("**/actions/workflow-start", async (route) => {
      submissions.push(route.request().postDataJSON().payload);
      await route.fulfill({ json: { ok: true, status: "accepted", run_id: "workflow-test" } });
    });
    await page.goto("/?project=ui-review&page=chat");
    const proposal = page.getByTestId("mb-workflow-start-proposal");
    await expect(proposal).toHaveAttribute("data-proposal-event-id", "evt-backend-proposal");
    await proposal.getByTestId("mb-launch-workflow-btn").click();
    const receipt = page.getByTestId("mb-action-receipt-banner");
    await expect(receipt).toContainText("Workflow start requested (workflow-test)");
    await expect(receipt).not.toContainText("Workflow started");
    await expect(proposal).toHaveCount(0);
    expect(submissions).toHaveLength(1);
    expect(submissions[0].backend).toBe(proposedBackend);
    expect(submissions[0]).toMatchObject({
      task_id: "TASK-PROPOSED", proposal_event_id: "evt-backend-proposal", thread_id: "orders",
    });
    expect(errors).toEqual([]);
  });
}
