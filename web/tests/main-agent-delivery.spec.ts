import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

const commit = "6410cfa" + "1".repeat(33);
const root = { head: "9a278a5" + "2".repeat(33), branch: "main", dirty: false };
const digest = "c".repeat(64);
const finished = {
  id: "delivery", thread_id: "orders", run_id: "r1", request_id: "w1", event_id: "evt1", task_id: "T1",
  ts: "2026-12-13T05:01:26Z", status: "completed", summary: "Fixed the narrow screen and pause controls",
  verified: true, commit, verification_summary: "24/24", unverified: ["Physical devices"],
  files: ["index.html", "src/game.js"], evidence_refs: ["report.json"], preview: { status: "available", digest, entry: "index.html" },
};

async function chat(page: Page, item: Record<string, unknown> = finished, receipts?: Record<string, unknown>[]) {
  const fixture = await installUiFixture(page);
  if (receipts) await page.route("**/main-bot/threads/orders/decision-receipts*", route => route.fulfill({json:{receipts}}));
  const feed = { project_id: "ui-review", sequence: 3, root: {...root}, items: [item] };
  await page.route("**/main-bot/overview*", r => r.fulfill({ json: {
    project_id: feed.project_id, conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    threads: [{ thread_id: "orders", title: "Star Harbor", bucket: "active" },
      { thread_id: "other", title: "Other", bucket: "active" }], counts: {}, child_activities: [], git_hooks: {},
    pending_plan_requests: [{ request_id: "plan", request_event_id: "p1", subject_type: "task_workflow", thread_key: "orders",
      task_id: "T1", question: "Select a route", options: [{ id: "route", label: "Delivery", recommended: true,
        submit_payload: { route_id: "delivery:prd", task_id: "T1" } }] }],
  } }));
  await page.route("**/main-bot/deliveries?detail_thread_id=*", r => r.fulfill({ json: feed }));
  await page.goto("/?project=ui-review&page=chat");
  const card = page.getByTestId("mb-delivery");
  await expect(card).toBeVisible();
  await expect(page.getByTestId("mb-workflow-plan-card")).toHaveCount(0);
  return { ...fixture, feed, card };
}

