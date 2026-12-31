import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "zh-CN", viewport: { width: 1440, height: 960 } });

async function setup(page: Page, mode = "controller_session") {
  const fixture = await installUiFixture(page);
  const state = {
    step: 1, show_welcome: true, mixed_enabled: false, mixed_available: true,
    private_project_root: "/workspace", primary_backend: "codex",
    cloud_start: { ready: true, assistant: "codex", reviewed_files: true },
    backends: [{ id: "claude-code", detected: true, path: "/usr/bin/claude" },
      { id: "codex", detected: true, path: "/usr/bin/codex" }],
    preflight: [{ name: "tmux", ok: true, detail: "" }, { name: "Codex sandbox", ok: false, optional: true, detail: "" }],
  };
  const inputs: Array<Record<string, unknown>> = [];
  await page.route("**/api/web-session", r => r.fulfill({ json: { mode, actions_enabled: true } }));
  await page.route("**/api/workspace/onboarding", r => {
    if (r.request().method() === "GET") return r.fulfill({ json: state });
    const payload = r.request().postDataJSON();
    if (payload.action === "step") Object.assign(state, payload);
    else state.show_welcome = false;
    return r.fulfill({ json: { ok: true } });
  });
  await page.route("**/api/workspace/projects", r => inputs.length ? r.fallback() : r.fulfill({ json: { items: [], active_project_id: "" } }));
  await page.route("**/api/workspace/projects/validate-path", r => {
    const { root } = r.request().postDataJSON();
    return r.fulfill({ json: { root_resolved: root, root_exists: root.endsWith("/old"), admission: { action: "initialize_project" } } });
  });
  await page.route("**/api/workspace/projects/init", r => {
    inputs.push(r.request().postDataJSON());
    return r.fulfill({ status: 201, json: { ok: true, project: { project_id: "ui-review" } } });
  });
  await page.route("**/main-bot/overview*", r => r.fulfill({ json: {
    project_id: "ui-review", default_thread_id: "kanban:ui-review", conversation_id: "kanban-agent:ui-review",
    threads: [], counts: {}, child_activities: [], git_hooks: {},
  } }));
  return { state, inputs, ...fixture };
}

for (const mode of ["local_account", "local_trusted"]) {
  test(mode + " keeps the Codex choice even with a cloud hint", async ({ page }, info) => {
    const { state } = await setup(page, mode);
    state.primary_backend = "claude-code";
    await page.goto("/?page=chat");
    await expect(page.getByTestId("cloud-start")).toHaveCount(0);
    await page.getByTestId("welcome-assistant").selectOption("codex");
    if (mode === "local_account") await page.screenshot({ path: info.outputPath("12-local.png") });
    await page.getByTestId("welcome-continue").click();
    await expect.poll(() => state.primary_backend).toBe("codex");
  });
}

test("failed required cloud check explains the problem and can be retried", async ({ page }, info) => {
  const { state } = await setup(page);
  state.preflight[0].ok = false;
  await page.goto("/?page=chat");
  const problem = page.getByTestId("cloud-check-failed");
  await expect(problem).toContainText("tmux");
  await expect(page.getByTestId("welcome-wizard")).toHaveCount(0);
  await expect(page.getByTestId("cloud-start")).toHaveCount(0);
  await page.screenshot({ path: info.outputPath("13-check.png") });
  state.preflight[0].ok = true;
  await problem.getByRole("button").click();
  await expect(page.getByTestId("cloud-start")).toBeVisible();
});

