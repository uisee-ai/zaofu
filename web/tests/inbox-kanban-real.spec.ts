import { expect, test } from "@playwright/test";

test("Kanban questions stay in their conversation and answers continue to a proposal", async ({ page, request }) => {
  test.setTimeout(60_000);
  test.skip(process.env.ZF_INBOX_BROWSER_FIXTURE !== "kanban", "requires the isolated Kanban fixture");
  await page.addInitScript(() => localStorage.setItem("zf.webActionToken", "zf-isolated-inbox-browser"));
  const workspace = await (await request.get("/api/workspace/projects")).json();
  const project = String(workspace.active_project_id);
  const inboxApi = `/api/projects/${encodeURIComponent(project)}/operator/inbox`;
  const before = await (await request.get(inboxApi)).json();
  expect(before.items).toHaveLength(0);
  const eventsBefore = await (await request.get(`/api/projects/${encodeURIComponent(project)}/events?type=kanban.agent.plan.requested`)).json();
  const eventId = eventsBefore.items[0].id;
  await page.goto(`/?project=${encodeURIComponent(project)}&page=inbox`);
  await expect(page.locator(".inbox-pending-count")).toHaveText("0");
  await page.goto(`/?project=${encodeURIComponent(project)}&page=project&agent=open&agent_thread=thread-inbox&agent_request=${eventId}`);
  await expect(page).toHaveURL(/focusThread=thread-inbox/);
  await expect(page).toHaveURL(new RegExp(`requestEvent=${eventId}`));
  const question = page.locator(`[data-request-event="${eventId}"][data-request-revision="1"]`);
  await expect(question).toHaveAttribute("data-recovery-focus", "true");
  await expect(question).toContainText("How should this Task run?");
  await question.getByTestId("mb-plan-option-delivery").click();
  await question.getByTestId("mb-preview-workflow-btn").click();
  await expect(page.getByTestId("mb-wf-prepare-graph-btn")).toBeVisible();
  await page.getByTestId("mb-wf-cancel-btn").click();
  await expect(question).toBeVisible();
  await question.getByTestId("mb-preview-workflow-btn").click();
  const prepared = page.waitForResponse(response => response.url().endsWith("/actions/workflow-request"));
  await page.getByTestId("mb-wf-prepare-graph-btn").click();
  const proposal = await (await prepared).json();
  expect(proposal.status).toBe("proposal_ready");
  expect(proposal.origin_binding.thread_key).toBe("thread-inbox");
  await expect(page.getByTestId("mb-wf-review")).toBeVisible();
  const after = await (await request.get(inboxApi)).json();
  expect(after.items).toHaveLength(1);
  expect(after.items[0]).toMatchObject({
    approval_ref: `workflow:${proposal.request_id}:r${proposal.request_revision}`,
    deep_link: `?page=workflows&request=${proposal.request_id}`,
    status: "pending", actions: [],
  });
  const proposals = await (await request.get(`/api/projects/${encodeURIComponent(project)}/events?type=workflow.request.proposed`)).json();
  expect(proposals.items).toHaveLength(1);
  expect(proposals.items[0].id).toBe(after.items[0].created_event_id);
  const events = await (await request.get(`/api/projects/${encodeURIComponent(project)}/events?type=workflow.invoke.requested`)).json();
  expect(events.items).toHaveLength(0);
});
