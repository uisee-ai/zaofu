import { createHash } from "node:crypto";
import { expect, test } from "@playwright/test";
import { installUiFixture, openThreadSidebar } from "./ui-alignment.fixture";

test("a chat shows only its latest pending PRD and approves the exact reviewed version", async ({ page }) => {
  const { errors } = await installUiFixture(page);
  const project_id = "ui-review";
  const conversation_id = "kanban-agent:ui-review";
  const approvals: Record<string, unknown>[] = [];
  const publications: Record<string, unknown>[] = [];
  let published = 0;
  let stale = false;
  const summary = (revision: number) => ({
    revision, title: "Cart totals " + revision, source_path: "docs/prd/cart.md",
    artifact_ref: "cart-" + revision, artifact_digest: "sha256:cart-" + revision,
    approval_state: revision !== published ? "superseded" : approvals.length ? "approved" : "draft",
  });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id, default_thread_id: "other", counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: "other", title: "Other", bucket: "active" },
      { thread_id: "orders", title: "Orders", bucket: "active" }],
  } }));
  await page.route("**/main-bot/threads/*/prd", route => {
    const thread_id = new URL(route.request().url()).pathname.split("/").at(-2);
    const latest_revision = thread_id === "orders" ? published : 0;
    const latest = latest_revision ? summary(latest_revision) : null;
    return route.fulfill({ json: {
      project_id, thread_id, latest_revision, latest, approval_state: latest?.approval_state ?? "none",
      revisions: Array.from({ length: latest_revision }, (_, i) => summary(i + 1)),
      detected_prd_files: [{ title: "Unrelated draft", path: "docs/prd/other.md" }],
    } });
  });
  await page.route("**/main-bot/threads/orders/prd/publish", route => {
    publications.push(route.request().postDataJSON());
    if (publications.length === 1) return route.fulfill({ status: 503, json: { reason: "Retry publication" } });
    return route.fulfill({ json: { ok: true, ...summary(++published) } });
  });
  await page.route("**/main-bot/threads/orders/prd/preview?*", route => {
    const revision = Number(new URL(route.request().url()).searchParams.get("revision"));
    return route.fulfill({ json: {
      project_id, thread_id: "orders", latest_revision: published, ...summary(revision),
      routing_if_approved: { flow_topology: "light", recommended_prd_readiness: "approved", extracted_ac_count: 1 },
      ...(stale ? { artifact_digest: "foreign" } : {}), markdown: "# Cart totals\n\nCheck line items.",
    } });
  });
  await page.route("**/main-bot/threads/orders/prd/approve", route => {
    approvals.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, ...summary(published), status: "approved",
      approval_event_id: "approved-2", task_id: "T-2", matched_routes: ["delivery:prd"],
      workflow_preview: { route_id: "delivery:prd", objective: "Check cart totals" } } });
  });
  const previews: unknown[] = [];
  await page.route("**/main-bot/workflow-preview", route => {
    previews.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, project_id, task_id: "T-2", route: { route_id: "delivery:prd" },
      objective: "Check cart totals", preview_mode: "static_route", can_prepare_request: true,
      preflight: "ready", task_contract_digest: "cart-task", acceptance: ["7 × 3 = 21"] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await openThreadSidebar(page);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  const card = page.getByTestId("mb-prd-review-card");
  await page.getByTestId("mb-header-more-btn").click();
  await page.getByTestId("mb-menu-prd").click();
  await expect(page.getByTestId("mb-prd-detected-files")).toContainText("Unrelated draft");
  await expect(card).toHaveCount(0);
  for (const revision of [1, 2]) {
    await page.getByTestId("mb-prd-new-draft-btn").click();
    await page.getByTestId("mb-prd-publish-form").locator("textarea").fill("# Cart totals " + revision);
    if (revision === 2) await page.getByTestId("mb-prd-publish-form").getByRole("checkbox").check();
    await page.getByTestId("mb-prd-publish-submit-btn").click();
    if (revision === 1) {
      await expect(page.getByTestId("mb-prd-panel").getByRole("alert")).toBeVisible();
      await expect(page.getByTestId("mb-prd-publish-form").locator("textarea")).toHaveValue("# Cart totals 1");
      await page.getByTestId("mb-prd-publish-submit-btn").click();
    }
    await expect(card).toHaveCount(1);
    await expect(card).toContainText("Cart totals " + revision);
    await expect(page.getByTestId("mb-prd-routing-pill")).toContainText("Implement → Verify → Judge");
  }
  expect(publications).toHaveLength(3);
  expect(publications[0].idempotency_key).toBeTruthy();
  expect(publications[1]).toEqual(publications[0]);
  expect(publications[0]).not.toHaveProperty("turn_id");
  expect(publications[2]).toMatchObject({ revises_revision: 1, revises_digest: "sha256:cart-1" });
  expect(publications[2].idempotency_key).not.toEqual(publications[0].idempotency_key);
  await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-thread-item-other").getByText("Other").click();
  await expect(card).toHaveCount(0);
  await page.getByTestId("mb-thread-item-orders").getByText("Orders").click();
  await card.getByRole("button", { name: "Request changes" }).click();
  await expect(page.getByTestId("mb-composer-chips")).toContainText("v2");
  stale = true;
  await card.getByRole("button", { name: "Review requirements" }).click();
  const panel = page.getByTestId("mb-prd-panel");
  await expect(panel.getByRole("alert")).toContainText("PRD version changed");
  const approve = page.getByTestId("mb-prd-approve-btn");
  await expect(approve).toHaveCount(0);
  stale = false;
  await panel.getByRole("button", { name: "Refresh PRD list" }).click();
  await expect(approve).toBeEnabled();
  await panel.getByRole("combobox").selectOption("1");
  await expect(page.getByTestId("mb-prd-status-badge")).toContainText("v1");
  await expect(approve).toBeDisabled();
  await panel.getByRole("combobox").selectOption("2");
  await expect(approve).toBeEnabled();
  expect(approvals).toHaveLength(0);
  await approve.click();
  await expect(card).toHaveCount(0);
  expect(approvals).toEqual([{ revision: 2, artifact_ref: "cart-2", artifact_digest: "sha256:cart-2",
    conversation_id, auto_match_workflow: true }]);
  const plan = page.getByTestId("mb-matched-plan");
  await expect(plan).toBeVisible();
  expect(previews).toHaveLength(0);
  await plan.getByRole("button", { name: "Preview Workflow" }).click();
  await expect(page.getByTestId("mb-wf-review")).toContainText("7 × 3 = 21");
  await expect(page.getByTestId("mb-wf-prepare-graph-btn")).toBeEnabled();
  expect(previews).toEqual([{ route_id: "delivery:prd", task_id: "T-2", objective: "Check cart totals" }]);
  expect(errors).toEqual([]);
});

