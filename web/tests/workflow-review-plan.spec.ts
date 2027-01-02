import { expect, test, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";

test.use({ locale: "zh-CN" });

async function setupReview(page: Page, configure?: () => Promise<void>) {
  const { errors, writes } = await installWorkspacePages(page);
  const request = {
    request_id: "REQ-UI", task_id: "GAME-21", revision: 3, status: "proposed", kind: "workflow",
    proposal_digest: "current", proposal_ref: { ref: "proposal-3" }, objective: "为星际快递增加双人计分，并修复暂停恢复后连击失效的问题",
  };
  const nodes = [
    { id: "rules", label: "梳理双人计分与暂停规则", roles: ["planner"], trigger: "需求确认" },
    { id: "score", label: "实现独立计分", roles: ["gameplay"], dependencies: ["rules"], trigger: "规则确认" },
    { id: "pause", label: "修复暂停后的连击", roles: ["engine"], dependencies: ["rules"], trigger: "规则确认" },
    { id: "verify", label: "回放双人对局并独立验收", roles: ["verifier"], dependencies: ["score", "pause"],
      trigger: "两个分支均已完成", dependency_events: ["对局回放就绪"], dependency_failure_events: ["回到计分或暂停分支修复"],
      input_ports: ["双人对局回放"], output_ports: ["自动化测试结果"], gate_profile: "暂停前后连击数一致" },
    { id: "report", label: "汇总验收证据", roles: ["judge"], dependencies: ["verify"], trigger: "测试通过" },
  ];
  const proposal = {
    flow_family: "Workflow", approval_status: "approvable", change_mode: "config_change",
    proposal_id: "proposal-3", validation_result_ref: { ref: "validation-3" },
    stage_graph: { nodes }, permissions: ["gameplay: workspace-write", "verifier: read-only"],
    completion_profile: { delivery_policy: "report_only", required_delivery_artifacts: [{ name: "回归测试报告与双人对局回放" }] },
    config_diff: "@@ -17 +17 @@\n-  lanes: 1\n+  lanes: 2",
  };
  const previous = { ...proposal, request_revision: 2, config_diff: "", permissions: ["verifier: workspace-write"],
    stage_graph: { nodes: [...nodes.slice(0, 3), { id: "legacy-check", label: "旧版验证", roles: ["developer"] }] } };
  const detail = {
    ok: true, result: request, proposal, previous_proposal: previous as typeof previous | null,
    requirement: { objective: request.objective, scope: ["game/score.ts", "game/pause.ts"],
      acceptance: ["两名玩家的连击与得分分别累计。","暂停 10 秒后恢复，保留原连击数。"] },
    prd_review_event_id: "approved", prd_blocker: "", links: {}, operation: {}, lifecycle: {} as Record<string, unknown>,
    artifacts: { effective_config: { yaml: "kind: ZfConfig\nspec:\n  lanes: 2" } },
  };
  await page.route("**/workflow-requests*", route => route.fulfill({ json: { items: [request] } }));
  await page.route("**/workflow-requests/REQ-UI", route => route.fulfill({ json: detail }));
  await configure?.();
  await page.setViewportSize({ width: 1440, height: 1060 });
  await page.goto("/?project=ui-review&page=workflows&request=REQ-UI");
  await expect(page.getByTestId("workflow-execution-plan")).toBeVisible();
  return { detail, errors, writes };
}

test("inspect a parallel proposal, follow a dependency and compare only trusted revisions", async ({ page }, info) => {
  const { detail, errors, writes } = await setupReview(page);
  const plan = page.getByTestId("workflow-execution-plan");
  await expect(plan.getByTestId("workflow-deliverables")).toHaveText("回归测试报告与双人对局回放");
  await expect(page.getByTestId("workflow-start")).toContainText("批准配置变更并启动");
  await expect(plan).toContainText("本地 Git");
  const route = plan.getByTestId("workflow-planning-path");
  await expect(route).toContainText("生成实施计划");
  await expect(route).toContainText("planner");
  await route.getByRole("button", { name: "梳理双人计分与暂停规则" }).click();
  await expect(plan.locator(".wf-plan-step[open] summary strong")).toHaveText("梳理双人计分与暂停规则");
  await plan.locator(".wf-plan-step[open] summary").click();
  await expect(plan).toContainText("保留原连击数");
  await plan.locator(".wf-plan-group > summary").click();
  await expect(plan.locator(".wf-plan-step:visible")).toHaveCount(5);
  await page.screenshot({ path: info.outputPath("workflow-parallel.png"), animations: "disabled" });
  const verify = plan.locator(".wf-plan-step").filter({ hasText: "回放双人对局并独立验收" }).filter({ has: page.locator('summary strong', { hasText: "回放双人" }) });
  await verify.locator("summary").click();
  await expect(verify.getByText("回到计分或暂停分支修复")).toBeVisible();
  await expect(verify.getByText("暂停前后连击数一致")).toBeVisible();
  await verify.evaluate(el => el.scrollIntoView({ block: "center" }));
  await page.screenshot({ path: info.outputPath("workflow-rework.png"), animations: "disabled" });
  await verify.getByRole("button", { name: "实现独立计分" }).click();
  await expect(plan.locator(".wf-plan-step[open] summary strong").filter({ hasText: "实现独立计分" })).toBeVisible();
  const delta = plan.locator(".wf-plan-delta");
  await expect(delta).toContainText("legacy-check");
  await expect(delta).toContainText("verifier: workspace-write");
  await expect(delta).toContainText("verifier: read-only");
  await delta.evaluate(el => el.scrollIntoView({ block: "start" }));
  await page.screenshot({ path: info.outputPath("workflow-changes.png"), animations: "disabled" });
  detail.previous_proposal = null;
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(delta).toContainText("无法比较方案");
  await expect(delta).not.toContainText("legacy-check");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a redacted empty config comparison differs from missing or unreadable data", async ({ page }) => {
  const { detail, errors, writes } = await setupReview(page);
  const delta = page.locator(".wf-plan-delta");
  await expect(delta.locator("pre")).toContainText("+  lanes: 2");
  detail.proposal.config_diff = "";
  const refresh = async (artifact: object) => {
    Object.assign(detail.artifacts, { config_diff: artifact });
    await page.evaluate(() => dispatchEvent(new Event("online")));
  };
  await refresh({ changed: true, unified_diff: "" });
  await expect(delta).toContainText("文件摘要已变化");
  await expect(delta).toContainText("脱敏后的生效配置没有可显示的差异");
  await expect(delta).not.toContainText("配置差异不可用");
  await expect(page.getByTestId("workflow-start")).toContainText("批准配置变更并启动");
  await refresh({ status: "unreadable" });
  await expect(delta).toContainText("配置差异不可用");
  await refresh({ changed: false, unified_diff: "" });
  await expect(delta).toContainText("脱敏后的生效配置没有可显示的差异");
  await expect(delta).not.toContainText("文件摘要已变化");
  await refresh({ changed: true });
  await expect(delta).toContainText("配置差异不可用");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("PRD review follows candidate verification and displays only a settled shipment", async ({ page }, info) => {
  const { detail, writes, errors } = await setupReview(page);
  detail.result.kind = "prd";
  detail.proposal.flow_family = "PrdFlow";
  detail.proposal.completion_profile = { delivery_policy: "ship_candidate", required_delivery_artifacts: [] };
  detail.proposal.stage_graph.nodes = [
    ["prd-plan", "prd.requested"], ["prd-post-verify-discovery", "flow.discovery.requested"],
    ["prd-lanes-impl", "task_map.ready"], ["prd-lanes-verify", "candidate.ready"], ["prd-lanes-final", "flow.goal.closed"],
  ].map(([id, trigger]) => ({ id, label: id, trigger, roles: [id] }));
  const refresh = () => page.evaluate(() => dispatchEvent(new Event("online")));
  await refresh();
  const plan = page.getByTestId("workflow-execution-plan");
  await expect(plan.locator(".wf-plan-step summary strong")).toHaveText(["规划", "实施", "验证", "验证后扫描", "最终验收"]);
  const delivery = plan.getByTestId("workflow-deliverables");
  await expect(delivery).toContainText("计划交付通过验证的候选版本");
  detail.result.status = "completed";
  detail.lifecycle = { terminal: "run.goal.completed", submitted: true };
  await refresh();
  await expect(delivery).toHaveText("候选版本尚无可核对的交付提交。");
  detail.lifecycle.shipped = { target_branch: "dev", final_commit: "abcdef0123456789" };
  await refresh();
  await expect(delivery).toHaveText("已交付到 dev · abcdef01");
  await expect(delivery.getByTitle("abcdef0123456789")).toBeVisible();
  await page.screenshot({ path: info.outputPath("workflow-delivered.png"), animations: "disabled" });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("approval rechecks request revision, expired PRDs disable actions and terminal failures have no launch", async ({ page }) => {
  const { detail, writes, errors } = await setupReview(page);
  const submit = page.getByTestId("workflow-start");
  await expect(submit).toBeEnabled();
  detail.result.revision += 1;
  await submit.click();
  await expect(page.getByTestId("workflow-proposal-feedback")).toContainText("重新审阅");
  detail.prd_blocker = "关联需求已更新";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(submit).toBeDisabled();
  await expect(page.getByTestId("workflow-execution-plan")).toContainText(detail.prd_blocker);
  detail.prd_blocker = "";
  detail.prd_review_event_id = "restored";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(page.locator(".workflow-proposal-notice.tone-error").filter({ hasText: "PRD approval changed" })).toBeVisible();
  await expect(submit).toBeDisabled();
  await page.getByRole("button", { name: "刷新工作流", exact: true }).click();
  await expect(submit).toBeEnabled();
  detail.lifecycle = { submitted: true, run_started: true, terminal: "run.failed" };
  detail.result.status = "failed";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(page.locator(".workflow-goal-context")).toContainText("失败");
  await expect(submit).toHaveCount(0);
  await expect(page.getByTestId("workflow-execution-plan")).toContainText("尚无交付凭据");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a receipt waits for the run projection without offering another start", async ({ page }) => {
  const { detail, errors } = await setupReview(page);
  const calls: string[] = [];
  await page.route("**/actions/workflow-*", route => {
    const action = route.request().url().split("/").pop()!;
    calls.push(action);
    expect(route.request().postDataJSON().payload.prd_review_event_id).toBe("approved");
    return route.fulfill({ json: { action, ok: true, status: action === "workflow-config-apply" ? "completed" : "accepted" } });
  });
  await page.getByTestId("workflow-start").click();
  await expect(page.locator(".workflow-goal-context")).toContainText("已提交，等待运行");
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
  expect(calls).toEqual(["workflow-config-apply", "workflow-submit"]);
  detail.lifecycle = { submitted: true, run_started: true, terminal: "run.completed", refs: { completion_receipt_ref: { ref: "receipt-21" } } };
  detail.result.status = "completed";
  await page.evaluate(() => dispatchEvent(new Event("online")));
  await expect(page.locator(".workflow-goal-context")).toContainText("已完成");
  await expect(page.getByTestId("workflow-execution-plan")).toContainText("receipt-21");
  expect(errors).toEqual([]);
});

test("approval overview binds independent readers by task and criterion", async ({ page }) => {
  const ports = {
    task_map: { tasks: ["T1", "T2"].map(task_id => ({
      task_id, title: task_id === "T1" ? "导出服务" : "导出历史",
      acceptance_criteria: [{ id: "AC1", statement: "按租户隔离", verification_owner: "task_verify" }],
    })) },
    product_acceptance_spec: { candidate_reader_assignments: [
      { role_instance: "verify-lane-1", acceptance: [{ task_id: "T1", acceptance_id: "AC1" }] },
    ] },
  };
  await page.route("**/api/projects/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/operator/inbox")) return route.fulfill({ json: { items: [], pending: [], summary: {}, policy: {} } });
    for (const [name, json] of Object.entries(ports)) {
      if (path.endsWith(`/artifacts/${name}`)) return route.fulfill({ json });
    }
    return route.fulfill({ json: { plan_id: "PLAN-1", status: "pending", content_kind: "full", markdown: "# 导出审计",
      refs: {}, artifacts: Object.keys(ports).map(name => ({ name })), actions: {} } });
  });
  await page.goto("/tests/inbox-workflow.html?surface=inbox&plan=PLAN-1");
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await dialog.getByRole("button", { name: "审批概览", exact: true }).click();
  await expect(dialog.getByText("T2 / AC1 尚未分配独立验收人")).toBeVisible();
  await expect(dialog.getByLabel("T1 独立验收分工")).toContainText("verify-lane-1");
  await expect(dialog.getByLabel("T2 独立验收分工")).toContainText("未分配");
  await dialog.getByLabel("T2 独立验收分工").scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath("reader-assignments.png") });
  await expect(page.getByTestId("actions")).toHaveText("[]");
});

