import { expect, test, type Page } from "@playwright/test";

async function entry(page: Page, mode: "controller_session" | "remote_passcode" | "read_only") {
  const state = {
    show_welcome: true, step: 1, primary_backend: "claude-code", mixed_available: true,
    mixed_enabled: false, private_project_root: "/srv/private",
    backends: [
      { id: "claude-code", detected: true, note: "推荐 · 默认", path: "/usr/bin/claude" },
      { id: "codex", detected: true, path: "/srv/a-long-directory-for-testing-path-wrapping/bin/codex" },
      { id: "dsh", detected: false, label: "DeepSeek Harness", commands: ["dsh"], path: "" },
      { id: "qoder", detected: true, label: "Qoder", path: "/usr/local/bin/qodercli" },
      { id: "antigravity", detected: true, label: "Antigravity CLI", path: "/usr/local/bin/agy" },
    ],
    preflight: [{ name: "tmux", ok: false, detail: "tmux is not available on PATH; it is required to start this workflow" }],
  };
  const writes: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST") writes.push(new URL(request.url()).pathname);
  });
  const session = { mode, actions_enabled: mode === "controller_session" };
  await page.route("**/api/web-session", route => route.fulfill({ json: session }));
  await page.route("**/api/web-session/unlock", route => {
    if (route.request().postDataJSON().passcode !== "test-code") {
      return route.fulfill({ status: 403, json: { ok: false, reason: "missing or invalid web passcode" } });
    }
    session.actions_enabled = true;
    return route.fulfill({ json: { ok: true, session } });
  });
  await page.route("**/api/workspace/projects", route => route.fulfill({ json: { items: [], active_project_id: "" } }));
  await page.route("**/api/workspace/onboarding", route => {
    if (route.request().method() === "GET") return route.fulfill({ json: state });
    const payload = route.request().postDataJSON();
    if (payload.action === "step") Object.assign(state, payload);
    else state.show_welcome = false;
    return route.fulfill({ json: { ok: true } });
  });
  return { state, writes };
}