test("delivery in the original conversation opens the verified snapshot, preserves feedback and scopes the draft", async ({page}, info) => {
  const { card, errors, writes, feed } = await chat(page);
  const opens: unknown[] = [];
  await page.route("**/main-bot/deliveries/preview", r => {
    opens.push(r.request().postDataJSON());
    return r.fulfill({json: { commit, digest, entry: "index.html", files: [{ path:"index.html", sha256:"a".repeat(64) }],
      html: '<button id="start" onclick="this.textContent=123">Start</button>' }});
  });
  await expect(card).toContainText("6410cfa");
  await expect(card).toContainText("9a278a5");
  await expect(card).toContainText("24/24");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Preserve this draft");
  await page.getByTestId("mb-play-candidate").click();
  const preview = page.getByTestId("mb-candidate-preview");
  await expect(preview).toHaveAttribute("sandbox","allow-scripts");
  const closeIcon = page.getByRole("dialog", {name:"Verified preview"}).getByRole("button", {name:"Back to chat"}).locator("svg");
  await expect.poll(async () => (await closeIcon.boundingBox())?.width || 0).toBeGreaterThanOrEqual(16);
  const start = preview.contentFrame().locator("#start");
  await start.click();
  await expect(start).toHaveText("123");
  expect(opens).toEqual([{thread_id:"orders",run_id:"r1",event_id:"evt1",commit,digest}]);
  await page.getByTestId("mb-preview-feedback").click();
  await expect(preview).toHaveCount(0);
  await expect(draft).toHaveValue(/Preserve this draft[\s\S]*6410cfa/);
  await card.getByTestId("mb-delivery-feedback").click();
  expect((await draft.inputValue()).split(commit)).toHaveLength(2);
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-other").getByText("Other").click();
  await expect(card).toHaveCount(0);
  await expect(draft).toHaveValue("");
  await page.getByTestId("mb-thread-item-orders").getByText("Star Harbor").click();
  await expect(draft).toHaveValue(/Preserve this draft/);
  await card.getByTestId("mb-next-change").click();
  await page.getByTestId("mb-change-goal").fill("Dash on Space");
  await page.getByTestId("mb-change-preserve").fill("High score");
  await page.getByTestId("mb-change-regression").fill("Pause");
  await page.getByTestId("mb-change-apply").click();
  await expect(draft).toHaveValue(/Dash on Space[\s\S]*High score[\s\S]*Pause/);
  await card.getByTestId("mb-next-change").click();
  for (const key of ["goal", "preserve", "regression"]) {
    await expect(card.getByTestId("mb-change-" + key)).toHaveValue("");
  }
  const reuse = card.getByTestId("mb-change-reuse");
  await expect(reuse).toBeEnabled();
  await page.setViewportSize({width:1440,height:1260});
  await reuse.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("change-reset.png")});
  await card.getByTestId("mb-change-goal").fill("New request");
  await expect(reuse).toBeDisabled();
  await card.getByTestId("mb-change-goal").clear();
  await reuse.click();
  await expect(card.getByTestId("mb-change-goal")).toHaveValue("Dash on Space");
  await expect(card.getByTestId("mb-change-preserve")).toHaveValue("High score");
  await expect(card.getByTestId("mb-change-regression")).toHaveValue("Pause");
  feed.items = [finished, finished];
  await page.reload();
  await expect(card).toHaveCount(1);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a late event cannot regress the receipt or launch an unrelated preview", async ({page}) => {
  const {card, feed, errors} = await chat(page);
  let opened = 0;
  await page.route("**/main-bot/deliveries/preview", route => {
    opened++;
    return route.fulfill({json:{ ...finished, commit:"not-the-same", digest, entry:"index.html", html:"<h1>Wrong project</h1>" }});
  });
  feed.sequence--;
  feed.items = [{...finished, status:"running", verified:false, preview:{status:"missing"}}];
  const refreshed = page.waitForResponse(r => new URL(r.url()).pathname.endsWith("/deliveries"));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await refreshed;
  await card.getByTestId("mb-play-candidate").click();
  await expect(card.getByRole("alert")).toContainText("snapshot changed");
  await expect(page.getByTestId("mb-candidate-preview")).toHaveCount(0);
  expect(opened).toBe(1);
  expect(errors).toEqual([]);
});

test("continuing a stopped workflow checks eligibility first and submits the reviewed digest only once", async ({page}) => {
  const {card} = await chat(page,{ ...finished, status:"cancelled", verified:false, can_continue:true, candidate_event_id:"freeze-1" });
  await expect(card.getByTestId("mb-play-candidate")).toHaveCount(0);
  const calls: unknown[] = [];
  await page.route("**/main-bot/deliveries/continue", route => {
    const body = route.request().postDataJSON();
    calls.push(body);
    return route.fulfill({json:body.confirmed ? {status:"submitted",run_id:"successor",event_id:"successor-1"}
      : {status:"preview",commit,reviewed_digest:digest,task_ids:["T1"]}});
  });
  const input = {thread_id:"orders",run_id:"r1",event_id:"evt1",candidate_event_id:"freeze-1"};
  await card.getByTestId("mb-check-continuation").click();
  const submit = card.getByTestId("mb-confirm-continuation");
  await expect(submit).toBeVisible();
  expect(calls).toEqual([input]);
  await submit.click();
  await expect(card.getByRole("status")).toContainText("successor");
  await expect(submit).toHaveCount(0);
  await expect(card.getByTestId("mb-check-continuation")).toHaveCount(0);
  expect(calls).toEqual([input,{...input,confirmed:true,reviewed_digest:digest}]);
});

