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

for (const [createdId, scenario] of [["UI-107", "plain"], ["", "plain"], ["UI-107", "failed"],
  ["UI-107", "prepared"], ["UI-107", "missing"]]) {
  test(`creation receipt opens ${createdId || "the board"} without trusting the proposed task ID (${scenario})`, async ({ page }) => {
    const { errors } = await installUiFixture(page, { snapshot: { tasks: [] } });
    await page.addInitScript(() => localStorage.setItem("zf.webActionToken", "test-token"));
    await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
      project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
      threads: [{ thread_id: "orders", title: "Orders", bucket: "active" }],
      counts: {}, child_activities: [], git_hooks: {},
    } }));
    let calls = 0;
    await page.route("**/kanban-agent/pending-proposals", route => route.fulfill({ json: {
      schema_version: "kanban-agent.pending-proposals.v1",
      items: calls ? [] : [{
        proposal_event_id: "evt-order", proposal_id: "order", thread_key: "orders", action: "create-task",
        valid: true, title: "Share owner filters", payload: { title: "Share owner filters", task_id: "UI-OLD", prepare_workflow: scenario !== "plain",
          contract: scenario === "prepared" ? { scope: ["desk/counts.py", "tests/test_counts.py"] } : {} },
      }],
    } }));
    await page.route("**/actions/create-task", route => {
      calls++;
      expect(route.request().postDataJSON().idempotency_key).toContain("evt-order");
      const preparation = scenario === "failed"
        ? { ok: false, reason: "Main Agent PRD does not match the approved task and origin" }
        : scenario === "prepared" ? { ok: true, request_id: "req-3", status: "synthesis_queued" } : {};
      return route.fulfill({ json: { ok: true, status: "completed", task_id: createdId, workflow_preparation: preparation } });
    });
    await page.route("**/tasks/UI-107", route => route.fulfill({ json: {
      task: { id: "UI-107", title: "Share owner filters", status: "ready" }, events: [], contract: {},
    } }));
    await page.goto("/?project=ui-review&page=chat");
    const card = page.getByTestId("mb-action-proposal-card");
    if (scenario === "prepared") await expect(card).toContainText("desk/counts.py, tests/test_counts.py");
    if (scenario === "failed") await expect(card).toContainText("A Light workflow may write across the project.");
    if (scenario === "plain") await expect(card).not.toContainText("No file limit");
    await page.getByTestId("mb-approve-proposal-btn").click();
    const receipt = page.getByTestId("mb-action-receipt-banner");
    await expect(receipt).toContainText("Task created");
    await expect(receipt).not.toContainText("UI-OLD");
    await expect(receipt).toHaveAttribute("role", ["failed", "missing"].includes(scenario) ? "alert" : "status");
    if (scenario === "failed") await expect(receipt).toContainText("original PRD approval");
    if (scenario === "missing") await expect(receipt).toContainText("unconfirmed");
    if (scenario === "prepared") {
      await expect(receipt).toContainText("Workflow requested");
      await expect(receipt.getByRole("button", { name: "View Workflows" })).toBeVisible();
    }
    await expect(receipt).not.toContainText("Workflow started");
    await receipt.getByTestId("mb-receipt-jump-btn").click();
    await expect(page).toHaveURL(url => url.searchParams.get("project") === "ui-review"
      && url.searchParams.get("page") === (createdId ? "task" : "board")
      && url.searchParams.get("task") === (createdId || null));
    if (createdId) await expect(page.getByText("Share owner filters", { exact: true }).first()).toBeVisible();
    expect(calls).toBe(1);
    expect(errors).toEqual([]);
  });
}
