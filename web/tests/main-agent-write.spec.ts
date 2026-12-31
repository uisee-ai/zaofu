import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 940 }, locale: "zh-CN" });

const digest = (value: string) => createHash("sha256").update(value).digest("hex");
function proposal(path: string, content: string, before?: string) {
  return { path, content, sha256: digest(content), before_sha256: before === undefined ? "new" : digest(before) };
}

async function setup(page: Page, input: Record<string, unknown>, directoryCommand?: string, tool = "project_write") {
  const { errors } = await installUiFixture(page);
  const scope = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review" };
  const answers: Record<string, unknown>[] = [];
  const reads: string[] = [];
  const model = { pending: true, old: "", truncated: false, failed: false, revision: 2 };
  let release!: () => void;
  const wait = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...scope, default_thread_id: "cart", counts: {}, child_activities: [], git_hooks: {},
    threads: [{ thread_id: "cart", title: "Duck", bucket: "needs_you" }],
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const thread_id = new URL(route.request().url()).searchParams.get("thread_id");
    const interactions = !model.pending ? [] : [{
      interaction_id: "write", thread_id, turn_id: "turn", revision: model.revision, request_digest: "bound-input",
      currentness: { thread_id, turn_id: "turn" }, kind: "tool_approval", status: "pending",
      request: { origin: "provider_tool", tool: directoryCommand ? "read_directory" : tool, directory_command: directoryCommand, backend: "codex-headless",
        workspace: "duck-hop", session_allowed: Boolean(directoryCommand), input },
    }];
    return route.fulfill({ json: { ...scope, thread_id, interactions, turns: [], queue: [], threads: [], messages: [], artifacts: [] } });
  });
  await page.route("**/main-bot/file?**", route => {
    const url = new URL(route.request().url());
    const path = url.searchParams.get("path");
    reads.push(url.pathname + ":" + path);
    return route.fulfill({ json: { path, content: model.old, truncated: model.truncated } });
  });
  await page.route("**/webchat/interactions/write/answer", async route => {
    answers.push(route.request().postDataJSON());
    await wait;
    if (model.failed) return route.fulfill({ status: 409, json: { detail: "Approval expired" } });
    model.pending = false;
    return route.fulfill({ json: { ok: true, consumed: true } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const card = page.getByTestId("mb-approval-card-write");
  await expect(card).toBeVisible();
  const allow = card.getByTestId("mb-approve-once-btn");
  const decline = card.getByTestId("mb-decline-btn");
  const words = card.getByTestId("mb-decline-words-input");
  const dialog = page.getByRole("dialog", { name: String(input.path) });
  return { model, reads, answers, errors, card, allow, decline, words, dialog, release };
}

test("new HTML is inert, legible and approved once with the original request binding", async ({ page }) => {
  const input = proposal("index.html", "<title>荷塘快递</title>\n<img src='/trap'>\n<script>alert(1)</script>\n");
  let loaded = false;
  await page.route("**/trap", route => { loaded = true; return route.abort(); });
  const { card, dialog, answers, errors, reads, allow, decline, words, release } = await setup(page, input);
  await expect(card).toContainText("允许主助手创建网页吗");
  await expect(card).toContainText("单次有效");
  await expect(card).toContainText("荷塘快递");
  await expect(card).toContainText("3 行");
  await expect(card).toContainText("duck-hop");
  await expect(card).toContainText("index.html");
  await expect(card).toContainText("不会运行代码");
  await expect(card).toContainText("运行其中的脚本");
  await expect(card).not.toContainText("sha256");
  await expect(card.locator("pre")).toHaveCount(0);
  await expect(card.getByTestId("mb-approve-session-btn")).toHaveCount(0);
  await card.getByRole("button", { name: "查看内容" }).click();
  await expect(dialog.locator("pre")).toHaveText(input.content);
  await expect(dialog.locator("script,img,iframe")).toHaveCount(0);
  await dialog.locator("summary").click();
  await expect(dialog).toContainText(input.sha256);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  expect(loaded).toBe(false);
  expect(reads).toEqual([]);
  expect(answers).toEqual([]);
  await allow.click();
  await expect(card.getByRole("status")).toContainText("正在提交批准");
  await expect(card).toContainText("你选择了允许创建");
  await expect(allow).toBeDisabled();
  await expect(decline).toBeDisabled();
  await expect(words).toBeDisabled();
  release();
  await expect(card).toHaveCount(0);
  await expect(page.getByText("已批准本次操作", { exact: true })).toBeVisible();
  expect(answers).toEqual([expect.objectContaining({
    request_digest: "bound-input", revision: 2, currentness: { thread_id: "cart", turn_id: "turn" },
    response: { decision: "allow_once", approved: true, note: "", decline_words: "" },
  })]);
  expect(errors).toEqual([]);
});

test("overwrite review loads the bound original only on demand and Enter declines with instructions", async ({ page }) => {
  const old = "const speed = 1;\nrun();\n";
  const next = "const speed = 2;\nrun();\n";
  const { card, model, reads, dialog, answers, errors, words, release } = await setup(page, proposal("src/game.js", next, old));
  model.old = old;
  await expect(card).toContainText("全部内容将被替换");
  expect(reads).toEqual([]);
  await card.getByText("对比更改").click();
  await expect(dialog.locator("mark")).toHaveText(["const speed = 1;", "const speed = 2;"]);
  expect(reads).toEqual(["/api/projects/ui-review/main-bot/file:src/game.js"]);
  await dialog.getByText("关闭").click();
  expect(answers).toHaveLength(0);
  await words.fill("请保留原速度");
  await words.press("Enter");
  await expect(card.getByRole("status")).toContainText("正在提交拒绝");
  release();
  await expect(card).toHaveCount(0);
  expect(answers).toHaveLength(1);
  expect(answers[0].response).toEqual({ decision: "decline", approved: false, note: "请保留原速度", decline_words: "请保留原速度" });
  expect(errors).toEqual([]);
});

test("emptying a file is explicit and a stale or partial original never appears as a comparison", async ({ page }) => {
  const { card, dialog, model, answers } = await setup(page, proposal("game.js", "", "original"));
  await expect(card).toContainText("全部清空");
  for (const [old, truncated] of [["other version", false], ["original", true]] as const) {
    model.old = old;
    model.truncated = truncated;
    await card.getByText("对比更改").click();
    await expect(dialog.getByRole("alert")).toContainText("无法确认原文件");
    await expect(dialog.locator("pre")).toHaveCount(1);
    await expect(dialog).not.toContainText(old);
    await dialog.getByText("关闭").click();
  }
  expect(answers).toHaveLength(0);
});

test("mismatching preview cannot be approved and a failed decline keeps the instructions", async ({ page }) => {
  const { card, model, allow, decline, words, release } = await setup(page,
    { ...proposal("game.js", "original"), content: "redacted" });
  await expect(card.getByRole("alert")).toContainText("预览与实际");
  await expect(allow).toBeDisabled();
  model.failed = true;
  await words.fill("重新提交");
  await decline.click();
  release();
  await expect(card).toContainText("Approval expired");
  await expect(decline).toBeEnabled();
  await expect(words).toHaveValue("重新提交");
  await expect(allow).toBeDisabled();
});

test("narrow cards keep both actions in view and wrap long paths", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { card, allow, decline } = await setup(page, proposal("tests/" + "duck".repeat(14) + ".test.js", "run();\n".repeat(250)));
  await expect(card).toContainText("自动化测试文件");
  await expect(allow).toBeInViewport({ ratio: 1 });
  await expect(decline).toBeInViewport({ ratio: 1 });
  expect(await card.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
});

test("unexpected parameters stay visible in the generic approval", async ({ page }) => {
  const { card } = await setup(page, { ...proposal("index.html", "abc"), extra: "unexpected" });
  await expect(card.getByTestId("mb-project-write")).toHaveCount(0);
  await expect(card.locator("pre")).toContainText("unexpected");
});

test("a refreshed request closes the old preview and clears its decline draft", async ({ page }) => {
  const input = proposal("old.html", "<title>旧页面</title>");
  const { card, model, words, dialog, answers } = await setup(page, input);
  await words.fill("仅适用于旧页面");
  await card.getByText("查看内容").click();
  await expect(dialog).toContainText("旧页面");
  Object.assign(input, proposal("new.html", "<title>新页面</title>"));
  model.revision++;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(card).toHaveAttribute("data-recovery-revision", "3");
  await expect(card).toContainText("新页面");
  await expect(words).toHaveValue("");
  await expect(dialog).toHaveCount(0);
  expect(answers).toHaveLength(0);
});

test("English approval keeps a typed decline private until an explicit decision", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "en" })));
  const { card, words, answers, allow } = await setup(page, proposal("demo.test.js", "test();"));
  await expect(card).toContainText("Allow the main agent to add a test file?");
  await expect(allow).toHaveText("Allow creation");
  await words.fill("Keep the assertions");
  await words.dispatchEvent("keydown", { key: "Enter", isComposing: true });
  await expect(allow).toBeEnabled();
  expect(answers).toHaveLength(0);
});