for (const locale of ["zh-CN", "en-US"]) {
  const zh = locale === "zh-CN";
  test.describe(locale, () => {
    test.use({ locale, viewport: { width: 390, height: 844 } });

    test("review defaults, refresh CLI visibility and preserve an explicit verifier", async ({ page }, info) => {
      const { state, writes } = await entry(page, "controller_session");
      state.show_welcome = false;
      const url = "/?page=settings&settings=providers&setup=providers";
      await page.goto(url);
      const wizard = page.getByTestId("welcome-wizard");
      const primary = wizard.getByTestId("welcome-assistant");
      const verify = wizard.getByTestId("welcome-verify");
      const team = wizard.getByTestId("welcome-mixed-enabled");
      const save = wizard.getByTestId("welcome-finish");
      await expect(primary.locator("option")).toHaveCount(5);
      await primary.selectOption("dsh");
      await expect(team).toBeDisabled();
      await expect(wizard).toContainText("PATH");
      await primary.selectOption("qoder");
      await expect(wizard).toContainText("/usr/local/bin/qodercli");
      await team.check();
      await expect(verify.locator("option[value=qoder]")).toHaveCount(0);
      await verify.selectOption("antigravity");
      const agent = state.backends.find(row => row.id === "antigravity")!;
      agent.detected = false;
      const refresh = wizard.getByRole("button", { name: zh ? "重新检测" : "Check again" });
      await refresh.click();
      await expect(wizard.getByRole("alert")).toBeVisible();
      await expect(save).toBeDisabled();
      agent.detected = true;
      await refresh.click();
      await expect(save).toBeEnabled();
      await expect(verify).toHaveValue("antigravity");
      await expect(wizard.getByRole("alert")).toHaveCount(0);
      expect(writes).toEqual([]);
      await page.screenshot({ path: info.outputPath("review.png") });
      await save.click();
      await expect(wizard).toHaveCount(0);
      expect(state).toMatchObject({ primary_backend: "qoder", mixed_enabled: true, verify_backend: "antigravity" });
      await page.goto(url);
      await expect(primary).toHaveValue("qoder");
      await expect(verify).toHaveValue("antigravity");
      await primary.selectOption("codex");
      await wizard.getByRole("button", { name: zh ? "取消" : "Cancel", exact: true }).click();
      await expect(wizard).toHaveCount(0);
      expect(writes).toEqual(["/api/workspace/onboarding"]);
    });

    test("three-step account setup retries, resumes, and opens an empty workspace", async ({ page }, info) => {
      const { state, writes } = await entry(page, "controller_session");
      const wizard = page.getByTestId("welcome-wizard");
      const next = page.getByTestId("welcome-continue");
      const shot = async (name: string) => {
        await expect(wizard).toBeVisible();
        const box = wizard.locator(":scope > div");
        expect(await box.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
        if (!zh) expect(await wizard.innerText()).not.toMatch(/[\u4e00-\u9fff]/);
        await page.screenshot({ path: info.outputPath(name + ".png") });
      };
      await page.goto("/?page=project");
      await expect(wizard).toContainText(zh ? "设置 ZaoFu · 第 1 步，共 3 步" : "Set up ZaoFu · Step 1 of 3");
      await expect(wizard.getByRole("heading")).toHaveText(zh ? "选择编程助手" : "Choose a coding assistant");
      await expect(page.getByTestId("welcome-rail-access")).toHaveCount(0);
      await page.getByTestId("welcome-assistant").selectOption("codex");
      await page.getByTestId("welcome-mixed-enabled").check();
      await shot("choose");
      await next.press("Enter");
      await expect(next).toBeDisabled();
      await expect(wizard).toContainText(zh ? "未在 PATH 中找到 tmux" : "tmux is missing from PATH");
      const retry = wizard.getByRole("button", { name: zh ? "重试" : "Retry" });
      await page.route("**/api/workspace/onboarding", r => r.fulfill({ status: 503, json: {} }), { times: 1 });
      await retry.click();
      await expect(wizard.getByRole("alert")).toContainText(zh ? "环境检查失败" : "Environment check failed");
      await shot("retry");
      state.preflight = [{ name: "tmux", ok: true, detail: "" }];
      await retry.click();
      await expect(next).toBeEnabled();
      await expect(wizard.getByRole("alert")).toHaveCount(0);
      await shot("preflight");
      await next.click();
      await expect(wizard).toContainText(zh ? "环境检查 · 已通过" : "Environment check · Passed");
      await page.reload();
      await expect(wizard).toContainText(zh ? "编程助手 · Codex" : "Coding assistant · Codex");
      await expect(wizard).toContainText(zh ? "团队模式 · 混合团队" : "Team mode · Mixed team");
      await expect(wizard).toContainText(zh ? "第 3 步，共 3 步" : "Step 3 of 3");
      await shot("ready");
      await wizard.getByRole("button", { name: zh ? /上一步/ : /Back/ }).click();
      await wizard.getByRole("button", { name: zh ? "跳过此步" : "Skip this step" }).click();
      await expect(wizard).toContainText(zh ? "环境检查 · 已跳过" : "Environment check · Skipped");
      await page.getByTestId("welcome-finish").press("Enter");
      const panel = page.locator(".project-init-panel");
      await expect(panel).toContainText(zh ? "尚未添加项目" : "No projects added yet");
      await page.reload();
      const add = zh ? "添加项目" : "Add Project";
      await expect(panel.getByRole("button", { name: add })).toBeVisible();
      await page.getByRole("button", { name: zh ? "打开导航" : "Open navigation" }).click();
      const rail = page.getByRole("dialog", { name: zh ? "侧栏导航" : "Navigation rail" });
      await rail.getByRole("button", { name: add }).press("Enter");
      const dialog = page.getByRole("dialog", { name: zh ? "添加或打开项目" : "Add/Open Project" });
      await expect(dialog).toContainText("/srv/private");
      await expect(dialog).toContainText(zh ? "尚未检查路径" : "No path inspected");
      await expect(dialog.getByTitle(zh ? "关闭" : "Close")).toBeVisible();
      await page.route("**/api/workspace/projects/validate-path", r => r.fulfill({
        status: 403, json: { reason: "Project must be inside the private project directory" },
      }));
      await dialog.getByTestId("project-path-input").fill("/outside");
      await dialog.getByTestId("project-inspect").click();
      await expect(dialog.getByRole("alert")).toContainText("/srv/private");
      await page.screenshot({ path: info.outputPath("private-folder.png") });
      expect(writes.filter(path => /projects\/(init|register)$/.test(path))).toEqual([]);
    });

    test("four-step passcode setup can recover after a rejected passcode", async ({ page }, info) => {
      await entry(page, "remote_passcode");
      await page.goto("/");
      const wizard = page.getByTestId("welcome-wizard");
      await page.getByTestId("welcome-continue").click();
      await wizard.getByRole("button", { name: zh ? "跳过此步" : "Skip this step" }).click();
      await expect(wizard).toContainText(zh ? "第 3 步，共 4 步" : "Step 3 of 4");
      const passcode = wizard.getByLabel(zh ? "工作区口令" : "Workspace passcode");
      await passcode.fill("wrong");
      await passcode.press("Enter");
      await expect(wizard.getByRole("alert")).toContainText(zh ? "解锁失败" : "Could not unlock");
      await expect(page.getByTestId("welcome-continue")).toBeDisabled();
      await page.screenshot({ path: info.outputPath("passcode.png") });
      await passcode.fill("test-code");
      await passcode.press("Enter");
      await expect(passcode).toHaveCount(0);
      await page.getByTestId("welcome-continue").click();
      await expect(wizard).toContainText(zh ? "访问权限 · 已授权" : "Access · Authorized");
      await page.getByTestId("welcome-finish").click();
      await expect(wizard).toHaveCount(0);
      expect(await page.evaluate(() => localStorage.getItem("zf.webActionToken"))).toBeNull();
    });

    test("read-only initialization explains the status and preserves diagnostics", async ({ page }) => {
      await entry(page, "read_only");
      await page.route("**/api/workspace/projects", r => r.fulfill({ json: {
        active_project_id: "pending", items: [{ project_id: "pending", name: "My Project", root: "/srv/demo",
          state_dir_resolved: "/srv/demo/runtime", lifecycle: { initialized: false, has_config: false,
            reason: "config not found: /srv/demo/zf.yaml" } }],
      } }));
      await page.goto("/?page=project");
      const panel = page.locator(".project-init-panel");
      await expect(panel).toContainText(zh ? "项目需要初始化" : "Project needs initialization");
      await expect(panel.getByRole("button", { name: zh ? "初始化项目" : "Initialize Project" })).toBeDisabled();
      await panel.getByText(zh ? "技术详情" : "Technical details").click();
      await expect(panel).toContainText("config not found: /srv/demo/zf.yaml");
      await panel.getByRole("button", { name: zh ? "打开向导" : "Open Wizard" }).click();
      await expect(page.getByRole("dialog")).toContainText(zh ? "服务器仅允许只读访问" : "Server actions are read only");
    });
  });
}