test("review changed sections, navigate and quote into an existing draft across screen sizes", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN", theme: "light" })));
  const project_id = "ui-review";
  const conversation_id = "kanban-agent:ui-review";
  const thread_id = "orders";
  const title = "购物车金额计算";
  const remove = "数量降到 0 时，移除该商品并更新总价。用户可在 5 秒内撤销移除。";
  const check = "移除最后一件商品后，金额归零。5 秒内撤销应恢复原数量和金额。";
  const lines = ["# " + title, "", "让用户在购物车里核对商品、调整数量，并随时看清将要支付的金额。", ""];
  for (const [heading, scope, detail] of [
    ["目标与范围", "统一购物车页和结算页中的金额展示，支持多件商品合并计价。", "本期只处理人民币订单。优惠券、运费和跨店活动暂不纳入计算。"],
    ["金额计算规则", "商品小计为单价乘以数量。合计为所有已选商品小计之和。", "金额以分存储，展示时固定保留两位小数。例如，单价 7.50 元，数量 3 件，小计为 22.50 元。"],
    ["数量修改与移除", remove, "在原位置显示撤销入口，倒计时结束后收起。撤销时保留原先的勾选状态。"],
    ["库存变化", "购物车打开时刷新库存，超出库存的数量须由用户确认修改。", "若已售罄，商品仍然可见，默认取消选中且不计入合计。"],
    ["异常处理", "保存数量失败时恢复到上一次已确认的数量。", "离线状态下暂时禁用结算，恢复连接后重新核对金额。"],
    ["结算校验", "提交订单前核对库存、价格和商品数量。", "若价格有变动，展示差额，等待用户确认后重新提交。"],
    ["验收用例", check, "连续修改多次时，返回购物车页仍显示最后一次确认的金额。"],
    ["发布与回滚", "先对内部测试账号开放，再逐步扩大范围。", "结算金额出现任何偏差时，停止扩大范围并保留订单核查记录。"],
  ]) lines.push("## " + heading, "", scope, "", detail, "");
  const change = (before: string, after: string) => {
    const n = lines.indexOf(after) + 1;
    return ["@@ -" + n + " +" + n + " @@", "-" + before, "+" + after].join("\n");
  };
  const diff = [change("数量最少为 1 件，移除商品需要单独操作。", remove),
    change("数量降至 1 件时，减号按钮不可用。", check)].join("\n");
  let unavailable = false;
  const withdrawals: unknown[] = [];
  const digest = "sha256:" + createHash("sha256").update(lines.join("\n")).digest("hex");
  const revision = (n: number) => ({
    revision: n, title, source_path: "docs/prd/cart.md", artifact_ref: "cart-" + n, artifact_digest: n === 2 ? digest : "sha256:cart-1",
    summary: lines[2], acceptance: [n === 2 ? check : "数量降至 1 件时，减号按钮不可用。"],
    changes: n === 2 ? "调整数量下限，支持撤销移除。" : "", exclusions: ["优惠券、运费和跨店活动"],
    approval_state: n === 1 ? withdrawals.length ? "draft" : "superseded" : withdrawals.length ? "withdrawn" : "draft",
    withdrawable: n === 2 && !withdrawals.length, withdrawn: n === 2 && !!withdrawals.length,
  });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id, default_thread_id: thread_id, counts: {}, git_hooks: {}, child_activities: [],
    threads: [{ thread_id, title, bucket: "active", latest_backend: "codex-headless" }],
  } }));
  await page.route("**/main-bot/model-catalog?**", route => route.fulfill({ json: {
    backend: "codex-headless", models: [{ model: "gpt", label: "GPT", default: true, efforts: ["medium"] }],
  } }));
  await page.route("**/main-bot/threads/orders/prd", route => route.fulfill({ json: {
    project_id, thread_id, latest_revision: withdrawals.length ? 1 : 2, latest: revision(withdrawals.length ? 1 : 2), approval_state: "draft",
    revisions: [revision(1), revision(2)], detected_prd_files: [],
  } }));
  await page.route("**/main-bot/threads/orders/prd/preview?*", route => route.fulfill({ json: {
    project_id, thread_id, latest_revision: withdrawals.length ? 1 : 2, ...revision(2), markdown: lines.join("\n"), previous_revision: 1,
    read_views: { developer: { sections: ["数量修改与移除", "发布与回滚"] } },
    diff_status: unavailable ? "unavailable" : "changed", diff_from_previous: unavailable ? "" : diff,
  } }));
  await page.route("**/main-bot/threads/orders/prd/withdraw", route => {
    withdrawals.push(route.request().postDataJSON());
    return route.fulfill({ json: { ok: true, status: "withdrawn", revision: 2, latest_revision: 1 } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("请把撤销时限改成 10 秒，并补充库存校验。");
  const open = page.getByTestId("mb-prd-review-card").getByRole("button").first();
  await open.click();
  const diffView = page.getByTestId("mb-prd-diff-view");
  await expect(diffView.locator("ins")).toHaveText([remove, check]);
  await expect(diffView.locator("del")).toHaveCount(2);
  const paper = page.getByTestId("mb-prd-rendered-body");
  const screenshot = async (name: string) => {
    const dialog = page.getByTestId("mb-prd-panel");
    expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(name + ".png"), animations: "disabled" });
  };
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await screenshot("prd-diff-" + width);
    await diffView.locator('[data-prd-section="3"] .prd-context').click();
    await expect(paper).toContainText(remove);
    await expect.poll(() => paper.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
    await screenshot("prd-context-" + width);
    if (width === 390) await page.locator(".prd-focus-select").selectOption("5");
    else await page.getByTestId("prd-nav-5").click();
    await expect(paper.locator('[data-prd-section="5"]')).toBeInViewport();
    await screenshot("prd-read-" + width);
    await page.getByTestId("mb-prd-diff-tab").click();
  }
  await page.setViewportSize({ width: 1440, height: 844 });
  await page.getByRole("button", { name: "全文", exact: true }).click();
  await expect.poll(() => paper.evaluate(el => el.scrollTop)).toBeGreaterThan(0);
  await page.getByTestId("prd-font").click();
  await page.getByTestId("prd-nav-8").click();
  await expect(page.getByTestId("prd-quote-8")).toBeInViewport();
  await page.getByRole("button", { name: "开发", exact: true }).click();
  await expect(paper).toContainText("发布与回滚");
  await expect(page.getByTestId("prd-nav-3")).toContainText("数量修改与移除");
  await expect(page.getByTestId("prd-nav-7")).toHaveCount(0);
  await page.getByRole("button", { name: "源码", exact: true }).click();
  await expect(paper).toContainText("## 发布与回滚");
  await page.getByRole("button", { name: "全文", exact: true }).click();
  await expect(page.getByTestId("prd-quote-8")).toBeInViewport();
  await page.keyboard.press("Escape");
  await expect(open).toBeFocused();
  await expect(draft).toHaveValue("请把撤销时限改成 10 秒，并补充库存校验。");
  await open.click();
  await expect(page.getByTestId("prd-font")).toHaveAttribute("aria-pressed", "true");
  await diffView.locator(".prd-context").first().click();
  await paper.locator('[data-prd-section="3"] [data-prd-body] p').first().evaluate(element => {
    const range = document.createRange();
    range.selectNodeContents(element);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
  });
  await expect(page.getByTestId("prd-quote-selection")).toBeVisible();
  await screenshot("prd-selection");
  await page.getByTestId("prd-quote-selection").click();
  await expect(page.getByTestId("mb-composer-chips")).toContainText("03 数量修改与移除");
  await expect(draft).toHaveValue("请把撤销时限改成 10 秒，并补充库存校验。");
  await page.screenshot({ path: info.outputPath("prd-quote.png"), animations: "disabled" });
  unavailable = true;
  await open.click();
  await expect(paper).toContainText("无法读取上一版");
  await expect(page.getByTestId("mb-prd-diff-tab")).toHaveCount(0);
  await page.getByTestId("prd-quote-7").click();
  await expect(page.getByTestId("mb-composer-chips")).toContainText("07 验收用例");
  expect(writes.filter(w => w.path.includes("/webchat/"))).toEqual([]);
  await open.click();
  await page.getByTestId("prd-withdraw").click();
  expect(withdrawals).toEqual([]);
  await page.getByTestId("prd-confirm-withdraw").click();
  await expect(page.getByTestId("mb-prd-status-badge")).toContainText("已撤回");
  await expect(page.getByTestId("mb-prd-approve-btn")).toBeDisabled();
  expect(withdrawals).toEqual([{ conversation_id, revision: 2, artifact_ref: "cart-2", artifact_digest: digest }]);
  await page.getByTestId("prd-back").click();
  await draft.press("Enter");
  await expect(page.getByText("引用的版本已变化或无法访问。请移除引用，重新选择。")).toBeVisible();
  await expect(draft).toHaveValue("请把撤销时限改成 10 秒，并补充库存校验。");
  await page.screenshot({ path: info.outputPath("prd-stale-quote.png"), animations: "disabled" });
  expect(writes.filter(w => w.path.includes("/webchat/") || w.path.includes("chat-orchestrator"))).toEqual([]);
  expect(errors).toEqual([]);
});

