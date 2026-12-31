import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test.use({ locale: "zh-CN", viewport: { width: 1440, height: 960 } });

async function conversation(page: Page, initial: "draft" | "unmatched" | "approved", recommended = true) {
  const { errors, writes } = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  const entry = { turn_id: "decision", revision: 2, title: "购物车金额计算", summary: "修改单价或数量时，立即更新小计与合计。",
    acceptance: ["7 元 × 3 件 = 21.00 元，移除商品后合计同步更新。"], exclusions: ["优惠券、运费及支付流程"],
    changes: "数量为 0 时移除该行，5 秒内可撤销。", artifact_ref: "prd-v2", artifact_digest: "sha256:2" };
  let deferred = false;
  let event = initial === "approved" ? "match-1" : "";
  let approved = initial !== "draft";
  const requests: { op: string; body: Record<string, unknown> }[] = [];
  const options = ["delivery:prd", "research:fixed", ""].map((route, i) => ({
    id: route ? "route-" + (i + 1) : "defer-route",
    label: ["按需求开发", "先做技术调研", "暂缓"][i], recommended: recommended && i === 0,
    guidance: i === 0 ? { source: "产品评审", evidence: ["购物车 PRD v2"], benefit: "覆盖撤销验收", cost: "增加测试时间",
      steps: ["验证撤销时限"], reconsider: "验收条件变更" } : undefined,
    description: ["实现购物车计算，独立验证金额与撤销行为。", "确认当前价格更新机制，输出调研结论。", "保留需求与任务，稍后选择。"][i],
    submit_mode: route ? "propose" : "continue", submit_action: route ? "workflow-start" : undefined,
    submit_payload: route ? { route_id: route, task_id: "T-24", objective: entry.title } : undefined,
  }));
  await page.route("**/main-bot/overview*", r => r.fulfill({ json: {
    ...scope, default_thread_id: scope.thread_id, counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: "orders", title: "购物车小计", bucket: "active" }, { thread_id: "other", title: "订单历史", bucket: "active" }],
    pending_plan_requests: event && !deferred ? [{ request_id: event, request_event_id: event,
      allow_other: true, revision: 2, request_digest: "proof-2", thread_key: "orders", subject_type: "task_workflow", task_id: "T-24", options, question: "选择工作流", reason: "需求已确认，有两条可用路线。" }] : [],
  }}));
  await page.route("**/webchat/runtime?**", r => r.fulfill({ json: {
    ...scope, interactions: [], queue: [], threads: [], turn_parts: {}, artifacts: [],
    turns: ["later","decision"].map((turn_id,i) => ({ ...scope, turn_id, state: "completed", created_at: "2026-12-13T00:0"+(2-i)+":00Z" })),
    messages: [
      { role: "user", message_id: "u", content: "商品数量改为 0 时就移除，给用户 5 秒撤销。请先整理需求。", created_at: "2026-12-13T00:00:00Z" },
      { role: "assistant", message_id: "a", content: "我已把移除规则和撤销时限写入第二版，也补充了对应的验收条件。", attachment_refs: [{turn_id:"decision"}], created_at: "2026-12-13T00:01:00Z" },
      { role: "user", message_id: "q", content: "优惠券也在这次范围里吗？", created_at: "2026-12-13T00:01:15Z" },
      { role: "assistant", message_id: "b", content: "优惠券留到下次，这版只处理商品金额。", attachment_refs: [{turn_id:"later"}], created_at: "2026-12-13T00:02:00Z" },
    ],
  }}));
  await page.route("**/main-bot/threads/*/prd", r => {
    const which = new URL(r.request().url()).pathname.split("/").at(-2);
    const latest = { ...entry, approval_state: approved ? "approved" : "draft", approval: approved ? {
      task_id: "T-24", ts: "2026-12-13T00:06:00Z", actor: "gm", approval_event_id: "ap", workflow_plan_event_id: event,
      workflow_deferred: deferred, matched_routes: event ? ["delivery:prd","research:fixed"] : [],
    } : null };
    return r.fulfill({ json: { ...scope, thread_id: which, latest_revision: 2, latest, approval_state: latest.approval_state,
      revisions: which === "orders" ? [latest] : [], detected_prd_files: [] } });
  });
  await page.route("**/main-bot/threads/orders/prd/*", r => {
    const op = r.request().url().split("/").pop()!;
    if (op !== "rematch" && op !== "defer") return r.fallback();
    requests.push({ op, body: r.request().postDataJSON() });
    deferred = op === "defer";
    if (!deferred) event = "match-2";
    return r.fulfill({ json: { ok: true, status: deferred ? "deferred" : "matched", revision: 2, workflow_plan_event_id: event } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const reply = page.getByTestId("mb-turn-assistant").filter({ hasText: "写入第二版" });
  return { reply, writes, errors, requests, approve: () => { approved = true; event = "match-1"; } };
}

test("the PRD and its receipt stay with the originating response across reloads and thread switches", async ({page},info) => {
  const {reply, approve, errors} = await conversation(page, "draft");
  const card = reply.getByTestId("mb-prd-review-card");
  await expect(card).toContainText("5 秒内可撤销");
  await expect(page.getByTestId("mb-turn-assistant").last()).not.toContainText("PRD v2");
  await page.reload();
  await expect(card).toBeVisible();
  await expect(page.getByTestId("mb-prd-review-card")).toHaveCount(1);
  await page.screenshot({path:info.outputPath("reply-review.png")});
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-other").click();
  await expect(page.getByTestId("mb-prd-review-card")).toHaveCount(0);
  approve();
  await page.getByTestId("mb-thread-item-orders").click();
  await expect(reply.getByTestId("mb-prd-receipt")).toContainText("T-24");
  await expect(reply.getByRole("link",{ name: "T-24" })).toHaveAttribute("href", "?project=ui-review&page=task&task=T-24");
  await expect(reply.getByTestId("mb-workflow-plan-card")).toHaveCount(1);
  await expect(card).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("deferring and restoring the same route never sends chat or starts a workflow", async ({page},info) => {
  const {reply, writes, requests, errors} = await conversation(page, "approved");
  const plan = reply.getByTestId("mb-workflow-plan-card");
  await expect(plan.getByTestId("mb-preview-workflow-btn")).toBeVisible();
  await expect(plan.getByTestId("mb-plan-submit-btn")).toHaveCount(0);
  await expect(plan.getByTestId("mb-prepare-inline")).toBeVisible();
  await plan.getByTestId("mb-plan-option-route-2").click();
  await expect(plan.getByTestId("mb-plan-option-route-2")).toHaveAttribute("aria-checked","true");
  await expect(plan.getByTestId("mb-prepare-inline")).toHaveCount(0);
  await page.screenshot({path:info.outputPath("route-selection.png")});
  await plan.getByTestId("mb-plan-option-defer-route").click();
  await expect(plan.getByTestId("mb-preview-workflow-btn")).toHaveCount(0);
  await plan.getByTestId("mb-plan-submit-btn").click();
  await plan.getByTestId("confirm-human-decision").click();
  await expect(reply.getByTestId("mb-rematch")).toBeVisible();
  await page.reload();
  await expect(reply.getByTestId("mb-rematch")).toBeVisible();
  await expect(plan).toHaveCount(0);
  await reply.getByTestId("mb-rematch").click();
  await expect(plan).toHaveCount(1);
  expect(requests.map(r=>r.op)).toEqual(["defer","rematch"]);
  for (const r of requests) expect(r.body).toMatchObject({revision:2,artifact_ref:"prd-v2",artifact_digest:"sha256:2",workflow_plan_event_id:"match-1"});
  expect(writes.filter(r=>r.path.includes("/actions/"))).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("no match keeps the decision and permits another match without approving again",async ({page})=>{
  const { reply, requests, errors } = await conversation(page, "unmatched");
  await expect(reply).toContainText("没有匹配的工作流");
  await reply.getByTestId("mb-rematch").click();
  await expect(reply.getByTestId("mb-workflow-plan-card")).toBeVisible();
  await expect(reply.getByTestId("mb-prd-receipt")).toContainText("T-24");
  expect(requests.map(r=>r.op)).toEqual(["rematch"]);
  expect(errors).toEqual([]);
});

test("review an open workflow decision and submit an exclusive custom direction", async ({ page }, info) => {
  const { reply, writes } = await conversation(page, "approved", false);
  const card = reply.getByTestId("mb-workflow-plan-card");
  await expect(card.getByText("尚无推荐方向")).toBeVisible();
  await expect(card.getByRole("radio", { checked: true })).toHaveCount(0);
  await card.getByText("比较方案与依据").click();
  await expect(card.getByText("购物车 PRD v2")).toBeVisible();
  await card.getByTestId("mb-plan-option-route-1").click();
  await expect(card.getByText("验证撤销时限")).toBeVisible();
  await card.screenshot({ path: info.outputPath("review-options.png") });
  await card.getByTestId("mb-plan-option-other").click();
  await expect(card.getByRole("radio", { checked: true })).toHaveCount(1);
  await card.locator("textarea").fill("  ");
  await expect(card.getByTestId("mb-plan-submit-btn")).toBeDisabled();
  const answer = "先拟定金额舍入的验收标准，再决定是否开发。";
  await card.locator("textarea").fill(answer);
  await card.getByTestId("mb-plan-submit-btn").click();
  const review = card.getByRole("region", { name: "确认本次决定" });
  await expect(review).toContainText(answer);
  await expect(review).toContainText("仅请求澄清或拟案");
  expect(writes.filter(w => w.path.includes("/actions/"))).toHaveLength(0);
  await card.screenshot({ path: info.outputPath("review-direction.png") });
  const sent = page.waitForRequest(r => r.method() === "POST" && r.url().includes("/actions/chat-orchestrator"));
  await review.getByTestId("confirm-human-decision").click();
  const body = (await sent).postDataJSON();
  expect((body.payload ?? body).plan_response).toMatchObject({ option_id: "other", answer, revision: 2 });
  expect(writes.some(w => w.path.includes("kanban-plan-apply"))).toBe(false);
});
