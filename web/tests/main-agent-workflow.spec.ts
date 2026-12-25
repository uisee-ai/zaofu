import { expect, test } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test("review, cancel, submit and reopen the exact workflow from the originating chat", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const origin = { surface: "kanban_agent", project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_key: "orders" };
  const input = { task_id: "T1", route_id: "delivery:prd", objective: "Fix order totals" };
  const route = { route_id: input.route_id, writer_roles: ["dev"], verify_roles: ["verifier"], kind: "prd" };
  const request = { request_id: "orders-request", origin_binding: origin, revision: 1, proposal_digest: "reviewed",
    proposal_ref: { ref: "orders-sidecar" }, kind: "prd", objective: input.objective, task_id: input.task_id };
  const requirement = { objective: input.objective, scope: ["orders/cart.ts"], acceptance: ["7 × 3 = 21"] };
  const actions: { action: string; key: string; payload: Record<string, unknown> }[] = [];
  let submitted = false;
  let stale = false;
  let requestPreviews = 0;
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: origin.project_id, conversation_id: origin.conversation_id, default_thread_id: "other",
    counts: {}, threads: [{ thread_id: "other", title: "Other", bucket: "active" },
      { thread_id: origin.thread_key, title: "Orders", bucket: "active" }], child_activities: [], git_hooks: {},
    pending_plan_requests: submitted ? [] : [{ request_id: "plan", request_event_id: "event", thread_key: origin.thread_key,
      subject_type: "task_workflow", task_id: "T1", question: "Choose workflow", options: [
        { id: "route-1", label: "Deliver", recommended: true, submit_payload: input },
      ] }],
  } }));
  await page.route("**/main-bot/workflow-preview", routeHandle => {
    const prepared = !!routeHandle.request().postDataJSON().request_id;
    const pending = prepared && ++requestPreviews === 1;
    return routeHandle.fulfill({ json: { ok: true, project_id: origin.project_id, task_id: "T1",
      route, preflight: "ready", task_contract_digest: "task", can_prepare_request: !prepared, ...requirement,
      preview_mode: prepared ? "request_graph" : "static_route",
      ...(prepared ? { ...request, revision: "1", status: "proposed" } : {}),
      ...(pending && { status: "synthesis_queued", proposal_digest: "" }),
    } });
  });
  await page.route("**/workflow-requests*", handle => handle.fulfill({ json: { items: [
    { ...request, request_id: "unrelated", origin_binding: { ...origin, thread_key: "foreign" } },
    ...(submitted ? [{ ...request, status: "running", run_id: "run-21" }]
      : actions.length ? [{ ...request, status: "proposed" }] : []),
  ] } }));
  await page.route("**/workflow-requests/orders-request", handle => handle.fulfill({ json: {
    ok: true, result: { ...request, proposal_digest: stale ? "changed" : "reviewed", status: submitted ? "running" : "proposed" },
    requirement, proposal: { approval_status: "approvable", change_mode: "unchanged" }, lifecycle: { submitted },
    links: { intake_ref: "orders", run_id: submitted ? "run-21" : "" }, artifacts: {}, operation: {},
  } }));
  await page.route("**/actions/workflow-*", handle => {
    const action = handle.request().url().split("/").pop()!;
    const body = handle.request().postDataJSON();
    actions.push({ action, key: body.idempotency_key, payload: body.payload });
    if (action === "workflow-submit") submitted = true;
    return handle.fulfill({ json: { ok: true, status: submitted ? "submitted" : "proposal_ready", request_id: request.request_id } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  await expect(page.getByTestId("mb-thread-activity")).toHaveText("Review workflow");
  await expect(page.getByTestId("mb-workflow-plan-card")).toHaveCount(1);
  await page.getByTestId("mb-preview-workflow-btn").click();
  const review = page.getByTestId("mb-wf-review");
  for (const label of ["orders/cart.ts", "dev", "7 × 3 = 21"]) await expect(review).toContainText(label);
  await page.getByTestId("mb-wf-cancel-btn").click();
  await expect(review).toHaveCount(0);
  expect(actions).toHaveLength(0);
  await page.getByTestId("mb-preview-workflow-btn").click();
  await page.route("**/actions/workflow-request", handler => handler.fulfill({
    status: 409, json: { ok: false, status: "clarification_required",
      blockers: [{ kind: "git_repository_missing", message: "No Git baseline.", fix_it: "Commit the reviewed files." }] },
  }), { times: 1 });
  await page.getByTestId("mb-wf-prepare-graph-btn").click();
  const failure = page.getByTestId("mb-workflow-preview-panel").getByRole("alert");
  await expect(failure).toContainText("No Git baseline.");
  await expect(failure).toContainText("Commit the reviewed files.");
  await expect(page.getByTestId("mb-wf-submit-prepared-btn")).toHaveCount(0);
  expect(actions).toHaveLength(0);
  await page.clock.install();
  await page.getByTestId("mb-wf-prepare-graph-btn").click();
  await expect(page.getByTestId("mb-wf-preparing")).toBeVisible();
  await expect(page.getByTestId("mb-wf-submit-prepared-btn")).toHaveCount(0);
  await page.clock.fastForward(2000);
  await expect(page.getByTestId("mb-wf-submit-prepared-btn")).toBeEnabled();
  await expect(page.getByTestId("mb-wf-preparing")).toHaveCount(0);
  await page.clock.fastForward(4500);
  expect(requestPreviews).toBe(2);
  await page.reload();
  await expect(page.getByTestId("mb-prepared-review")).toContainText("Fix order totals");
  await expect(page.getByTestId("mb-workflow-plan-card")).toHaveCount(0);
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByRole("menuitem", { name: "Workflow history" }).click();
  await page.getByTestId("mb-workflow-preview-panel").getByRole("button", { name: /Resume review/ }).click();
  const submit = page.getByTestId("mb-wf-submit-prepared-btn");
  await expect(submit).toBeEnabled();
  stale = true;
  await submit.click();
  await expect(page.getByTestId("mb-workflow-preview-panel")).toContainText("Refresh and review");
  expect(actions.map(x => x.action)).toEqual(["workflow-request"]);
  expect(actions[0].payload).toMatchObject({ task_id: "T1", thread_key: "orders", prepare_workflow: true, task_contract_digest: "task" });
  stale = false;
  await page.getByRole("button", { name: "Refresh workflow preview" }).click();
  await submit.click();
  await expect(page.getByTestId("mb-wf-open-workflows-btn")).toBeVisible();
  expect(actions.map(x => x.action)).toEqual(["workflow-request", "workflow-submit"]);
  expect(actions[1].key).toBe("web-submit-orders-request-reviewed");
  await page.reload();
  await openThreadSidebar(page);
  await expect(page.getByTestId("mb-thread-item-orders")).toHaveClass(/is-active/);
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByRole("menuitem", { name: "Workflow history" }).click();
  const history = page.getByRole("region", { name: "Workflows in this chat" });
  await expect(history).not.toContainText("unrelated");
  await history.getByRole("button", { name: /run-21/ }).click();
  await expect(page.getByRole("combobox", { name: "Select workflow" })).toHaveValue("orders-request");
  await expect(page.getByLabel("Goal context")).toContainText("Fix order totals");
  expect(new URL(page.url()).searchParams.get("expected_run")).toBe("run-21");
  expect(errors).toEqual([]);
});

test("Channel selects one event and revision and returns to the same PRD", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "other",
    counts: {}, threads: ["other", "orders"].map(thread_id => ({ thread_id, title: thread_id, bucket: "active" })),
    child_activities: [], git_hooks: {},
    pending_plan_requests: ["other-event", "orders-event"].map((event, i) => ({
      request_id: "plan-" + i, request_event_id: event, revision: 2, thread_key: "orders",
      subject_type: "task_create", question: i ? "Create order validation task?" : "Create delivery task?",
      options: [{ id: "yes", label: "Create task" }, { id: "no", label: "Skip" }],
    })),
  } }));
  const address = "/?project=ui-review&page=chat&focusThread=orders&requestEvent=orders-event&fromChannel=ch-orders&fromTopic=items&fromReview=prd-evt&rev=";
  await page.goto(address + "2");
  const card = page.locator('[data-request-event="orders-event"]');
  await expect(card).toHaveAttribute("data-recovery-focus", "true");
  await expect(page.locator('[data-recovery-focus="true"]')).toHaveCount(1);
  await expect(page.locator('[data-request-event="other-event"]')).toBeVisible();
  const back = page.getByTestId("decision-focus").getByRole("link");
  await expect(back).toHaveAttribute("href", /channel=ch-orders&thread=items&preview=prd&review=prd-evt/);
  await page.screenshot({ path: info.outputPath("plan-v2.png") });
  await page.goto(address + "1");
  await expect(card).toBeVisible();
  await expect(page.getByTestId("decision-focus")).toContainText("unavailable", { timeout: 11000 });
  await expect(page.locator('[data-recovery-focus="true"]')).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