test("Ask keeps the chat draft and requires a separate decision to register a PRD reply", async ({page}, info) => {
  const { errors, writes } = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  const turn = { ...scope, turn_id: "draft-1", state: "completed", created_at: "2026-12-13T02:44:00Z" };
  const markdown = "# Order history\n\nShow an audit table to account owners.";
  const revised = markdown + "\n\n## Acceptance\n\n1. Hide other accounts.";
  const publications: Record<string, unknown>[] = [];
  const latest = { revision: 1, turn_id: turn.turn_id, approval_state: "draft", title: "Order history",
    source_path: "", artifact_ref: "order-history", artifact_digest: "sha256:order" };
  await page.route("**/main-bot/overview*", route => route.fulfill({json:{
    ...scope, default_thread_id: scope.thread_id, counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: scope.thread_id, title: "Orders", bucket: "active" }],
  }}));
  await page.route("**/webchat/runtime?**", route => route.fulfill({json:{
    ...scope, turns: [turn], queue: [], threads: [], interactions: [], artifacts: [],
    messages: [
      { role: "user", message_id: "q", content: "Write a PRD for order history", created_at: turn.created_at },
      { role: "assistant", message_id: "a", content: markdown, created_at: "2026-12-13T02:44:03Z",
        attachment_refs: [{ turn_id: turn.turn_id }] },
    ],
  }}));
  await page.route("**/main-bot/threads/orders/prd", route => route.fulfill({json:{
    ...scope, latest_revision: publications.length, latest: publications.length ? latest : null,
    approval_state: publications.length ? "draft" : "none", revisions: publications.length ? [latest] : [],
    detected_prd_files: [],
  }}));
  await page.route("**/main-bot/threads/orders/prd/publish", route => {
    publications.push(route.request().postDataJSON());
    return route.fulfill({json: { ...scope, ok: true, ...latest }});
  });
  await page.route("**/main-bot/threads/orders/prd/preview?*", route => route.fulfill({json:{
    ...scope, latest_revision: 1, ...latest, markdown: revised,
  }}));
  await page.goto("/?project=ui-review&page=chat");
  const permission = page.getByTestId("mb-permission-trigger");
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Keep my notes");
  await expect(permission).toHaveAttribute("aria-label", /Ask/);
  const prepare = page.getByTestId("mb-prd-from-reply");
  await expect(prepare).toBeVisible();
  await page.screenshot({path: info.outputPath("ask-reply.png")});
  await prepare.click();
  await page.getByTestId("mb-prd-publish-form").getByRole("button", {name:"Cancel"}).click();
  await expect(prepare).toBeVisible();
  await expect(draft).toHaveValue("Keep my notes");
  await prepare.click();
  const editor = page.getByTestId("mb-prd-publish-form").locator("textarea");
  await expect(editor).toHaveValue(markdown);
  await editor.fill(revised);
  await expect(page.getByTestId("mb-prd-approve-btn")).toHaveCount(0);
  await page.screenshot({path: info.outputPath("ask-register.png")});
  await page.setViewportSize({width:390,height:844});
  await expect(editor).toHaveValue(revised);
  const submit = page.getByTestId("mb-prd-publish-submit-btn");
  expect((await submit.boundingBox())?.height).toBeGreaterThanOrEqual(44);
  await page.screenshot({path: info.outputPath("ask-register-390.png")});
  await page.setViewportSize({width:1280,height:720});
  expect(publications).toEqual([]);
  await page.getByTestId("mb-prd-publish-submit-btn").click();
  await expect(page.getByTestId("mb-prd-approve-btn")).toBeEnabled();
  await expect(page.getByTestId("mb-prd-review-card")).toContainText(latest.title);
  await page.screenshot({path: info.outputPath("ask-review.png")});
  await expect(draft).toHaveValue("Keep my notes");
  await expect(permission).toHaveAttribute("aria-label", /Ask/);
  expect(publications).toHaveLength(1);
  expect(publications[0]).toMatchObject({turn_id: turn.turn_id, conversation_id: scope.conversation_id, markdown: revised});
  expect(publications[0]).not.toHaveProperty("permission_profile");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("an oversized approved PRD prepares one bound review without starting or rematching", async ({ page }) => {
  const { errors, writes } = await installUiFixture(page);
  const project_id = "ui-review";
  const thread_id = "orders";
  const doc = {
    revision: 1, title: "Cart totals", artifact_ref: "cart-1", artifact_digest: "sha256:cart-1",
    approval_state: "approved", source_path: "docs/prd/cart.md",
    approval: { task_id: "T-2", approval_event_id: "approved", full_prd_recommended: true, matched_routes: [] },
  };
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id, conversation_id: "kanban-agent:ui-review", default_thread_id: thread_id, counts: {},
    child_activities: [], git_hooks: {}, threads: [{ thread_id, title: "Orders", bucket: "active" }],
  } }));
  await page.route("**/main-bot/threads/*/prd", route => route.fulfill({ json: {
    project_id, thread_id, latest_revision: 1, latest: doc, approval_state: "approved", revisions: [doc],
  } }));
  await page.route("**/tasks/T-2/prd-admission", route => route.fulfill({ json: { review: {
    task_id: "T-2", task_contract_digest: "digest", prior_terminal_event_id: "", request_id: "full-cart",
    criteria_count: 13, max_acceptance_criteria: 8, scope_count: 5, max_scope_files: 4,
  } } }));
  const prepared: unknown[] = [];
  await page.route("**/actions/workflow-request", route => {
    prepared.push(route.request().postDataJSON().payload);
    return route.fulfill({ json: { ok: true, request_id: "full-cart", status: "proposed" } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const card = page.getByTestId("full-prd-review");
  await expect(card).toContainText("13 acceptance criteria (limit 8)");
  await expect(card).toContainText("5 files (limit 4)");
  await expect(page.getByTestId("mb-rematch")).toHaveCount(0);
  expect(prepared).toHaveLength(0);
  await card.getByRole("button", { name: "Prepare full plan" }).click();
  await expect(card.getByRole("link")).toHaveAttribute("href", /page=workflows&project=ui-review&request=full-cart/);
  expect(prepared).toEqual([{
    task_id: "T-2", task_contract_digest: "digest", prior_terminal_event_id: "",
    prepare_workflow: true, prepare_full_prd: true,
  }]);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