test("recover the exact accepted request after refresh without reapplying its config", async ({ page }, info) => {
  const { detail, errors } = await setupReview(page);
  detail.result.status = "requested";
  detail.links = { intake_ref: "artifacts/intake/REQ-UI.json", run_id: "REQ-UI" };
  detail.lifecycle = { submitted: true, runtime_start_failed: true, runtime_start_failure_event_id: "failure-1",
    runtime_start_resources: ["/work/checkout/web/node_modules"], runtime_start_holder_pids: [541, 542] };
  const calls: string[] = [];
  await page.route("**/actions/workflow-*", route => {
    const action = route.request().url().split("/").pop()!;
    calls.push(action);
    expect(route.request().postDataJSON()).toMatchObject({
      idempotency_key: "web-recover-failure-1",
      payload: { request_id: "REQ-UI", proposal_digest: "current", proposal_ref: { ref: "proposal-3" },
        intake_ref: "artifacts/intake/REQ-UI.json" },
    });
    detail.lifecycle = { submitted: true };
    return route.fulfill({ status: 202, json: { action, ok: true, status: "accepted" } });
  });
  await page.reload();
  const failure = page.getByTestId("workflow-runtime-start-failure");
  await expect(failure).toContainText("REQ-UI");
  await expect(failure).toContainText("/work/checkout/web/node_modules");
  await expect(failure).toContainText("541, 542");
  await expect(failure).toContainText("项目负责人");
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("recover.png"), animations: "disabled" });
  await failure.getByRole("button", { name: "重试原请求" }).click();
  await expect(failure).toHaveCount(0);
  await expect(page.getByRole("region", { name: "目标上下文" })).toContainText("已提交，等待运行");
  expect(calls).toEqual(["workflow-submit"]);
  expect(errors).toEqual([]);
});

