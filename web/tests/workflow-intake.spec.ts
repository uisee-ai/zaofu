import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

const objective = "交付离线教学小游戏。保留原来的游戏入口。";
const questions = [
  "需要明确输入范围。当前没有指定 target_root。是否使用 " + "project/".repeat(10) + "request.json？",
  "如何验收？",
];
const path = "/?project=ui-review&page=workflows&request=intake-1&graph=workflow";

async function setup(page: Page, locked = false, confirm = false) {
  const fixture = await installUiFixture(page, { locked });
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN" })));
  const result = { request_id: "intake-1", revision: 2, selected_flow_family: "PrdFlow", kind: "auto",
    status: "clarifying", open_questions: confirm ? ["Please provide target_root for prd."] : questions, requirement_spec_digest: "version-2" };
  const detail = { result, input_confirmation: confirm ? {
    source: "artifacts/intake/intake-1.json", target: ".", project: "games", digest: "intake-v2",
  } : null, requirement: { revision: 2, objective, open_questions: ["Outdated"] },
    proposal: {}, lifecycle: {}, operation: {}, links: { intake_ref: "request.json" }, artifacts: {} };
  await page.route("**/workflow-requests*", route => route.fulfill({ json: { items: [result] } }));
  await page.route("**/workflow-requests/intake-1", route => route.fulfill({ json: detail }));
  await page.goto(path);
  return { ...fixture, detail };
}

test("empty graph link goes directly to questions and keeps drafts through activity and details", async ({ page }) => {
  const { errors, writes } = await setup(page);
  const editor = page.getByTestId("workflow-clarification");
  const field = editor.getByPlaceholder("输入你的回答…");
  const next = editor.getByTestId("ask-user-submit");
  await expect(page.getByRole("heading", { name: "交付离线教学小游戏" })).toBeVisible();
  await expect(page.getByTestId("workflow-plan-graph")).toHaveCount(0);
  await expect(page.getByTestId("workflow-graph-canvas")).toHaveCount(0);
  await expect(next).toBeDisabled();
  await field.fill("使用项目目录");
  await next.click();
  await field.fill("离线可用");
  await page.getByRole("button", { name: "详情", exact: true }).click();
  await expect(page.locator(".workflow-review-drawer")).toBeVisible();
  await expect(editor).toHaveCount(1);
  await page.getByRole("button", { name: "活动记录" }).click();
  await expect(page.getByTestId("workflow-activity")).toBeVisible();
  await expect(editor).toBeHidden();
  await page.getByRole("button", { name: "回答问题" }).click();
  await expect(field).toHaveValue("离线可用");
  await editor.getByRole("button", { name: "上一步" }).click();
  await expect(field).toHaveValue("使用项目目录");
  await editor.getByText("查看与编辑需求").click();
  await expect(editor.getByLabel("需求目标")).toHaveValue(objective);
  await editor.getByLabel("目标目录").fill("games");
  await next.click();
  expect(writes).toEqual([]);
  await next.click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({
    path: "/api/projects/ui-review/workflow-clarify",
    body: { request_id: "intake-1", expected_revision: 2, expected_requirement_digest: "version-2",
      kind: "prd", target_root: "games", confirm: true, open_questions: [],
      clarification_answers: [{ question: questions[0], answer: "使用项目目录" }, { question: questions[1], answer: "离线可用" }] },
  });
  expect(errors).toEqual([]);
});

test("small screens keep long paths inside the reading column and locked sessions cannot answer", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { writes } = await setup(page, true);
  const panel = page.getByTestId("workflow-clarification");
  await expect(panel.getByPlaceholder("输入你的回答…")).toBeDisabled();
  await expect(panel.getByTestId("ask-user-submit")).toBeDisabled();
  await expect(panel.getByTestId("ask-user-submit")).toBeInViewport();
  expect(await panel.evaluate(el => Math.max(el.scrollWidth - el.clientWidth,
    document.documentElement.scrollWidth - innerWidth))).toBeLessThanOrEqual(1);
  expect(writes).toEqual([]);
});

test("confirm a verified intake and an editable target in a single revision", async ({ page }) => {
  const { writes, errors } = await setup(page, false, true);
  const card = page.getByTestId("workflow-input-confirmation");
  await expect(card).toContainText("artifacts/intake/intake-1.json");
  await expect(card).toContainText("games/");
  await expect(page.getByTestId("ask-user-submit")).toHaveCount(0);
  await card.getByText("改用文字回答").click();
  await expect(page.getByTestId("ask-user-submit")).toBeDisabled();
  await page.getByText("返回确认设置").click();
  await card.getByRole("button", { name: "修改" }).click();
  const field = card.getByLabel("目标目录");
  await field.fill(" ");
  await expect(card.getByTestId("workflow-confirm-inputs")).toBeDisabled();
  await field.fill("games");
  expect(writes).toEqual([]);
  await card.getByTestId("workflow-confirm-inputs").click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({
    path: "/api/projects/ui-review/workflow-clarify",
    body: { confirm_intake_digest: "intake-v2", expected_requirement_digest: "version-2",
      expected_revision: 2, confirm: true, open_questions: [], target_root: "games" },
  });
  expect(writes[0].body).not.toHaveProperty("source_ref");
  expect(errors).toEqual([]);
});

test("source confirmation displays the existing project subdirectory before binding it", async ({ page }) => {
  const { detail, writes } = await setup(page, false, true);
  detail.input_confirmation!.target = "app";
  detail.result.open_questions = ["Confirm the requirements source for prd."];
  await page.reload();
  const card = page.getByTestId("workflow-input-confirmation");
  await expect(card).toContainText("games/app");
  await expect(card).not.toContainText("当前项目根目录");
  expect(writes).toEqual([]);
  await card.getByTestId("workflow-confirm-inputs").click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].body).toMatchObject({ target_root: "app", confirm_intake_digest: "intake-v2" });
});

for (const [policy, label] of [["report_only", "仅生成验证报告"], ["ship_candidate", "验证后人工批准本地合并"]]) {
  test(`follow-up Issue owner selects ${policy} before preview without launching it`, async ({ page }) => {
    const { detail, writes, errors } = await setup(page);
    const question = "How should this follow-up Issue be delivered? Choose report_only or ship_candidate.";
    Object.assign(detail.result, { selected_flow_family: "IssueFlow", open_questions: [question] });
    Object.assign(detail.requirement, { acceptance: ["One\ncriterion"], task_input_binding: {
      task_id: "TASK-ISSUE", issue_delivery_parent: "TASK-PARENT",
    } });
    await page.reload();
    const panel = page.getByTestId("workflow-clarification");
    const submit = panel.getByTestId("ask-user-submit");
    await expect(submit).toBeDisabled();
    await expect(panel.getByRole("heading", { name: "此关联 Issue 验证后应如何交付？" })).toBeVisible();
    await expect(panel.getByPlaceholder("输入你的回答…")).toHaveCount(0);
    await panel.getByText(label, { exact: true }).click();
    expect(writes).toEqual([]);
    await submit.click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0]).toMatchObject({ path: "/api/projects/ui-review/workflow-clarify",
      body: { request_id: "intake-1", expected_revision: 2, expected_requirement_digest: "version-2",
        kind: "issue", confirm: true, open_questions: [], clarification_answers: [{ question, answer: policy }] } });
    expect(writes[0].body).not.toHaveProperty("acceptance");
    expect(errors).toEqual([]);
  });
}