test("a narrow view updates in place, preserves draft and shows missing resources without a root fallback", async ({page},info) => {
  await page.setViewportSize({width:390,height:844});
  const {card,feed} = await chat(page,{...finished,status:"running",verified:false,stage:"verify"});
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Keep my notes");
  await expect(card).toContainText("Running");
  await expect(card.getByTestId("mb-play-candidate")).toHaveCount(0);
  feed.sequence++;
  feed.items = [{...finished,preview:{status:"missing",reason:"Missing game.js"}}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card).toContainText("Missing game.js");
  await expect(draft).toHaveValue("Keep my notes");
  await expect(card.getByTestId("mb-play-candidate")).toHaveCount(0);
  expect(await card.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
  await page.screenshot({path:info.outputPath("missing-file.png")});
});

test("accepted, retry requested and running are separate states and lost access clears the preview", async ({page}) => {
  const { card, feed } = await chat(page, {...finished, status:"running", verified:false, stage:"accepted", operation_status:"accepted"});
  const activity = page.getByTestId("mb-thread-activity");
  await expect(activity).toHaveText("Accepted");
  await expect(card).toContainText("Accepted");
  const retry = { ...finished, status:"running", verified:false, stage:"retry_requested", operation_status:"requested" };
  feed.items = [retry];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(activity).toHaveText("Retry requested");
  await expect(card).toContainText("Retry requested");
  feed.items = [{...retry, stage:"verify", role:"auditor", operation_status:"running"}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(activity).toHaveText("Verifying");
  await expect(card).toContainText("auditor · verify · running");
  feed.items = [{...retry, stage:"verify", role:"auditor", operation_status:"repair_requested", repair_round:1, repair_cap:2}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card).toContainText("Correction requested");
  await expect(card).toContainText("auditor · 1/2");
  await expect(activity).toHaveText("Correction requested");
  feed.items = [{...retry, stage:"fanout_writer_child", role:"dev", operation_status:"running"}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(activity).toHaveText("Implementing");
  const previews: unknown[] = [];
  await page.route("**/main-bot/workflow-preview", route => {
    previews.push(route.request().postDataJSON());
    return route.fulfill({json: { project_id: "ui-review", preview_mode: "request_graph", status: "running",
      request_id: "w1", run_id: "r1", task_id: "T1", route: { route_id: "delivery:prd" },
      objective: "Review the running delivery", origin_binding: { surface: "kanban_agent",
        project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_key: "orders" } }});
  });
  await activity.click();
  await expect(page.getByTestId("mb-wf-review")).toContainText("Review the running delivery");
  await expect(page.getByTestId("mb-wf-open-workflows-btn")).toBeVisible();
  await expect(page.getByTestId("mb-wf-submit-prepared-btn")).toHaveCount(0);
  expect(previews).toEqual([{request_id: "w1"}]);
  await page.getByTestId("mb-wf-cancel-btn").click();
  feed.items = [{...retry, status:"blocked", reason:"Waiting for evidence"}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(activity).toHaveText("Blocked");
  await activity.click();
  await expect(page.getByTestId("mb-surface-tab-operations")).toHaveAttribute("aria-selected","true");
  await page.getByTestId("mb-toggle-right-btn").click();
  feed.items = [finished];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card.getByTestId("mb-play-candidate")).toBeEnabled();
  await expect(activity).toHaveCount(0);
  const offline = (r: import("@playwright/test").Route) => r.fulfill({status:503, json:{detail:"Offline"}});
  await page.route("**/main-bot/deliveries?detail_thread_id=*", offline);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card.getByTestId("mb-play-candidate")).toBeDisabled();
  await page.unroute("**/main-bot/deliveries?detail_thread_id=*", offline);
  await page.evaluate(() => window.dispatchEvent(new Event("zf:dashboard-session-ready")));
  await expect(card.getByTestId("mb-play-candidate")).toBeEnabled();
  await page.route("**/main-bot/deliveries?detail_thread_id=*", r => r.fulfill({status:403,json:{detail:"Access revoked"}}));
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card).toHaveCount(0);
});

test("only live workflow roles accompany the expandable steps in the current chat", async ({page}, info) => {
  const work = { ...finished, status: "running", verified: false, commit: "", summary: "",
    preview: { status: "unavailable" }, stage: "impl", role: "dev-2", operation_status: "running",
    active_roles: ["dev-1", "dev-2"], steps_total: 4, steps: [
      { operation_id: "p", event_id: "p1", role: "planner", task_id: "T1", stage: "plan", status: "settled" },
      { operation_id: "a", event_id: "a1", role: "dev-1", task_id: "T2", stage: "impl", status: "running" },
      { operation_id: "b", event_id: "b1", role: "dev-2", task_id: "T3", stage: "impl", status: "running" },
      { operation_id: "c", event_id: "c1", role: "audit", task_id: "T4", stage: "verify", status: "requested" },
    ] };
  const {card, feed, errors} = await chat(page, work);
  const details = card.getByTestId("mb-delivery-steps");
  const roles = card.getByTestId("mb-delivery-roles");
  await expect(roles).toContainText("Active roles · 2");
  await expect(roles).toContainText("dev-1, dev-2");
  await expect(roles).not.toContainText("audit");
  await expect(details.getByRole("list")).toBeHidden();
  await details.locator("summary").click();
  await expect(details.getByRole("listitem")).toHaveCount(4);
  await expect(details.getByRole("listitem").first()).toContainText("planner");
  await expect(details.getByRole("listitem").last()).toContainText("requested");
  await page.setViewportSize({width: 390, height: 844});
  await expect(roles).toBeVisible();
  expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  expect(await page.getByTestId("mb-thread-activity").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  await page.screenshot({path: info.outputPath("workflow-steps.png")});
  const offline = (r: import("@playwright/test").Route) => r.fulfill({status:503, json:{detail:"Offline"}});
  await page.route("**/main-bot/deliveries?detail_thread_id=*", offline);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card).toContainText("Delivery status unavailable");
  await expect(details).toHaveCount(0);
  await page.unroute("**/main-bot/deliveries?detail_thread_id=*", offline);
  feed.items = [{...work, status:"paused", steps_total:1, steps:[work.steps[0]], active_roles:[]}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card).toContainText("Paused");
  await expect(roles).toHaveCount(0);
  await expect(details.locator("li")).toHaveCount(1);
  await expect(card).not.toContainText("dev-2");
  feed.items = [finished];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(details).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("a retry stays in chat, binds the current attempt and requires a reason", async ({page}) => {
  const retry = { status:"preview", operation_id:"verify", run_id:"r1", version:"v1", next_stage:"verify",
    next_operation_generation:3 };
  const blocked = { ...finished, status:"blocked", verified:false, stage:"verify", operation_id:"verify",
    operation_task_id:"T1", reason:"Environment offline", retry };
  const {card, feed, errors} = await chat(page, blocked);
  const requests: unknown[] = [];
  await page.route("**/main-bot/threads/orders/recovery/retry", route => {
    requests.push(route.request().postDataJSON());
    return route.fulfill({json: {status:"requested", event_id:"evt-retry"}});
  });
  const confirm = card.getByTestId("mb-delivery-retry-confirm");
  const reason = card.getByTestId("mb-retry-reason");
  await expect(confirm).toBeDisabled();
  await reason.fill("   ");
  await expect(confirm).toBeDisabled();
  await card.getByRole("button", {name:"Add context"}).click();
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue(/Clarification · r1 · verify/);
  await reason.fill("Old attempt");
  feed.sequence++;
  feed.items = [{...blocked, retry:{...retry,version:"v2"}}];
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(reason).toHaveValue("");
  await expect(confirm).toBeDisabled();
  expect(requests).toEqual([]);
  await reason.fill("  Environment restored  ");
  await confirm.click();
  await expect(card.getByRole("status")).toContainText("evt-retry");
  await expect(confirm).toHaveCount(0);
  expect(requests).toEqual([{operation_id:"verify", run_id:"r1", next_stage:"verify", version:"v2",
    confirmed:true, reason:"Environment restored"}]);
  expect(errors).toEqual([]);
});

test("verified outcomes expose coverage and distinguish recorded plans from other changes", async ({page}, info) => {
  const {card, feed, errors} = await chat(page, {
    ...finished, task_counts: {terminal:3, total:3}, claim_counts: {closed:15, mandatory:15, open_gaps:0},
    objective: "Account owners can review their own export history.",
    verification_summary: "The exact candidate passed the isolated browser replay.",
    preview: { status: "unsupported", reason: "Inline navigation is restricted." },
  });
  Object.assign(feed.root, {dirty:true, has_other_changes:false, plan_files:1});
  const refresh = async () => {
    feed.sequence++;
    const updated = page.waitForResponse(r => new URL(r.url()).pathname.endsWith("/deliveries"));
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    await updated;
  };
  await refresh();
  const versions = card.getByTestId("mb-delivery-verification");
  await expect(card.getByTestId("mb-delivery-metrics")).toContainText(/3\/3.*15\/15.*Open gaps0/);
  await expect(card.getByText("The exact candidate", {exact:false})).toBeHidden();
  await expect(card.getByText("Not verified", {exact:false})).toBeVisible();
  await expect(versions).not.toContainText("Uncommitted changes");
  await page.screenshot({path:info.outputPath("delivery-summary.png")});
  await page.setViewportSize({width:360,height:760});
  await card.scrollIntoViewIfNeeded();
  await card.screenshot({path:info.outputPath("delivery-summary-360.png")});
  await versions.locator("summary").click();
  await expect(card.getByTestId("mb-delivery-plans")).toBeVisible();
  await expect(versions).toContainText("Inline navigation is restricted.");
  Object.assign(feed.root, {has_other_changes:true});
  await refresh();
  await expect(versions).toContainText("Uncommitted changes");
  expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBeTruthy();
  await page.screenshot({path:info.outputPath("delivery-details-360.png")});
  expect(errors).toEqual([]);
});

test("background delivery updates stay unread until the original thread loads checked details", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  let sequence = 1;
  const project_id = "ui-review";
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id: "kanban-agent:ui-review", default_thread_id: "other",
    threads: ["other", "orders"].map(thread_id => ({ thread_id, title: thread_id, bucket: "active" })),
    counts: {}, child_activities: [],
  } }));
  await page.route("**/main-bot/deliveries?detail_thread_id=*", route => {
    const detail = new URL(route.request().url()).searchParams.get("detail_thread_id");
    const item = sequence === 1 ? { ...finished, id: "started", verified: false, status: "running" }
      : detail === "orders" ? finished
      : { id: finished.id, run_id: finished.run_id, thread_id: "orders", detail_deferred: true, verified: false, status: "unconfirmed" };
    return route.fulfill({ json: { project_id, sequence, root, items: [item] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openThreadSidebar(page);
  const orders = page.getByTestId("mb-thread-item-orders");
  const card = page.getByTestId("mb-delivery");
  await expect(orders).toContainText("Running");
  sequence++;
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(orders).toHaveAttribute("data-unread", "true");
  await expect(orders).toContainText("Workflow update");
  await expect(card).toHaveCount(0);
  await orders.getByText("orders", { exact: true }).click();
  await expect(card).toContainText("24/24");
  await expect(orders).toHaveAttribute("data-unread", "false");
  sequence++;
  await page.getByTestId("mb-thread-item-other").getByText("other", { exact: true }).click();
  await expect(orders).toContainText("Workflow update");
  await expect(orders).toHaveAttribute("data-unread", "false");
  await expect(card).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("Main links the returned and approved plans to their original receipts", async ({ page }, info) => {
  const { card, errors, writes } = await chat(page, {
    ...finished, status: "running", verified: false, activity: {phase: "waiting_human", owner_waits: [{
      event_id: "human", request_id: "w1", run_id: "r1", task_id: "T1", owner: "run_manager",
      reason: "Review both browser measurements", next_step: "inspect_evidence",
    }]},
    plan_reviews: [
      {plan_id: "first", status: "rejected", created_event_id: "req1", resolved_event_id: "decision1"},
      {plan_id: "second", status: "approved", created_event_id: "req2", resolved_event_id: "decision2"},
    ],
  });
  await expect(card).toContainText("Review both browser measurements");
  const history = card.getByTestId("mb-plan-reviews");
  await history.locator("summary").click();
  await expect(history).toContainText("decision1");
  await expect(history).toContainText("decision2");
  await expect(history.getByRole("link")).toHaveCount(2);
  await expect(history.getByRole("link").last()).toHaveAttribute("href", "/?project=ui-review&page=inbox&plan=second");
  await expect(history.getByRole("button")).toHaveCount(0);
  await history.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("main-approval.png")});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("Channel registration receipts in the original thread are read only", async ({page}, info) => {
  const { errors, writes } = await chat(page, finished, [{
    id:"profile-ops", revision:1, digest:"digest", created_at:"2026-12-31T12:03:24Z",
    subject_type:"channel-profile-register", resolution_event_id:"decision-ops",
    question:"Register ops-review", answer:"Approved and registered", questions:[],
  }]);
  const panel = page.locator("details.decision-review").filter({has:page.locator("[data-decision-receipt]")});
  await panel.locator("summary").click();
  await expect(panel).toContainText("Registration decision recorded");
  await expect(panel).toContainText("decision-ops");
  await expect(panel.getByRole("button")).toHaveCount(0);
  await page.screenshot({path:info.outputPath("registration.png")});
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