test("new cloud project opens chat with an unsent draft", async ({ page }, info) => {
  const { inputs, writes, errors } = await setup(page);
  await page.goto("/");
  const panel = page.getByTestId("cloud-start");
  await expect(panel).toContainText("Codex");
  await expect(page.getByTestId("welcome-wizard")).toHaveCount(0);
  await panel.locator("input").fill("old");
  const create = panel.locator("button[type=submit]");
  await create.click();
  await expect(panel.getByRole("alert")).toBeVisible();
  await page.screenshot({ path: info.outputPath("09-conflict.png") });
  expect(inputs).toHaveLength(0);
  const draft = "制作一款跳跳鸭小游戏";
  await panel.locator("input").fill("duck-hop");
  await panel.locator("textarea").fill(draft);
  await page.screenshot({ path: info.outputPath("08-start.png") });
  await page.setViewportSize({width:390,height:844});
  expect(await panel.evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({ path: info.outputPath("10-start-mobile.png") });
  await page.setViewportSize({width:1440,height:960});
  await create.click();
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue(draft);
  expect(inputs).toEqual([{ root: "/workspace/duck-hop", name: "duck-hop", backend: "codex",
    create_only: true, workspace: "default", mixed_enabled: false }]);
  expect(JSON.stringify(writes)).not.toContain(draft);
  expect(errors).toEqual([]);
  await page.screenshot({ path: info.outputPath("11-chat.png") });
});

test("files and reviewed diff preview exact HTML inside an isolated frame", async ({ page }, info) => {
  const { inputs, errors } = await setup(page);
  inputs.push({});
  let content = '<!doctype html><style>body{background:#e1f6fb;display:grid;place-content:center;height:90vh;color:#13456a;font:24px sans-serif}</style><h1>跳跳鸭</h1><button>开始</button><script>document.querySelector("button").onclick=e=>e.target.textContent="已开始"</script>';
  const blob = createHash("sha1").update("blob "+Buffer.byteLength(content)+"\0"+content).digest("hex");
  await page.route("**/main-bot/files?*", r => r.fulfill({json:{items:[{path:"index.html",size:350,kind:"file"}]}}));
  await page.route("**/main-bot/file?*", r => r.fulfill({json:{path:"index.html",content,truncated:false}}));
  let previews = 0;
  await page.route("**/main-bot/html-preview", r => {
    previews++;
    return r.fulfill({json:{ok:true,csp:"default-src 'none'",html:r.request().postDataJSON().html}});
  });
  await page.route("**/main-bot/threads/*/review?*", r => r.fulfill({json:{
    checkout_id:"primary",checkpoint_id:"",head:"1234567",workspace_tree:"abcdef0",
    base_tree:"1234567", target_tree:"abcdef0", tests:[], checks:[], rows:[], turns:[], branch:"main",
    files:[{path:"index.html", additions:1,deletions:0,preview_blob:blob}], additions:1, deletions:0, file_count:1,
  }}));
  await page.goto("/?project=ui-review&page=chat");
  await page.getByRole("button", { name: "打开上下文面板" }).click();
  const button = page.getByTestId("mb-project-preview").filter({visible:true}).first();
  for (const tab of ["files","diff"]) {
    await page.getByTestId("mb-surface-tab-"+tab).click();
    await expect(button).toBeVisible();
    if (tab === "diff") await page.screenshot({path:info.outputPath("14-diff.png")});
    await button.click();
    await expect(page.getByTestId("mb-html-preview-iframe")).toHaveAttribute("sandbox","allow-scripts");
    const start = page.getByTestId("mb-file-reader").frameLocator("iframe").getByRole("button");
    await start.click();
    await expect(start).toHaveText("已开始");
    if (tab === "diff") await page.screenshot({path:info.outputPath("15-preview.png")});
    await page.getByRole("button", { name:"关闭 index.html" }).click();
    await expect(page.getByTestId("mb-file-reader")).toHaveCount(0);
    if (tab === "diff") await page.getByTestId("mb-surface-tab-diff").click();
  }
  content += " changed";
  await button.click();
  await expect(page.getByTestId("mb-file-reader").getByRole("alert")).toBeVisible();
  await expect(page.getByTestId("mb-html-preview-iframe")).toHaveCount(0);
  expect(previews).toBe(2);
  expect(errors).toEqual([]);
});