test("directory permission identifies the read-only path and requires session confirmation", async ({ page }) => {
  const { card, answers, release } = await setup(page, { directory: "/tmp/demo-B", access: "read-only" }, "cat name.txt");
  await expect(card.getByTestId("mb-directory-approval")).toContainText("/tmp/demo-B");
  await expect(card).toContainText("cat name.txt");
  await expect(card).toContainText("不能写入");
  await card.getByTestId("mb-session-options").click();
  await expect(card).toContainText("撤销");
  expect(answers).toHaveLength(0);
  await card.getByTestId("mb-approve-session-btn").click();
  await expect.poll(() => answers.length).toBe(1);
  release();
  expect(JSON.stringify(answers[0])).toContain("allow_session");
});

test("a new PRD discloses folder creation before requesting one-time approval", async ({ page }) => {
  const input = proposal("docs/design/requirement.md", "# Product requirement");
  const { card, answers, allow } = await setup(page, input);
  await expect(card).toContainText(input.path);
  await expect(card).toContainText("批准后也会为此文档创建缺失的目录");
  await expect(allow).toBeEnabled();
  expect(answers).toEqual([]);
});

test("local edits show exact changed lines and bind a one-time approval without reading the file", async ({ page }) => {
  const before = "\treturn 1;  \r\n\n";
  const after = "\treturn '<img src=/trap>';";
  const input = { path: "app/server.mjs", start_line: 14, before, after,
    before_sha256: digest("prefix" + before), sha256: digest("prefix" + after) };
  const { card, allow, decline, reads, answers, release } = await setup(page, input, undefined, "project_edit");
  await expect(card.getByTestId("mb-project-edit")).toContainText("仅限所示修改，单次有效");
  await expect(card).toContainText(input.path);
  await expect(card).toContainText("duck-hop");
  await expect(card.locator('[data-side="before"] span')).toHaveText(["14", "15"]);
  await expect(card.locator('[data-side="after"] span')).toHaveText(["14"]);
  expect(await card.locator("code").allTextContents()).toEqual(["\treturn 1;  ", "", after]);
  const whitespace = card.getByRole("checkbox", { name: "显示空白字符" });
  await whitespace.check();
  expect(await card.locator("code").first().textContent()).toBe("→\treturn·1;··");
  await whitespace.uncheck();
  await expect(card.locator("small")).toHaveText(["CRLF", "LF", "文件末尾无换行"]);
  await expect(card.locator("img, script, iframe")).toHaveCount(0);
  await expect(card.getByTestId("mb-session-options")).toHaveCount(0);
  await card.locator("summary").click();
  await expect(card).toContainText(input.before_sha256);
  await expect(card).toContainText(input.sha256);
  expect(reads).toEqual([]);
  expect(answers).toEqual([]);
  await allow.click();
  await expect(allow).toBeDisabled();
  await expect(decline).toBeDisabled();
  release();
  await expect(card).toHaveCount(0);
  expect(answers).toEqual([expect.objectContaining({
    request_digest: "bound-input", revision: 2, currentness: { thread_id: "cart", turn_id: "turn" },
    response: { decision: "allow_once", approved: true, note: "", decline_words: "" },
  })]);
});

