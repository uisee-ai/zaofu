import { test, expect as baseExpect } from "@playwright/test";

const expect = baseExpect.configure({ timeout: 15000 });

async function openReview(page: import("@playwright/test").Page, request: import("@playwright/test").APIRequestContext) {
  const project = (await (await request.get("/api/snapshot")).json()).project.project_id;
  await page.goto(`/?project=${project}&page=inbox&plan=evt-preview-review`);
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await dialog.getByRole("button", { name: "审批概览", exact: true }).click();
  return dialog;
}

test("legacy overview renders bound goals and PAS without inventing a synopsis", async ({ page, request }) => {
  const project = (await (await request.get("/api/snapshot")).json()).project.project_id;
  await page.goto(`/?project=${project}&page=inbox&plan=evt-preview-review-legacy`);
  const dialog = page.getByRole("dialog", { name: "Plan preview" });
  await dialog.getByRole("button", { name: "审批概览", exact: true }).click();
  await expect(dialog.getByRole("region", { name: "已绑定交付目标" })).toContainText("库存一致");
  await expect(dialog.getByRole("region", { name: "已绑定产品验收旅程" })).toContainText("重复请求不重复结算且刷新保持库存");
  await expect(dialog.getByText("作者未提供独立业务摘要；以下列出同版任务，详细范围请核对完整原文。")).toBeVisible();
  await expect(dialog.getByRole("region", { name: "按任务审阅" }).getByRole("button", { name: "修正库存" })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("bound-overview.png"), fullPage: true });
  await dialog.getByRole("region", { name: "按任务审阅" }).getByRole("button", { name: "修正库存" }).click();
  await expect(dialog.getByRole("combobox", { name: "审阅模块" })).toHaveValue("T-STOCK");
});

test("direct decision view loads the bound decision register without opening context first", async ({ page, request }) => {
  // Exercise an unlocked view without forwarding any action to the read-only fixture.
  await page.route("**/api/web-session", route => route.fulfill({ json: {
    mode: "local_trusted", unlocked: true, actions_enabled: true,
  } }));
  await page.route("**/actions/*", route => route.abort());
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "待决事项", exact: true }).click();
  await expect(dialog.getByText("待决定 1 · 已授权待落实 1 · 明确阻塞 0", { exact: true })).toBeVisible();
  await dialog.locator("summary").filter({ hasText: "确认库存来源" }).click();
  await expect(dialog.getByText("关闭条件：确认唯一真源")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Approve", exact: true })).toBeEnabled();
});

test("bound review layers expose decisions, module rules and concrete acceptance without writes", async ({ page, request }) => {
  const mutations: string[] = [];
  // Inbox read receipts are separate; the product reader must not mutate business state.
  page.on("request", req => { if (req.method() !== "GET" && req.url().includes("/api/") && !req.url().endsWith("/actions/inbox-item-read")) mutations.push(req.url()); });
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "Engineering context", exact: true }).click();
  await expect(dialog.getByText("未覆盖: REQ-MISSING", { exact: true })).toBeVisible();
  await expect(dialog.getByText("来源条款 3，覆盖账本包含 2；映射存在不代表验收通过。", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Engineering context", exact: true }).click();
  await expect(dialog.getByText("2 个任务 · 2 个验收项 · 2 个页面 · 1 类表单")).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "产品目标" })).toBeVisible();
  await expect(dialog.getByText("待决定 1 · 已授权待落实 1 · 明确阻塞 0", { exact: true })).toBeVisible();
  await dialog.locator("summary").filter({ hasText: "确认库存来源" }).click();
  await expect(dialog.getByText("关闭条件：确认唯一真源")).toBeVisible();
  await dialog.getByRole("button", { name: "模块规格", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "使用者与字段" })).toBeVisible();
  await expect(dialog.getByText("A01 库存；F01 修正", { exact: true })).toBeVisible();
  await dialog.getByRole("combobox", { name: "审阅模块" }).selectOption("T-LEGACY");
  await expect(dialog.getByRole("heading", { name: "读取规格" })).toBeVisible();
  await expect(dialog.getByText("只能查看授权范围，拒绝越权查询。")).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "使用者与字段" })).toHaveCount(0);
  await expect(dialog.getByText("A02 查询", { exact: true })).toBeVisible();
  await page.reload();
  await expect(dialog.getByRole("heading", { name: "读取规格" })).toBeVisible();
  await dialog.getByRole("combobox", { name: "审阅模块" }).selectOption("T-STOCK");
  await expect(dialog.getByRole("heading", { name: "使用者与字段" })).toBeVisible();
  await dialog.getByRole("button", { name: "验收场景", exact: true }).click();
  await expect(dialog.getByText("库存8，重试后仍为8", { exact: true })).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "SC-STOCK 差额修正和重试" })).toBeVisible();
  await expect(dialog.getByRole("heading", { name: "E01 · 正式重试检查" })).toBeVisible();
  await dialog.getByRole("combobox", { name: "审阅模块" }).selectOption("T-LEGACY");
  await expect(dialog.getByRole("status")).toContainText("尚未映射逐条 Given");
  await expect(dialog.getByText("受权读取", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(dialog.getByRole("combobox", { name: "审阅模块" })).toBeVisible();
  const pane = dialog.getByRole("region", { name: "计划审阅内容" });
  expect(await pane.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await dialog.getByRole("button", { name: "完整原文", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "完整规划示例" })).toBeVisible();
  expect(mutations).toEqual([]);
});

