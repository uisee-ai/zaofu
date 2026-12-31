import { expect, test, type Page } from "@playwright/test";

function request(id: string) {
  return { request_id: id, objective: `Objective ${id}`, status: "proposed", kind: "issue", revision: 1, proposal_digest: `digest-${id}`, proposal_ref: { ref: `${id}.json` } };
}
function detail(id: string, queueStatus = "") {
  return { result: request(id), requirement: { objective: `Objective ${id}`, acceptance: ["Test this change"] },
    proposal: { approval_status: "approvable", stage_graph: { nodes: [] } }, operation: { queue_status: queueStatus },
    artifacts: { effective_config: { yaml: "spec: {}\n" } }, lifecycle: {}, links: {} };
}
async function routes(page: Page) {
  await page.route("**/api/projects/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/workflow-requests")) await route.fulfill({ json: { items: [request("A"), request("B")] } });
    else if (path.endsWith("/graph")) await route.fulfill({ json: {
      scope: { request_id: path.split("/").at(-2), source_seq: 1, head_seq: 1, revision: 1 },
      nodes: [], edges: [], plans: [], diagnostics: [], versions: [], timeline: [], capabilities: {},
    } });
    else if (path.includes("/workflow-requests/")) await route.fulfill({ json: detail(path.split("/").pop()!) });
    else await route.fulfill({ json: { ok: true, fields: {} } });
  });
}

async function openRaw(page: Page) {
  const graph = page.getByRole("region", { name: "Workflow 图工作台" });
  await graph.getByRole("button", { name: "执行 Graph", exact: true }).click();
  await graph.getByRole("button", { name: "Raw", exact: true }).click();
  await expect(page.getByTestId("workflow-start")).toBeVisible();
}

for (const failed of [false, true]) test(`late ${failed ? "error" : "detail"} cannot replace the selected Workflow or its action`, async ({ page }) => {
  await routes(page);
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/workflow-requests/A", async (route) => {
    await delayed;
    await route.fulfill({ status: failed ? 500 : 200, json: detail("A") }).catch(() => {});
  });
  await page.goto("/tests/inbox-workflow.html?surface=workflow&graph=workflow");
  await page.getByLabel("Select workflow").selectOption("B");
  await openRaw(page);
  await expect(page.getByLabel("Select workflow")).toHaveValue("B");
  release();
  await page.evaluate(() => new Promise(requestAnimationFrame));
  await expect(page.getByLabel("Select workflow")).toHaveValue("B");
  await expect(page.locator(".workflow-proposal-notice.tone-error")).toHaveCount(0);
  await page.getByTestId("workflow-start").click();
  await expect(page.getByTestId("actions")).toContainText('"request_id":"B"');
});

test("project change hides old Workflow details while new identity loads", async ({ page }) => {
  await routes(page);
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/projects/b/workflow-requests*", async (route) => {
    await delayed;
    await route.fulfill({ json: { items: [request("NEW")] } });
  });
  await page.goto("/tests/inbox-workflow.html?graph=workflow");
  await openRaw(page);
  await page.getByRole("button", { name: "Switch project" }).click();
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
  release();
  await expect(page.getByLabel("Select workflow")).toHaveCount(0);
  await openRaw(page);
  await page.getByTestId("workflow-start").click();
  await expect(page.getByTestId("actions")).toContainText('"request_id":"NEW"');
});

test("an old project's delayed list cannot select an action in the new project", async ({ page }) => {
  await routes(page);
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/projects/a/workflow-requests*", async (route) => {
    await delayed;
    await route.fulfill({ json: { items: [request("OLD")] } }).catch(() => {});
  });
  await page.goto("/tests/inbox-workflow.html?graph=workflow");
  await page.getByRole("button", { name: "Switch project" }).click();
  await expect(page.getByLabel("Select workflow")).toHaveValue("A");
  release();
  await page.evaluate(() => new Promise(requestAnimationFrame));
  await expect(page.getByRole("option", { name: /^OLD/ })).toHaveCount(0);
  await openRaw(page);
  await page.getByTestId("workflow-start").click();
  await expect(page.getByTestId("actions")).toContainText('"project":"b"');
});

