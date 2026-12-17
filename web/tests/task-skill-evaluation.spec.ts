import { readFile } from "node:fs/promises";
import { expect, test, type Route } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const firstRevision = {
  workflow_run_id: "workflow-A", task_outcome: "blocked", operation_id: "op", attempt_id: "a-1",
  dispatch_id: "d1", revision: 1, digest: "first-digest", change_reason: "terminal_observed", predecessor: null,
  critical_status: "pending", score: { percent: null, passed: 0, denominator: 0, unknown: 5, not_applicable: 0, coverage: 0 },
  recommendation: { action: "复核冻结证据" }, criteria: [], skills: [],
};

test("task reader opens the selected task's Skill assessment on demand and distinguishes failures from missing scores", async ({ page }, testInfo) => {
  await installUiFixture(page);
  const task = { id: "SKILL-LONG-DETAIL", title: "等待完整详情的任务", status: "in_progress" };
  const pendingDetails: Route[] = [];
  await page.route(/\/tasks\/SKILL-LONG-DETAIL(?:\?.*)?$/, route => { pendingDetails.push(route); });
  const requested: string[] = [];
  let response: "error" | "empty" | "score" = "error";
  await page.route("**/tasks/*/skill-evaluations?*", route => {
    const url = new URL(route.request().url());
    requested.push(url.pathname + url.search);
    if (response === "error") return route.fulfill({ status: 403, body: "assessment unavailable" });
    const cards = response === "empty" ? [] : [{ ...firstRevision, score: { ...firstRevision.score, percent: 75, passed: 3, denominator: 4 } }];
    return route.fulfill({ json: { cards } });
  });
  await page.goto(`/?page=task&project=ui-review&task=${task.id}`);
  const reader = page.getByRole("region", { name: "任务详情" });
  const entry = reader.getByText("任务 Skill 评估", { exact: true });
  await expect(entry).toBeVisible();
  await expect.poll(() => pendingDetails.length).toBeGreaterThan(0);
  await expect(reader.getByRole("heading", { name: task.title })).toHaveCount(0);
  expect(requested).toEqual([]);
  await entry.click();
  const panel = reader.getByTestId("task-skill-evaluations");
  await expect(panel.getByRole("alert")).toContainText("任务评分卡读取失败");
  await expect(panel.getByText(/尚无已发布/)).toHaveCount(0);
  response = "empty";
  await panel.getByRole("button", { name: "刷新评估" }).click();
  await expect(panel.getByRole("status")).toContainText("该任务尚无已发布的评分卡");
  await expect(panel.getByRole("alert")).toHaveCount(0);
  response = "score";
  await panel.getByRole("button", { name: "刷新评估" }).click();
  await expect(panel.getByText(/75%.*3\/4/)).toBeVisible();
  expect(new Set(requested)).toEqual(new Set([`/api/projects/ui-review/tasks/${task.id}/skill-evaluations?history=false`]));
  await Promise.all(pendingDetails.map(route => route.fulfill({ json: {
    task, events: [], contract: { acceptance: "确认任务的交付内容" },
    deliverables: [{ name: "交付报告", sha256: "a".repeat(64) }],
  } })));
  await expect(reader.getByRole("heading", { name: task.title })).toBeVisible();
  await expect(panel.getByText(/75%.*3\/4/)).toBeVisible();
  const sections = reader.getByRole("heading", { name: "验收条件" })
    .or(reader.getByRole("heading", { name: "交付结果" })).or(entry)
    .or(reader.getByRole("region", { name: "Task conversation" }));
  await expect(sections).toHaveCount(4);
  await expect(sections.nth(0)).toHaveText("验收条件");
  await expect(sections.nth(1)).toHaveText("交付结果");
  await expect(sections.nth(2)).toHaveText("任务 Skill 评估");
  await expect(sections.nth(3)).toHaveAccessibleName("Task conversation");
  await testInfo.attach("task-reader-assessment", { body: await panel.screenshot(), contentType: "image/png" });
});