test("mobile product navigation keeps design status and searchable source chapters readable", async ({ page, request }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "页面与设计", exact: true }).click();
  await dialog.getByLabel("查找页面或表单", { exact: true }).fill("A01");
  await expect(dialog.getByRole("heading", { name: "A01 · 库存" })).toBeVisible();
  await expect(dialog.getByText("设计：待设计 · 实现：待实现 · 视觉验收：待视觉验收", { exact: true })).toBeVisible();
  await expect(dialog.getByText("参考素材：01、02", { exact: false })).toBeVisible();
  await dialog.getByRole("button", { name: "来源原文", exact: true }).click();
  await dialog.locator("summary").filter({ hasText: "章节索引" }).click();
  await dialog.getByLabel("搜索正文", { exact: true }).fill("重复扣减");
  await dialog.getByRole("button", { name: "搜索章节", exact: true }).click();
  await expect(dialog.getByText("1 个匹配章节 · 当前仅加载所选章节", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "库存规则", exact: true }).click();
  await expect(page).toHaveURL(/anchor=stock/);
  await expect(dialog.getByRole("heading", { name: "库存规则" })).toBeVisible();
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});

test("coverage links to bound sources, filters gaps and compares a historical version", async ({ page, request }) => {
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "覆盖审查", exact: true }).click();
  await expect(dialog.getByText("3 条来源记录 · 1 条未分配 · 1 条待决定 · 1 条需核对引用", { exact: true })).toBeVisible();
  await dialog.getByLabel("覆盖状态", { exact: true }).selectOption("unmapped");
  await expect(dialog.locator(".plan-trace-list > details")).toHaveCount(1);
  await expect(dialog.locator(".plan-trace-list")).toContainText("REQ-MISSING");
  await dialog.getByLabel("覆盖状态", { exact: true }).selectOption("pending");
  await expect(dialog.locator(".plan-trace-list")).toContainText("REQ-NOTIFY");
  await dialog.getByLabel("覆盖状态", { exact: true }).selectOption("all");
  const stock = dialog.locator(".plan-trace-list > details").filter({ hasText: "REQ-STOCK" });
  await stock.locator("summary").first().click();
  await expect(stock.getByText("test stock", { exact: true })).toBeVisible();
  await stock.locator("summary").filter({ hasText: "来源条款" }).click();
  await stock.getByRole("link", { name: "artifacts/source.md#stock" }).click();
  await expect(dialog.getByRole("heading", { name: "库存规则" })).toBeVisible();
  await expect(page).toHaveURL(/anchor=stock/);
  await page.reload();
  await expect(dialog.getByRole("heading", { name: "库存规则" })).toBeVisible();
  await dialog.getByRole("button", { name: "覆盖审查", exact: true }).click();
  await dialog.locator("summary").filter({ hasText: "比较 Plan 版本" }).click();
  await dialog.getByLabel("对比 Plan ID", { exact: true }).fill("evt-preview-review-old");
  await dialog.getByRole("button", { name: "比较版本", exact: true }).click();
  await expect(dialog.getByText("evt-preview-review-old → evt-preview-review：3 条变化", { exact: true })).toBeVisible();
  await dialog.locator("summary").filter({ hasText: "修改 · REQ-STOCK" }).click();
  await expect(dialog.getByText("原文：旧版库存说明", { exact: true })).toBeVisible();
  await dialog.getByLabel("对比 Plan ID", { exact: true }).fill("evt-preview-digest");
  await dialog.getByRole("button", { name: "比较版本", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("无法确认两个 Plan 属于同一需求或流程");
  await expect(dialog.getByText("原文：旧版库存说明", { exact: true })).toHaveCount(0);
});