test("a report-only preview offers an explicit delivery draft without applying or starting", async ({ page }) => {
  const actions: string[] = [];
  const { errors, writes } = await setupReview(page, () => page.route("**/workflow-preview-review", async route => {
    const body = route.request().postDataJSON();
    actions.push(body.operation);
    if (body.operation === "context") return route.fulfill({ json: { ok: true, fields: {
      "config.0.deliveryPolicy": { editable: true, value: "report_only", replacement: "ship_candidate" },
    } } });
    expect(body).toMatchObject({ operation: "delivery", delivery_policy: "ship_candidate",
      request_id: "REQ-UI", revision: 3, proposal_digest: "current" });
    return route.fulfill({ json: { ok: true, draft_ref: { ref: "review-1" },
      changes: [{ field: "config.0.deliveryPolicy", before: "report_only", after: "ship_candidate" }] } });
  }));
  await page.getByRole("button", { name: "请 Agent 调整" }).click();
  await page.getByTestId("review-delivery").click();
  const diff = page.getByTestId("review-diff");
  await expect(diff).toContainText("report_only");
  await expect(diff).toContainText("ship_candidate");
  await expect(page.getByTestId("workflow-start")).toBeDisabled();
  await diff.getByRole("button", { name: "Discard" }).click();
  await expect(page.getByTestId("workflow-start")).toBeEnabled();
  expect(actions.filter(op => op !== "context")).toEqual(["delivery"]);
  expect(writes).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("starting a Light workflow and approving its verified candidate are separate actions", async ({ page }) => {
  const { detail, errors } = await setupReview(page);
  detail.proposal.flow_family = "PrdFlow";
  detail.proposal.change_mode = "run_parameters_only";
  Object.assign(detail.proposal.completion_profile, { delivery_policy: "ship_candidate", delivery_approval: "before_delivery" });
  await page.reload();
  await expect(page.getByTestId("workflow-execution-plan")).toContainText("验收后需在 Web 批准本地合并");
  await expect(page.getByTestId("workflow-start")).toContainText("批准并启动");
  detail.result.status = "running";
  detail.links = { run_id: "REQ-UI" };
  detail.lifecycle = { submitted: true, run_started: true };
  const calls: unknown[] = [];
  const checkpoint = { run_id: "REQ-UI", event_id: "hold-5", phase: "run.goal.completion.blocked", branch: "sample",
    reason: "pre_delivery_human_approval", target_commit: "a".repeat(40), action: "approve_delivery" };
  await page.route("**/workflow-delivery-review*", route => {
    if (route.request().method() === "POST") {
      calls.push(route.request().postDataJSON());
      return route.fulfill({ json: { ok: true, status: "approved" } });
    }
    return route.fulfill({ json: calls.length ? {} : checkpoint });
  });
  await page.reload();
  const panel = page.getByLabel("验收通过，待批准合并");
  const confirm = panel.getByRole("button", { name: "批准本地合并" });
  await expect(panel).toContainText("sample");
  await expect(confirm).toBeDisabled();
  await panel.getByRole("textbox").fill("AC-05 审批");
  await expect(confirm).toBeDisabled();
  await panel.getByRole("checkbox").check();
  expect(calls).toEqual([]);
  await confirm.click();
  await expect(panel).toHaveCount(0);
  expect(calls).toHaveLength(1);
  expect(calls[0]).toMatchObject({ action: "approve_delivery", branch: "sample", event_id: "hold-5", run_id: "REQ-UI",
    target_commit: checkpoint.target_commit, acknowledged: true, evidence: "AC-05 审批" });
  expect(errors).toEqual([]);
});

test("a stale plan stays readable but cannot launch until the detail retry succeeds", async ({ page }) => {
  await page.clock.install();
  const { detail, errors, writes } = await setupReview(page);
  const submit = page.getByTestId("workflow-start");
  await expect(submit).toBeEnabled();
  let reads = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/workflow-requests/REQ-UI", async route => {
    ++reads;
    await held;
    await route.fulfill({ json: detail });
  });
  await page.clock.fastForward(8_500);
  await expect.poll(() => reads).toBe(1);
  await page.clock.fastForward(8_500);
  await expect.poll(() => reads).toBe(2);
  await expect(page.getByRole("alert")).toContainText("详情刷新超时");
  await expect(page.getByTestId("workflow-execution-plan")).toBeVisible();
  await expect(submit).toBeDisabled();
  release();
  await expect(submit).toBeEnabled();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

for (const changed of [false, true]) {
  const approval = changed ? "a revised PRD approval" : "the original PRD approval";
  test(`a pre-launch timeout never replays a write and respects ${approval}`, async ({ page }) => {
    await page.clock.install();
    const { detail, errors, writes } = await setupReview(page);
    const submit = page.getByTestId("workflow-start");
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    let reads = 0;
    await page.route("**/workflow-requests/REQ-UI", async route => {
      if (++reads === 1) await held;
      await route.fulfill({ json: detail });
    });
    await submit.click();
    await expect.poll(() => reads).toBe(1);
    if (changed) detail.prd_review_event_id = "another-approval";
    await page.clock.fastForward(31_000);
    await expect(page.getByTestId("workflow-proposal-feedback")).toContainText("核对超时");
    await expect.poll(() => reads).toBeGreaterThanOrEqual(2);
    release();
    await page.clock.runFor(500);
    if (changed) {
      await expect(page.getByRole("alert")).toContainText("PRD approval changed");
      await expect(submit).toBeDisabled();
      await page.getByRole("button", { name: "刷新工作流", exact: true }).click();
    }
    await expect(submit).toBeEnabled();
    expect(writes).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test("startup exit shows a safe diagnostic before retry", async ({ page }, info) => {
  const { detail, errors } = await setupReview(page);
  detail.result.status = "requested";
  detail.links = { intake_ref: "artifacts/intake/REQ-UI.json", run_id: "REQ-UI" };
  detail.lifecycle = { submitted: true, runtime_start_failed: true, runtime_start_failure_event_id: "failure-2",
    runtime_start_exit_code: 23, reason: "sensitive runtime log", log_ref: "/private/project/logs/start.log" };
  await page.reload();
  const failure = page.getByTestId("workflow-runtime-start-failure");
  await expect(failure).toContainText(/退出码\s*23|Exit code\s*23/);
  await expect(failure).toContainText("logs/workflow-runtime-start.log");
  await expect(failure).not.toContainText(/sensitive|private/);
  await expect(failure.getByRole("button", { name: /重试原请求|Retry original request/ })).toBeEnabled();
  await page.screenshot({ path: info.outputPath("startup-exit.png"), animations: "disabled" });
  expect(errors).toEqual([]);
});

test("startup failure names the owner and keeps missing recovery evidence non-actionable", async ({ page }, info) => {
  const { detail, errors } = await setupReview(page);
  detail.result.status = "requested";
  detail.links = { intake_ref: "artifacts/intake/REQ-UI.json", run_id: "REQ-UI" };
  detail.lifecycle = { submitted: true, runtime_start_failed: true, runtime_start_failure_event_id: "fault-2" };
  await page.reload();
  const failure = page.getByTestId("workflow-runtime-start-failure");
  await expect(failure).toContainText("项目负责人");
  await expect(failure).toContainText("启动日志");
  await expect(failure.getByRole("button", { name: "重试原请求" })).toBeEnabled();
  await page.screenshot({ path: info.outputPath("runtime-owner.png"), animations: "disabled" });
  detail.lifecycle = { submitted: true, runtime_start_failed: true };
  await page.reload();
  await expect(failure).toContainText("项目负责人");
  await expect(failure).toContainText("刷新");
  await expect(failure.getByRole("button")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("revise a rejected PRD on the same request without launching or approving its replacement", async ({ page }, info) => {
  const { detail, errors, writes } = await setupReview(page);
  Object.assign(detail.result, { kind: "prd", requirement_spec_digest: "spec-3" });
  Object.assign(detail.links, { intake_ref: "artifacts/intake/REQ-UI.json" });
  Object.assign(detail.requirement, { revision: 3, constraints: ["仅本地"],
    acceptance: ["AC-01\n原文必须保留", "AC-02"], clarification_answers: [{ question: "限时", answer: "1000" }] });
  const calls: Record<string, unknown>[] = [];
  await page.route("**/actions/workflow-reject", route => {
    calls.push(route.request().postDataJSON().payload);
    detail.result.status = "rejected";
    return route.fulfill({ json: { ok: true, action: "workflow-reject", status: "rejected" } });
  });
  await page.route("**/api/projects/ui-review/workflow-clarify", route => {
    calls.push(route.request().postDataJSON());
    if (calls.length === 2) return route.fulfill({ status: 409, json: { ok: false, reason: "stale_revision" } });
    return route.fulfill({ json: { ok: true, status: "ready",
      result: { revision: 4, requirement_spec_digest: "spec-4" } } });
  });
  await page.route("**/api/projects/ui-review/workflow-submit", route => {
    calls.push(route.request().postDataJSON());
    Object.assign(detail.result, { status: "proposed", revision: 4, requirement_spec_digest: "spec-4",
      proposal_digest: "replacement", proposal_ref: { ref: "proposal-4" } });
    Object.assign(detail.requirement, { revision: 4, constraints: ["仅本地", "指定七项检查"] });
    return route.fulfill({ json: { ok: true, status: "proposed" } });
  });
  await page.getByRole("button", { name: "详情", exact: true }).click();
  await page.locator('summary[title="More actions"]').click();
  await page.getByRole("button", { name: "Reject proposal" }).click();
  const revise = page.getByRole("button", { name: "修订原请求" });
  await expect(revise).toBeVisible();
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
  expect(calls).toEqual([expect.objectContaining({ request_id: "REQ-UI", proposal_digest: "current" })]);
  await page.reload();
  await revise.click();
  const panel = page.getByTestId("workflow-clarification");
  await expect(page.getByTestId("workflow-readiness")).toContainText("Proposal rejected");
  await expect(panel).toContainText("已记录 1 项决定");
  await panel.getByLabel("约束条件").fill("仅本地\n指定七项检查");
  await page.screenshot({ path: info.outputPath("revise-request.png") });
  const save = panel.getByTestId("workflow-save-prepare-proposal");
  await save.click();
  await expect(page.getByTestId("workflow-proposal-feedback")).toContainText("stale_revision");
  expect(calls).toHaveLength(2);
  await save.click();
  await expect(page.getByTestId("workflow-start")).toBeEnabled();
  expect(calls).toHaveLength(4);
  expect(calls[2]).toMatchObject({ request_id: "REQ-UI", kind: "prd", intake_ref: "artifacts/intake/REQ-UI.json",
    expected_revision: 3, expected_requirement_digest: "spec-3", confirm: true, constraints: ["仅本地", "指定七项检查"] });
  expect(calls[2]).not.toHaveProperty("acceptance");
  expect(calls[2]).not.toHaveProperty("clarification_answers");
  expect(calls[3]).toMatchObject({ request_id: "REQ-UI", expected_revision: 4, expected_requirement_digest: "spec-4", apply: false });
  expect(calls[3]).not.toHaveProperty("prd_review_event_id");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("an unbound or already submitted rejected preview never allows revision", async ({ page }) => {
  const { detail } = await setupReview(page);
  Object.assign(detail.result, { status: "rejected", kind: "prd", requirement_spec_digest: "spec-3" });
  Object.assign(detail.requirement, { revision: 3 });
  await page.reload();
  await expect(page.locator(".workflow-goal-context")).toContainText("已拒绝");
  const revise = page.getByRole("button", { name: "修订原请求" });
  await expect(revise).toHaveCount(0);
  Object.assign(detail.links, { intake_ref: "intake" });
  detail.lifecycle.submitted = true;
  await page.reload();
  await expect(page.locator(".workflow-goal-context")).toBeVisible();
  await expect(revise).toHaveCount(0);
});

test("delivery approval checkpoint replaces generic blocking in both plan labels", async ({ page }) => {
  const { detail, errors, writes } = await setupReview(page);
  detail.result.status = "blocked";
  detail.links = { run_id: "REQ-UI" };
  detail.lifecycle = { submitted: true, run_started: true };
  const checkpoint = { run_id: "REQ-UI", event_id: "hold-5", phase: "run.goal.completion.blocked", branch: "sample",
    reason: "pre_delivery_human_approval", target_commit: "a".repeat(40), action: "approve_delivery" };
  await page.route("**/workflow-delivery-review*", route => route.fulfill({ json: checkpoint }));
  await page.goto("/?project=ui-review&page=workflows&request=REQ-UI&section=plan");
  const title = "验收通过，待批准合并";
  await expect(page.getByLabel(title)).toBeVisible();
  await expect(page.locator(".ws-heading [data-phase], .wfr-heading [data-phase]")).toHaveText(title);
  await expect(page.locator(".wf-plan-outcome > strong")).toHaveText(title + " · REQ-UI");
  await expect(page.getByTestId("workflow-start")).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a delivery hold arriving during the same wait refreshes only the bound run", async ({ page }, info) => {
  await page.clock.install();
  const { detail, errors, writes } = await setupReview(page);
  detail.result.status = "running";
  detail.links = { run_id: "run-7" };
  detail.lifecycle = { submitted: true, run_started: true, admission: { status: "running" }, execution_phase: "waiting" };
  const checkpoint = { run_id: "run-7", event_id: "hold-7", phase: "run.goal.completion.blocked", branch: "dev",
    reason: "pre_delivery_human_approval", target_commit: "a".repeat(40), action: "approve_delivery" };
  const reads: string[] = [];
  let available = false;
  await page.route("**/workflow-delivery-review*", route => {
    const url = new URL(route.request().url());
    reads.push(route.request().method() + " " + url.pathname + url.search);
    return route.fulfill({ json: available ? checkpoint : {} });
  });
  await page.goto("/?project=ui-review&page=workflows&request=REQ-UI&section=plan");
  const heading = page.locator(".ws-heading [data-phase], .wfr-heading [data-phase]");
  const title = "验收通过，待批准合并";
  const panel = page.getByLabel(title);
  await expect(heading).toHaveAttribute("data-phase", "waiting");
  await expect(heading).toHaveText("等待执行");
  await expect.poll(() => reads.length).toBeGreaterThan(0);
  const baseline = reads.length;
  await page.screenshot({ path: info.outputPath("waiting.png") });
  const emit = (id: string, payload: Record<string, unknown>, type = "run.goal.completion.blocked") =>
    page.evaluate(detail => window.dispatchEvent(new CustomEvent("fixture:sse", { detail })), { id, type, payload });
  available = true;
  await emit("another-run", { run_id: "run-8" });
  await emit("another-project", { project_id: "other", run_id: "run-7" });
  await emit("another-request", { request_id: "REQ-OLD", run_id: "run-7" });
  await emit("conflicting-run", { run_id: "run-7", workflow_run_id: "run-8" });
  await emit("unbound", { request_id: "REQ-UI" });
  await emit("noise", { run_id: "run-7" }, "worker.heartbeat");
  await page.clock.runFor(800);
  expect(reads).toHaveLength(baseline);
  await expect(panel).toHaveCount(0);

  const payload = { run_id: "run-7", workflow_run_id: "run-7", blockers: ["pre_delivery_human_approval"] };
  await emit("hold-7", payload);
  await expect(panel).toBeVisible({ timeout: 3_000 });
  await expect(heading).toHaveAttribute("data-phase", "waiting");
  await expect(heading).toHaveText(title);
  await expect(page.locator(".wf-plan-outcome > strong")).toHaveText(title + " · REQ-UI");
  await expect(panel.getByRole("button", { name: "批准本地合并" })).toBeDisabled();
  await panel.getByRole("textbox").fill("仅核对本地候选");
  await emit("hold-7", payload);
  await page.clock.runFor(800);
  await expect(panel.getByRole("textbox")).toHaveValue("仅核对本地候选");
  await page.screenshot({ path: info.outputPath("pending.png") });
  expect(reads).toHaveLength(baseline + 1);
  expect(new Set(reads)).toEqual(new Set(["GET /api/projects/ui-review/workflow-delivery-review?run_id=run-7"]));
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test("a held delivery read cannot replace a newer gate and legacy polling still recovers", async ({ page }) => {
  await page.clock.install();
  const { detail, errors, writes } = await setupReview(page);
  detail.result.status = "running";
  detail.links = { run_id: "run-8" };
  detail.lifecycle = { submitted: true, run_started: true, admission: { status: "running" }, execution_phase: "waiting" };
  const checkpoint = { run_id: "run-8", event_id: "gate", phase: "run.goal.completion.blocked", branch: "dev",
    reason: "pre_delivery_human_approval", target_commit: "d".repeat(40), action: "approve_delivery" };
  let reads = 0;
  let release!: () => void;
  const stale = new Promise<void>(resolve => { release = resolve; });
  let hold = true;
  let active = true;
  await page.route("**/workflow-delivery-review*", async route => {
    ++reads;
    if (hold) {
      await stale;
      return route.fulfill({ json: { ...checkpoint, event_id: "old", target_commit: "a".repeat(40) } });
    }
    return route.fulfill({ json: active ? checkpoint : {} });
  });
  await page.goto("/?project=ui-review&page=workflows&request=REQ-UI&section=plan");
  await expect.poll(() => reads).toBeGreaterThan(0);
  hold = false;
  const signal = (id: string, type: string) => page.evaluate(detail =>
    window.dispatchEvent(new CustomEvent("fixture:sse", { detail })), { id, type, payload: { workflow_run_id: "run-8" } });
  const panel = page.getByLabel("验收通过，待批准合并");
  try {
    await signal("gate", "run.goal.completion.blocked");
    await expect(panel).toContainText("dddddddddddd", { timeout: 3_000 });
  } finally {
    release();
  }
  await page.clock.runFor(800);
  await expect(panel).toContainText("dddddddddddd");
  active = false;
  await signal("approved-elsewhere", "run.delivery.approved");
  await expect(panel).toHaveCount(0, { timeout: 3_000 });
  // A disconnected or older stream may have no gate event. Keep the bounded fallback.
  active = true;
  await page.clock.fastForward(20_100);
  await expect(panel).toContainText("dddddddddddd");
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