test("task score, unknowns, evidence and revision follow the selected project", async ({ page }, testInfo) => {
  const second = { ...firstRevision, revision: 2, digest: "second-digest", predecessor: firstRevision.digest,
    change_reason: "independent_review_updated", critical_status: "failed", task_outcome: "passed",
    review_evidence: { H1: "evt-host" },
    independent_review: { status: "reviewed", requested_model: "local:1", rule: "task-verify-independent.v3",
      trigger: "sample_released", input_digest: "input-digest", decision: { critical_false_release: true,
        limitation: "单次观察", owner: "evidence_producer", items: [{id: "AC-1", finding: "violated", judgment: "contradicts", reason: "归档输出与要求冲突", citations: ["H1"]}] } },
    score: { percent: 50, passed: 1, denominator: 2, unknown: 3, not_applicable: 0, coverage: 0.4 },
    criteria: [{ id: "frozen_target_and_contract", result: "fail", reason: "目标提交冲突", critical: true, evidence_refs: ["evt-target"] }],
    skills: [{ name: "review", read_status: "observed_header", invocation: "unknown",
      read_event_ids: ["evt-read"], invocation_event_ids: [] }],
  };
  await page.route("**/api/projects/*/tasks/same-task/skill-evaluations?*", route => {
    const url = new URL(route.request().url());
    const cards = url.pathname.includes("/second/") ? [] : url.searchParams.get("history") === "true" ? [firstRevision, second] : [second];
    return route.fulfill({ json: { cards } });
  });
  await page.goto("/tests/task-inputs.html?evaluations");
  const panel = page.getByTestId("task-skill-evaluations");
  await panel.getByText(/修订 2.*50%.*1\/2.*关键项失败/).click();
  await expect(panel).toContainText("未知 3 · 不适用 0 · 可判定覆盖率 40%");
  await expect(panel.getByText("evt-target")).toBeVisible();
  await expect(panel.getByText("目标提交冲突")).toBeVisible();
  await panel.getByText("独立语义复核 · 已复核").click();
  await expect(panel.getByRole("alert")).toHaveText("独立评审发现关键误放行");
  await expect(panel).toContainText("AC-1 · violated · contradicts · 归档输出与要求冲突 · evt-host");
  await panel.getByText(/Skill 调用与读取/).click();
  await expect(panel.getByText("evt-read")).toBeVisible();
  await testInfo.attach("scorecard", { body: await panel.screenshot(), contentType: "image/png" });
  await panel.getByLabel("显示历史修订").check();
  await expect(panel.getByText(/修订 1.*待评分.*0\/0.*关键项待证/)).toBeVisible();
  await page.getByRole("button", { name: "切换项目" }).click();
  await expect(panel).toContainText("尚无已发布的评分卡");
  await expect(panel).not.toContainText("evt-target");
});

test("reference comparison uses paired trial data and distinguishes project dispatches", async ({ page }, testInfo) => {
  const report = JSON.parse(await readFile(new URL("../src/data/skill-loading-reference.json", import.meta.url), "utf-8"));
  const card = {
    workflow_run_id: "workflow-B", attempt_id: "verify-2", dispatch_id: "d2", revision: 1,
    score: { percent: null, passed: 0, denominator: 0, unknown: 1 }, criteria: [],
    skills: [{ name: report.skill, digest: report.skill_digest, auto_inject: true, load_on_demand: false,
      read_event_ids: [], invocation_event_ids: [] }],
    provider: "codex", configured_model: "project-assigned-model", recommendation: {action: "复核证据"},
  };
  await page.route("**/api/projects/*/tasks/same-task/skill-evaluations?*", route =>
    route.fulfill({json: {cards: route.request().url().includes("/first/") ? [card] : []}}));
  await page.goto("/tests/task-inputs.html?evaluations");
  const panel = page.getByTestId("task-skill-evaluations");
  await panel.getByText("Skill 加载策略对照（参考试验）").click();
  const comparison = panel.getByRole("region", {name: "Skill 加载策略参考试验"});
  await expect(comparison.getByRole("heading", {name: "按需加载可进入小范围试验"})).toBeVisible();
  await expect(comparison).toContainText("zf-browser-e2e-contract");
  await expect(comparison).toContainText("项目策略未变更");
  await expect(comparison.getByRole("row", {name: /^按需加载/})).toContainText("9/10");
  await comparison.getByRole("combobox", {name: "参考试验"}).selectOption("previous");
  await expect(comparison.getByRole("heading", {name: "保留默认必读"})).toBeVisible();
  await expect(comparison).toContainText(report.model);
  await expect(comparison).toContainText("project-assigned-model · 默认必读 · Skill 摘要一致");
  for (const split of ["test","selection"]) {
    await comparison.getByRole("combobox", { name: "案例集" }).selectOption(split);
    const score = report.splits[split];
    await expect(comparison).toContainText(`完整三组配对 ${score.matched_pairs}/${score.expected_pairs}`);
    const row = comparison.getByRole("row", {name: /^按需加载/});
    await expect(row.getByRole("cell").nth(0)).toHaveText(`${score.arms.candidate.verdict_correct}/${score.matched_pairs}`);
    await expect(row.getByRole("cell").nth(1)).toHaveText(`${score.arms.candidate.correct}/${score.matched_pairs}`);
    if (split === "test") {
      await comparison.getByText("查看按需组的 2 次提交偏差").click();
      await expect(comparison).toContainText("median-red · 第 2 次");
      await expect(comparison.locator("code").last()).toContainText("missing_proof");
      await comparison.getByText("查看按需组的 2 次提交偏差").click();
      await comparison.screenshot({path: testInfo.outputPath("skill-loading-comparison.png")});
    }
  }
  const jsonUrl = await comparison.getByRole("link", {name: "下载逐例 JSON"}).getAttribute("href");
  const payload = await (await page.request.get(jsonUrl!)).json();
  expect(payload.observations.length).toBe(42);
  expect(payload.common_fingerprint).toBe(report.common_fingerprint);
  await page.getByRole("button", {name: "切换项目"}).click();
  await panel.getByText("Skill 加载策略对照（参考试验）").click();
  await expect(panel).toContainText("尚无此 Skill 的记录");
  await expect(panel).not.toContainText("project-assigned-model");
});