test("large coverage is bounded and a search can reach its final source", async ({ page, request }) => {
  await page.route("**/plans/evt-preview-review/artifacts/source_index", route => route.fulfill({ json: {
    rows: Array.from({ length: 2500 }, (_, i) => ({ source_id: `S${i}`, statement: `来源条款 ${i}` })),
  } }));
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "覆盖审查", exact: true }).click();
  await expect(dialog.locator(".plan-trace-list > details")).toHaveCount(25);
  await dialog.getByLabel("搜索条款、任务或验收项", { exact: true }).fill("S2499");
  await expect(dialog.locator(".plan-trace-list > details")).toHaveCount(1);
  await expect(dialog.locator(".plan-trace-list")).toContainText("来源条款 2499");
  await dialog.locator("summary").filter({ hasText: "比较 Plan 版本" }).click();
  await page.route("**/plans/evt-preview-review-old/artifacts/source_index", route => route.fulfill({ json: {} }));
  await dialog.getByLabel("对比 Plan ID", { exact: true }).fill("evt-preview-review-old");
  await dialog.getByRole("button", { name: "比较版本", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("source_index：来源/覆盖列表缺失");
});

test("an unreadable bound port stays explicit and the original Plan remains readable", async ({ page, request }) => {
  await page.route("**/plans/evt-preview-review/artifacts/execution_spec", route => route.fulfill({ status: 409, body: "digest mismatch" }));
  const dialog = await openReview(page, request);
  await expect(dialog.getByRole("alert")).toContainText("execution_spec：HTTP 409");
  await dialog.getByRole("button", { name: "模块规格", exact: true }).click();
  await expect(dialog.getByRole("status")).toContainText("本版未细化独立模块规格");
  await dialog.getByRole("button", { name: "完整原文", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "完整规划示例" })).toBeVisible();
});

test("late artifact fetch cannot contaminate the next Plan", async ({ page, request }) => {
  let release!: () => void;
  const delay = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/plans/evt-preview-review/artifacts/execution_spec", async route => {
    const response = await route.fetch();
    await delay;
    await route.fulfill({ response }).catch(() => {});
  });
  const dialog = await openReview(page, request);
  await expect(dialog.getByText("正在读取同版规格…")).toBeVisible();
  await dialog.getByRole("button", { name: "Close preview" }).click();
  const next = page.getByTestId("inbox-queue-item").filter({ hasText: "evt-preview-digest" });
  await next.click();
  await page.locator(".inbox-reading-pane").getByRole("button", { name: "Preview", exact: true }).click();
  release();
  await expect(dialog.getByText("机械检查摘要。", { exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "模块规格", exact: true }).click();
  await expect(dialog.getByText("修正库存", { exact: true })).toHaveCount(0);
  await expect(dialog.getByRole("status").filter({ hasText: "未取得同版任务明细" })).toBeVisible();
});

test("task input review uses bound preview declarations without granting approval", async ({ page, request }) => {
  const mutations: string[] = [];
  page.on("request", req => { if (req.method() !== "GET" && req.url().includes("/api/") && !req.url().endsWith("/actions/inbox-item-read")) mutations.push(req.url()); });
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "任务输入", exact: true }).click();
  const panel = dialog.getByRole("region", { name: "任务输入审查" });
  await expect(panel).toContainText("2 个匹配任务");
  await expect(panel).toContainText("任务输入未绑定");
  await expect(panel).toContainText("引用齐全不代表语义完整或验收通过");
  await panel.getByLabel("精确任务 ID").fill("T-STOCK");
  await panel.getByRole("button", { name: "查看任务输入" }).click();
  await expect(panel).toContainText("1 个匹配任务");
  await expect(panel.getByRole("heading", { name: /T-LEGACY/ })).toHaveCount(0);
  await panel.locator("summary", { hasText: "候选整体验证" }).click();
  await expect(panel).toContainText("保持该角色既有必读政策");
  await panel.locator("summary", { hasText: "来源去向" }).click();
  await expect(panel).toContainText("REQ-MISSING");
  await dialog.getByRole("button", { name: "完整原文", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "完整规划示例" })).toBeVisible();
  expect(mutations).toEqual([]);
});