test("a response bound to a different Request cannot expose approval actions", async ({ page }) => {
  await routes(page);
  await page.route("**/workflow-requests/A", (route) => route.fulfill({ json: detail("OTHER") }));
  await page.goto("/tests/inbox-workflow.html?graph=workflow");
  await expect(page.locator(".workflow-proposal-notice.tone-error")).toContainText("identity mismatch");
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
});

test("slow preparation polls do not overlap or create an extra ordinary poll", async ({ page }) => {
  await page.clock.install();
  await routes(page);
  let calls = 0;
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/workflow-requests/A", async (route) => {
    calls += 1;
    if (calls > 1) await delayed;
    await route.fulfill({ json: detail("A", "running") }).catch(() => {});
  });
  await page.goto("/tests/inbox-workflow.html?graph=workflow");
  await expect(page.getByLabel("Select workflow")).toHaveValue("A");
  await expect(page.getByRole("region", { name: "Workflow 图工作台" })).toBeVisible();
  const initial = calls;
  await page.clock.runFor(1600);
  await expect.poll(() => calls).toBe(initial + 1);
  await page.clock.runFor(16_000);
  expect(calls).toBe(initial + 1);
  await expect(page.getByRole("alert")).toContainText("Refresh timed out");
  await page.clock.runFor(15_000);
  await expect.poll(() => calls).toBe(initial + 2);
  release();
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("Inbox read state stays separate from decisions and retains current unread selection", async ({ page }) => {
  const items = [
    { id: "approval", title: "Review proposal", kind: "approval", reviewable: true, status: "pending", unread: false, actionability: "human_required", actions: [{ action: "approve", label: "Approve" }] },
    { id: "report-a", title: "Decision request", kind: "approval", reviewable: true, status: "pending", unread: true, read_version: "v1:a", actionability: "human_required", actions: [] },
    { id: "report-b", title: "Decision request", kind: "approval", reviewable: true, status: "pending", unread: true, read_version: "v1:b", actionability: "human_required", actions: [] },
  ];
  const actions: string[] = [];
  let failRead = true;
  await page.route("**/api/projects/**", async (route) => {
    const action = route.request().url().split("/").pop()!;
    if (route.request().method() === "POST") {
      actions.push(action);
      if (failRead) {
        failRead = false;
        await route.fulfill({ json: { ok: false, reason: "Read was rejected" } });
        return;
      }
      const payload = route.request().postDataJSON().payload;
      for (const item of items) if (action === "inbox-all-read" || payload.item_id === item.id) item.unread = false;
      await route.fulfill({ json: { ok: true } });
    } else await route.fulfill({ json: { items, pending: items, summary: { action_required_pending: 1, unread: items.filter((item) => item.unread).length }, policy: {} } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  const row = (id: string) => page.locator(`[data-inbox-id="${id}"]`);
  await expect(row("approval")).toContainText("Needs action");
  await expect(row("approval").locator(".operator-inbox-unread-dot")).toHaveCount(0);
  await expect(page.locator(".inbox-queue").getByText("Decision request", { exact: true })).toHaveCount(2);
  await page.getByRole("checkbox", { name: "Unread", exact: true }).check();
  await row("report-a").click();
  await expect(page.getByText("Read was rejected", { exact: true })).toBeVisible();
  await expect(row("report-a").locator(".operator-inbox-unread-dot")).toHaveCount(1);
  await row("report-a").click();
  await expect(row("report-a").locator(".operator-inbox-unread-dot")).toHaveCount(0);
  await expect(row("report-a")).toBeVisible();
  await page.getByRole("button", { name: "Mark all read" }).click();
  await page.getByRole("checkbox", { name: "Unread", exact: true }).uncheck();
  await page.getByRole("button", { name: "Needs action", exact: true }).click();
  await expect(row("approval")).toBeVisible();
  expect(actions).toEqual(["inbox-item-read", "inbox-item-read", "inbox-all-read"]);
});

test("a pending Inbox poll cannot undo an accepted read acknowledgement", async ({ page }) => {
  await page.clock.install();
  let unread = true;
  let holdPoll = false;
  let held = false;
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/projects/**", async (route) => {
    if (route.request().method() === "POST") {
      unread = false;
      await route.fulfill({ json: { ok: true } });
      return;
    }
    const item = { id: "report", title: "Report", kind: "approval", reviewable: true, status: "pending", actionability: "human_required", unread };
    if (holdPoll) { holdPoll = false; held = true; await delayed; }
    await route.fulfill({ json: { items: [item], pending: [item], summary: { unread: item.unread ? 1 : 0 }, policy: {} } }).catch(() => {});
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  await expect(page.locator(".inbox-queue .operator-inbox-unread-dot")).toHaveCount(1);
  holdPoll = true;
  await page.clock.runFor(15_100);
  await expect.poll(() => held).toBe(true);
  await page.getByRole("button", { name: "Mark read", exact: true }).click();
  await expect(page.locator(".inbox-queue .operator-inbox-unread-dot")).toHaveCount(0);
  release();
  await page.clock.runFor(200);
  await expect(page.locator(".inbox-queue .operator-inbox-unread-dot")).toHaveCount(0);
});

test("Inbox row read control acknowledges only its own item", async ({ page }) => {
  const items = ["first", "second"].map(id => ({ id, title: `Report ${id}`, kind: "approval", reviewable: true, status: "pending", actionability: "human_required", unread: true }));
  const reads: string[] = [];
  await page.route("**/api/projects/**", async route => {
    if (route.request().method() === "POST") {
      const id = route.request().postDataJSON().payload.item_id;
      reads.push(id);
      items.find(item => item.id === id)!.unread = false;
      return route.fulfill({ json: { ok: true } });
    }
    return route.fulfill({ json: { items, pending: items, summary: { unread: items.filter(item => item.unread).length }, policy: {} } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  await page.getByRole("button", { name: "Mark read: Report second" }).click();
  await expect(page.getByRole("button", { name: "Mark read: Report second" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Mark read: Report first" })).toBeVisible();
  await expect(page.locator('[data-inbox-id="second"]')).toHaveAttribute("aria-pressed", "true");
  expect(reads).toEqual(["second"]);
  await page.setViewportSize({ width: 320, height: 844 });
  await page.locator('[data-inbox-id="first"]').click();
  await expect(page.locator(".inbox-reading-pane").getByRole("button", { name: "Mark read", exact: true })).toHaveCount(0);
  expect(reads).toEqual(["second", "first"]);
});

test("Inbox owner preview waits for bound refs before answering", async ({ page }) => {
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => { release = resolve; });
  const actions: { action: string; payload: Record<string, unknown> }[] = [];
  const item = { id: "approval:owner-review", kind: "approval", reviewable: true, status: "pending", title: "Owner review", plan_id: "PLAN-1", created_event_id: "evt-owner-review",
    actionability: "human_required", owner_route: "plan_synth_owner_decision", approval_ref: "owner-review",
    proposal_ref: "proposal.json", eval_ref: "evaluation.json" };
  await page.route("**/api/projects/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") {
      actions.push({ action: path.split("/").pop()!, payload: route.request().postDataJSON().payload });
      await route.fulfill({ json: { ok: true } });
    } else if (path.endsWith("/operator/inbox")) {
      await delayed;
      await route.fulfill({ json: { items: [item], pending: [item], summary: { action_required_pending: 1 }, policy: {} } }).catch(() => {});
    } else await route.fulfill({ json: { plan_id: "PLAN-1", status: "pending", requested_event_id: "evt-owner-review", content_kind: "full", markdown: "# Review scope",
      refs: {}, artifacts: [], actions: { approve: "replan-approve", reject: "replan-reject" } } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox&plan=PLAN-1");
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  const button = dialog.getByRole("button", { name: "提交答复并重新规划", exact: true });
  await expect(dialog.getByRole("button", { name: "Approve decisions", exact: true })).toHaveCount(0);
  await dialog.getByRole("textbox", { name: "Owner 答复内容" }).fill("revise scope");
  await expect(button).toBeDisabled();
  release();
  await expect(button).toBeEnabled();
  await button.click();
  await expect.poll(() => actions.length).toBe(1);
  expect(actions[0]).toMatchObject({ action: "replan-reject", payload: { approval_ref: "owner-review", proposal_ref: "proposal.json", eval_ref: "evaluation.json", reason: "revise scope" } });
});

test("an old Plan preview cannot answer a newer owner request", async ({ page }) => {
  const item = { id: "approval:owner-review", kind: "approval", reviewable: true, status: "pending", title: "Owner review", plan_id: "PLAN-1",
    created_event_id: "evt-new", actionability: "human_required", owner_route: "plan_synth_owner_decision",
    approval_ref: "owner-review", proposal_ref: "proposal.json", eval_ref: "evaluation.json" };
  await page.route("**/api/projects/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/operator/inbox")) await route.fulfill({ json: { items: [item], pending: [item], summary: { action_required_pending: 1 }, policy: {} } });
    else await route.fulfill({ json: { plan_id: "PLAN-1", status: "pending", requested_event_id: "evt-old", content_kind: "full",
      markdown: "# Old review", refs: {}, artifacts: [], actions: { approve: "replan-approve", reject: "replan-reject" } } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox&plan=PLAN-1");
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await dialog.getByRole("textbox", { name: "Owner 答复内容" }).fill("answer for the old request");
  await expect(dialog.getByRole("button", { name: "提交答复并重新规划", exact: true })).toBeDisabled();
});

test("Board summarizes blockers while List retains details and outcomes", async ({ page }) => {
  await page.goto("/tests/inbox-workflow.html?surface=board");
  const card = page.locator('[data-task-id="TASK-1"]');
  await expect(card).toContainText("Ship checkout");
  await expect(card).toContainText("Blocked");
  await expect(card).not.toContainText("Waiting for owner");
  await expect(card.locator(".task-assignee-avatar")).toHaveAttribute("title", "Assignee · @dev-1");
  await expect(card).not.toContainText(/internal-|Internal verify|secret-skill|rework|ctx|fanout/);
  await expect(page.locator('[data-task-id="TASK-2"]')).toContainText("cancelled");
  await expect(page.locator('[data-task-id="TASK-3"]')).not.toContainText("fanout_queue");
  await page.getByRole("button", { name: "List", exact: true }).click();
  const rows = page.locator(".workbench-task-list");
  await expect(rows).toContainText("Waiting for owner");
  await expect(rows).not.toContainText(/internal-|tokens|ctx|tok |fanout_queue/);
  await rows.locator(".workbench-task-row").filter({ hasText: "Ship checkout" }).click();
  const reader = page.getByRole("region", { name: "任务详情" });
  await expect(reader).toContainText("Waiting for owner");
  await expect(reader).not.toContainText("internal-route");
  await page.getByRole("button", { name: "返回看板" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});


for (const failed of [false, true]) test(`a late Workflow ${failed ? "error" : "response"} cannot reset an active Preview review`, async ({ page }) => {
  await page.clock.install();
  await routes(page);
  let reads = 0;
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let completed!: () => void;
  const answered = new Promise<void>(resolve => { completed = resolve; });
  await page.route("**/workflow-requests/A", async route => {
    reads++;
    const value = detail("A");
    if (reads > 1) {
      await delayed;
      value.result.revision = 2;
      value.result.proposal_digest = "new-generation";
    }
    await route.fulfill({ status: reads > 1 && failed ? 500 : 200, json: value }).catch(() => {});
    if (reads > 1) completed();
  });
  await page.route("**/workflow-preview-review", route => {
    const body = route.request().postDataJSON();
    return route.fulfill({ json: body.operation === "context"
      ? { ok: true, fields: { "requirement.acceptance.0": { value: "Test this change", editable: true } } }
      : { ok: true, draft_ref: { ref: "fixture-draft" }, changes: [{ field: "requirement.acceptance.0", before: "Test this change", after: "Keep this draft" }] } });
  });
  try {
    await page.goto("/tests/inbox-workflow.html?graph=workflow");
    await openRaw(page);
    await expect(page.getByTestId("workflow-start")).toBeEnabled();
    await expect(page.getByRole("region", { name: "Workflow 图工作台" })).toBeVisible();
    await page.clock.runFor(8100);
    await expect.poll(() => reads).toBe(2);
    await page.getByRole("button", { name: "Agent", exact: true }).click();
    await page.getByLabel("Preview discussion").fill("Keep the pending review");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.getByTestId("review-diff")).toContainText("Keep this draft");
    release(); await answered;
    await page.clock.runFor(200);
    await expect(page.getByTestId("review-diff")).toContainText("Keep this draft");
    await expect(page.getByTestId("workflow-start")).toBeDisabled();
    await expect(page.locator(".workflow-proposal-notice.tone-error")).toHaveCount(0);
  } finally { release(); }
});


test("Owner questions remain answerable when candidate body is unavailable", async ({ page }) => {
  const item = { id: "approval:owner-missing", kind: "approval", reviewable: true, status: "pending", title: "Owner missing candidate", plan_id: "PLAN-MISSING",
    created_event_id: "evt-owner-missing", actionability: "human_required", owner_route: "plan_synth_owner_decision",
    approval_ref: "owner-missing", proposal_ref: "proposal.json", eval_ref: "evaluation.json", preview: { available: false } };
  await page.route("**/api/projects/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") await route.fulfill({ json: { ok: true } });
    else if (path.endsWith("/operator/inbox")) await route.fulfill({ json: { items: [item], pending: [item], summary: { action_required_pending: 1 }, policy: {} } });
    else await route.fulfill({ json: { plan_id: "PLAN-MISSING", status: "pending", requested_event_id: "evt-owner-missing", content_kind: "unavailable",
      markdown: "", content_error: "candidate missing", owner_decision_items: [{ decision_id: "SCOPE-01", question: "Which scope?" }],
      refs: {}, artifacts: [], actions: { approve: "replan-approve", reject: "replan-reject" } } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  await page.getByTestId("inbox-queue-item").click();
  const open = page.getByRole("button", { name: "Review questions and reply", exact: true });
  await expect(open).toBeEnabled();
  await open.click();
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await expect(dialog.getByRole("alert")).toContainText("完整计划不可用");
  await expect(dialog.getByRole("region", { name: "Owner 答复" })).toContainText("Which scope?");
  await dialog.getByRole("textbox", { name: "Owner 答复内容" }).fill("SCOPE-01: retain the existing scope");
  await expect(dialog.getByRole("button", { name: "提交答复并重新规划", exact: true })).toBeEnabled();
  await expect(dialog.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
});

for (const valid of [true, false]) test(`inline approval rechecks ${valid ? "matching" : "damaged"} evidence`, async ({ page }) => {
  const item = { id: "item-1", kind: "plan_approval", status: "pending", title: "Export",
    plan_id: "plan-1", created_event_id: "request-1", actionability: "human_required", preview: { available: true } };
  const writes: string[] = [];
  await page.route("**/api/projects/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") {
      writes.push(path.split("/").pop()!);
      await route.fulfill({ json: { ok: true } });
    } else if (path.endsWith("/operator/inbox")) {
      await route.fulfill({ json: { items: [item], pending: [item], summary: { action_required_pending: 1 } } });
    } else {
      await route.fulfill({ json: { plan_id: item.plan_id, requested_event_id: item.created_event_id,
        status: "pending", content_kind: "full_plan", markdown: "# Export", refs: {}, artifacts: [],
        artifacts_error: valid ? "" : "task map mismatch", actions: { approve: "plan-approve" } } });
    }
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  await page.locator(".inbox-reading-pane").getByRole("button", { name: "Approve", exact: true }).click();
  if (valid) {
    await expect.poll(() => writes).toEqual(["plan-approve"]);
  } else {
    await expect(page.getByRole("dialog").getByRole("alert")).toContainText("task map mismatch");
    expect(writes).toEqual([]);
  }
});

test("a stale approval stays visible inside the plan dialog and locks the resolved form", async ({ page }, info) => {
  const item = { id: "item-1", kind: "plan_approval", status: "pending", title: "Export",
    plan_id: "plan-1", created_event_id: "request-1", actionability: "human_required", preview: { available: true } };
  let attempts = 0;
  await page.route("**/api/projects/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === "POST") {
      attempts++;
      await route.fulfill({ status: 409, json: { ok: false, status: "stale_decision", reason: "plan is not awaiting review" } });
    } else if (path.endsWith("/operator/inbox")) {
      const pending = attempts ? [] : [item];
      await route.fulfill({ json: { items: pending, pending, summary: { action_required_pending: pending.length } } });
    } else {
      await route.fulfill({ json: { plan_id: item.plan_id, requested_event_id: item.created_event_id,
        status: attempts ? "approved" : "pending", content_kind: "full_plan", markdown: "# Export",
        refs: {}, artifacts: [], actions: { approve: "plan-approve" } } });
    }
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  await page.locator(".inbox-reading-pane").getByRole("button", { name: "Preview", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await dialog.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(dialog.getByRole("button", { name: "Approve", exact: true })).toBeDisabled();
  await page.screenshot({ path: info.outputPath("stale.png") });
  await expect(dialog.getByRole("alert")).toContainText("This request is no longer pending");
  await expect(dialog.getByPlaceholder("reject reason")).toBeDisabled();
  expect(attempts).toBe(1);
});

test("owner notices retain rejection feedback and link to one run without granting a decision", async ({ page }) => {
  const wait = {
    event_id: "notice", task_id: "QA-3", request_id: "REQ+7", run_id: "r/1", owner: "run_manager",
    reason: "No capture receipt", next_step: "inspect_evidence", reject_reason: "Use <input> from the revision",
  };
  await page.route("**/api/projects/**", async route => {
    const path = new URL(route.request().url()).pathname;
    const json = path.endsWith("/operator/inbox")
      ? { items: [], pending: [], summary: { action_required_pending: 0 }, policy: {},
        workflow_waits: path.includes("/a/") ? [wait, { ...wait, event_id: "next", reason: "Missing field mapping" }] : [] }
      : { ok: true, fields: {} };
    await route.fulfill({ json });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox");
  const notice = page.getByTestId("workflow-waits");
  for (const text of ["Run Manager", wait.task_id, wait.reason, wait.reject_reason]) {
    await expect(notice).toContainText(text);
  }
  await expect(notice.locator("input, button")).toHaveCount(0);
  await expect(page.locator(".operator-inbox-empty")).toHaveCount(0);
  await expect(page.locator(".inbox-reader-empty")).toHaveCount(0);
  const href = await notice.getByRole("link").getAttribute("href");
  expect(Object.fromEntries(new URL(href!, page.url()).searchParams)).toEqual({
    project: "a", page: "workflows", request: wait.request_id, expected_run: wait.run_id,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: /Missing field mapping/ }).click();
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("Missing field mapping");
  await expect(notice).not.toContainText(wait.reason);
  await page.setViewportSize({ width: 1280, height: 920 });
  await page.getByRole("button", { name: "Switch project" }).click();
  await expect(notice).toHaveCount(0);
});