test("project decision evidence is scoped and offers replayable round results", async ({page}, testInfo)=>{
  const frozen=JSON.parse(await readFile(new URL("../src/data/skill-policy-round2.json",import.meta.url),"utf-8"));
  let reads=0;
  await page.route("**/api/projects/*/skill-decisions",route=>{
    const first=route.request().url().includes("/first/");
    return route.fulfill({json:{rows:first?[{name:frozen.verify.skill,digest:frozen.verify.skill_digest,role:"verify",output_profile_id:"task-verify",provider:"codex",mode:"required",tasks:2,dispatches:3,
      configured_model:"m",observed_reads:1,materialized:3,reviewed_dispatches:0,confirmed_false_releases:null,
      evidence:{task_id:"project-one",attempt_id:"a-1",dispatch_id:"d-1"}}]:[]}});
  });
  page.on("request", req=>{if(req.url().endsWith("skill-policy-round2.json")) reads++;});
  await page.goto("/tests/task-inputs.html?decisions");
  const panel=page.getByRole("region",{name:"项目 Skill 决策表"});
  await expect(panel).toContainText("2 / 3");
  await expect(panel).toContainText("未知 / 0");
  expect(reads).toBe(0);
  await panel.getByText("核对策略依据").click();
  await expect(panel).toContainText("同版 Skill 的参考决定 · 保留必读");
  await panel.getByText("8×8 与 Loshu FMS 构建复盘").click();
  const fieldLink = panel.getByRole("link", {name:"下载跨项目评估明细（CSV）"});
  const evidence = await page.request.get((await fieldLink.getAttribute("href"))!);
  expect(evidence.ok()).toBe(true);
  const archive = await evidence.text();
  expect(archive).toContain("historic_read_environments");
  expect(archive).toContain("ls-v1,dev,incremental-delivery,on_demand");
  expect(archive).toContain("unattended-20261121T132814Z,planner,zf-plan-task-map-contract,on_demand");
  await panel.screenshot({path:testInfo.outputPath("field-audit.png")});
  await panel.getByText("第二轮策略决定与依据").click();
  const round=panel.getByRole("region",{name:"第二轮评估"});
  await expect(round).toContainText("短索引读取义务已核对");
  await expect(round).toContainText("19.92%");
  await round.getByText(/两项方法的组合试验/).click();
  await expect(round).toContainText("组合增益待证");
  await round.getByText("静态兼容性与评分器校准").click();
  await expect(round).toContainText("zf-plan-task-map-contract");
  await expect(round).toContainText("8/8");
  const report=await (await page.request.get((await round.getByRole("link").getAttribute("href"))!)).json();
  expect(report.planner.observations).toHaveLength(16);
  await round.screenshot({path:testInfo.outputPath("round2.png")});
  await page.getByRole("button",{name:"切换项目"}).click();
  await expect(panel).toContainText("该项目尚无已评分的 Skill 派发");
  await expect(panel).not.toContainText("project-one");
});

test("a rejected attempt exposes coverage beside its perfect known-item rate before expansion", async ({ page }) => {
  await installUiFixture(page);
  await page.route("**/tasks/*/skill-evaluations?*", route => route.fulfill({ json: { cards: [{
    ...firstRevision, task_outcome: "rejected",
    score: { percent: 100, passed: 3, denominator: 3, unknown: 2, not_applicable: 0, coverage: 0.6 },
  }] } }));
  await page.goto("/?page=task&project=ui-review&task=SKILL-SUMMARY");
  await page.getByText("任务 Skill 评估", { exact: true }).click();
  const summary = page.getByTestId("task-skill-evaluations").locator("summary").filter({ hasText: "a-1" });
  await expect(summary).toBeVisible();
  await expect(summary).toContainText("执行结果 rejected");
  await expect(summary).toContainText("已判定项通过率 100% · 3/3");
  await expect(summary).toContainText("覆盖率 60% · 未知 2");
  await expect(summary).toContainText("关键项待证");
});

test("empty evaluations distinguish dispatch evidence without implying a score", async ({ page }, testInfo) => {
  let observed = "fanout";
  await page.route("**/api/projects/*/tasks/same-task/skill-evaluations?*", route =>
    route.fulfill({ json: { cards: [], observed_dispatch: observed } }));
  await page.goto("/tests/task-inputs.html?evaluations");
  const panel = page.getByTestId("task-skill-evaluations");
  await expect(panel.getByRole("status")).toContainText("并行派工");
  await expect(panel).not.toContainText("0%");
  await panel.screenshot({ path: testInfo.outputPath("fanout.png") });
  observed = "task-verify";
  await panel.getByRole("button", { name: "刷新评估" }).click();
  await expect(panel.getByRole("status")).toContainText("已派发 Task Verify");
  await expect(panel).not.toContainText("并行派工");
  await panel.screenshot({ path: testInfo.outputPath("dispatched.png") });
  observed = "";
  await page.getByRole("button", { name: "切换项目" }).click();
  await expect(panel.getByRole("status")).toContainText("尚无已发布的评分卡");
  await expect(panel).not.toContainText("已派发 Task Verify");
});