test("late input review response cannot contaminate another Plan", async ({ page, request }) => {
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/plans/evt-preview-review/input-review?*", async route => {
    const response = await route.fetch();
    await delayed;
    await route.fulfill({ response }).catch(() => {});
  });
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "任务输入", exact: true }).click();
  await expect(dialog.getByText("正在读取本版输入声明…")).toBeVisible();
  await dialog.getByRole("button", { name: "Close preview" }).click();
  await page.getByTestId("inbox-queue-item").filter({ hasText: "evt-preview-digest" }).click();
  await page.locator(".inbox-reading-pane").getByRole("button", { name: "Preview", exact: true }).click();
  await dialog.getByRole("button", { name: "任务输入", exact: true }).click();
  release();
  const panel = dialog.getByRole("region", { name: "任务输入审查" });
  await expect(panel).toContainText("输入审查不可用");
  await expect(panel.getByRole("heading", { name: /T-STOCK/ })).toHaveCount(0);
  await expect(panel).toContainText("请查看同版原始工件");
});

test("task-scoped trace centralizes source and evidence and can return to all sources", async ({ page, request }) => {
  const dialog = await openReview(page, request);
  await dialog.getByRole('button', { name: '模块规格', exact: true }).click();
  await dialog.getByRole('combobox', { name: '审阅模块' }).selectOption('T-STOCK');
  await dialog.getByRole('button', { name: '查看本任务来源、验收与证据', exact: true }).click();
  await expect(dialog.getByText('当前任务：T-STOCK', { exact: false })).toBeVisible();
  await expect(dialog.locator('.plan-trace-list > details')).toHaveCount(1);
  const row = dialog.locator('.plan-trace-list > details');
  await row.locator('summary').first().click();
  await expect(row.getByText('test stock', { exact: true })).toBeVisible();
  await dialog.getByRole('button', { name: '查看全部来源', exact: true }).click();
  await expect(dialog.locator('.plan-trace-list > details')).toHaveCount(3);
});


test("version comparison reads both evidence matrices and rejects asymmetric availability", async ({ page, request }) => {
  await page.route("**/plans/evt-preview-review-old/artifacts/source_index", async route => {
    const response = await route.fetch({ url: route.request().url().replace('evt-preview-review-old', 'evt-preview-review') });
    await route.fulfill({ response });
  });
  await page.route("**/plans/evt-preview-review-old/artifacts/coverage_ledger", async route => {
    const response = await route.fetch({ url: route.request().url().replace('evt-preview-review-old', 'evt-preview-review') });
    await route.fulfill({ response });
  });
  await page.route("**/artifacts/acceptance_matrix", async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.acceptance[0].evidence_paths = [route.request().url().includes('review-old') ? 'evidence/old.json' : 'evidence/current.json'];
    await route.fulfill({ json: body });
  });
  const dialog = await openReview(page, request);
  await dialog.getByRole('button', { name: '覆盖审查', exact: true }).click();
  await dialog.locator('summary').filter({ hasText: '比较 Plan 版本' }).click();
  await dialog.getByLabel('对比 Plan ID', { exact: true }).fill('evt-preview-review-old');
  await dialog.getByRole('button', { name: '比较版本', exact: true }).click();
  await expect(dialog.getByText('evt-preview-review-old → evt-preview-review：1 条变化', { exact: true })).toBeVisible();
  const change = dialog.locator('details').filter({ has: page.locator('summary', { hasText: '修改 · REQ-STOCK' }) }).last();
  await change.locator('summary').first().click();
  await expect(change).toContainText('证据位置：evidence/old.json → evidence/current.json');
  await expect(change.getByRole('button', { name: 'T-STOCK', exact: true })).toBeVisible();
  await page.route('**/plans/evt-preview-review-old/preview', async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.artifacts = body.artifacts.filter((p: { name: string }) => p.name !== 'acceptance_matrix');
    await route.fulfill({ json: body });
  });
  await dialog.getByRole('button', { name: '比较版本', exact: true }).click();
  await expect(dialog.getByRole('alert')).toContainText('两版 acceptance_matrix 未同时读取');
  await expect(dialog.getByText('证据位置：evidence/old.json → evidence/current.json', { exact: true })).toHaveCount(0);
});

// A recorded Channel output exercises the field vocabulary actually used by providers.
import realDecisions from "./fixtures/spec206-real-decisions.json" with { type: "json" };
test("real decision records retain IDs, unknown statuses, deadlines and sources", async ({ page, request }) => {
  await page.route("**/plans/evt-preview-review/preview", async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.decision_review = { ...body.decision_review, available: true, items: realDecisions.items };
    await route.fulfill({ response, json: body });
  });
  const dialog = await openReview(page, request);
  const card = dialog.locator(".plan-review-card").filter({ hasText: "DL-05 · pending_approval" });
  await card.locator("summary").first().click();
  await expect(card).toContainText("创建/派发 CLI-001 之前");
  await expect(card).toContainText(realDecisions.items[4].closure_evidence);
  await card.locator("summary").filter({ hasText: "来源条款" }).click();
  await expect(card).toContainText(realDecisions.items[4].source_ref);
  await expect(dialog).toContainText("DL-01 · decided_source");
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(card).toBeVisible();
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});