test("an ideographic space on an edited line is reviewable and can be made visible", async ({ page }) => {
  const before = "<p>状态\u3000已批准</p>";
  const after = "<p>状态\u3000待审批</p>";
  const input = { path: "public/index.html", start_line: 5, before, after,
    before_sha256: digest(before), sha256: digest(after) };
  const { card, allow, answers, reads } = await setup(page, input, undefined, "project_edit");
  await expect(allow).toBeEnabled();
  expect(await card.locator("code").allTextContents()).toEqual([before, after]);
  const whitespace = card.getByRole("checkbox", { name: "显示空白字符" });
  await whitespace.check();
  expect(await card.locator("code").allTextContents()).toEqual(["<p>状态⟦U+3000⟧已批准</p>", "<p>状态⟦U+3000⟧待审批</p>"]);
  await whitespace.uncheck();
  expect(await card.locator("code").allTextContents()).toEqual([before, after]);
  expect(answers).toEqual([]);
  expect(reads).toEqual([]);
});

test("unknown project_edit input can only be declined", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "en" })));
  const { card, allow, decline, words, answers, release } = await setup(page, {
    path: "app/server.mjs", before_sha256: digest("a"), sha256: digest("b"),
    before: "a", after: "b", start_line: 1, other: "hidden",
  }, undefined, "project_edit");
  await expect(card.getByRole("alert")).toContainText("Cannot verify this change");
  await expect(allow).toBeDisabled();
  await expect(card.getByTestId("mb-session-options")).toHaveCount(0);
  await words.fill("Resubmit");
  await decline.click();
  release();
  await expect(card).toHaveCount(0);
  expect(answers).toEqual([expect.objectContaining({
    response: { decision: "decline", approved: false, note: "Resubmit", decline_words: "Resubmit" },
  })]);
});