test("review entry exposes task order, authored changes and decision explanations", async ({ page, request }) => {
  await page.route("**/plans/evt-preview-review/preview", async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.markdown += "\n## 本次变更\nMODIFIED：调整共享失败提示。\n\nPRESERVED：拒绝后库存不变。\n";
    body.decision_review.items = [{ id: "D-ENV", status: "pending_validation", blocking: false, question: "环境验证", owner: "dev", latest_use_point: "实施时", closure_evidence: "实际命令收据" }];
    await route.fulfill({ json: body });
  });
  const dialog = await openReview(page, request);
  await expect(dialog.getByRole("heading", { name: "交付顺序与完成条件" })).toBeVisible();
  await expect(dialog.getByText("待验证 1 · 明确阻塞 0", { exact: true })).toBeVisible();
  const decision = dialog.locator("details").filter({ has: page.locator("summary", { hasText: "D-ENV" }) }).last();
  await decision.locator("summary").first().click();
  await expect(decision).toContainText("状态说明：待验证");
  await expect(decision).toContainText("最迟确认：实施时");
  await dialog.getByRole("button", { name: "变更审阅", exact: true }).click();
  await expect(dialog.getByText("PRESERVED：拒绝后库存不变。", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  const pane = dialog.getByRole("region", { name: "计划审阅内容" });
  expect(await pane.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});


for (const heading of ["Decision Register", "决策、覆盖与交付清单"]) {
test(`empty structured register preserves ${heading}`, async ({ page, request }) => {
  const writes: string[] = [];
  page.on("request", req => { if (req.method() !== "GET" && req.url().includes("/api/") && !req.url().endsWith("/actions/inbox-item-read")) writes.push(req.url()); });
  await page.route("**/plans/evt-preview-review/preview", async route => {
    const response = await route.fetch();
    const body = await response.json();
    body.markdown += `\n## ${heading}\n| ID | status | question |\n| --- | --- | --- |\n| D-PROSE | pending_validation | 实施前验证环境 |\n`;
    body.decision_review = { ...body.decision_review, available: true, items: [] };
    await route.fulfill({ json: body });
  });
  const dialog = await openReview(page, request);
  await dialog.getByRole("button", { name: "核对同版决定原文", exact: true }).click();
  await expect(dialog.getByText("共 0 条登记。", { exact: false })).toBeVisible();
  await expect(dialog.getByRole("cell", { name: "D-PROSE", exact: true })).toBeVisible();
  await expect(dialog.getByRole("cell", { name: "pending_validation", exact: true })).toBeVisible();
  await expect(dialog.getByText("以下保留正文中的决定", { exact: false })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  const pane = dialog.getByRole("region", { name: "计划审阅内容" });
  expect(await pane.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  expect(writes).toEqual([]);
});
}

test("approval overview shows the bound candidate command order without inferring legacy order", async ({ page, request }, info) => {
  const expected = [{ id: "test-command", command: "python3 -m unittest discover -s tests -v" },
    { id: "screen", command: "node qa/screen.cjs" }];
  await page.route("**/plans/evt-preview-review/preview**", async route => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), command_order: expected } });
  });
  const dialog = await openReview(page, request);
  const sequence = dialog.getByRole("region", { name: "候选版本验证顺序" });
  await expect(sequence.getByRole("listitem")).toHaveCount(2, { timeout: 4500 });
  await expect(sequence.locator("code")).toHaveText(expected.map(row => row.command));
  await expect(sequence.getByRole("listitem").first()).toContainText("test-command");
  await expect(sequence.getByRole("listitem").last()).toContainText("screen");
  await sequence.scrollIntoViewIfNeeded();
  await page.screenshot({ path: info.outputPath("ordered-plan.png") });
  await page.unroute("**/plans/evt-preview-review/preview**");
  await page.reload();
  await dialog.getByRole("button", { name: "审批概览", exact: true }).click();
  await expect(sequence).toContainText("如需固定顺序");
  await expect(sequence.getByRole("listitem")).toHaveCount(0);
});
