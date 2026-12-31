import { expect, test } from "@playwright/test";

test.use({ locale: "zh-CN" });

test.skip(process.env.ZF_E2E_FRESH_ACCOUNT !== "1", "Requires an isolated fresh standalone workspace");

test("desktop sign-in aligns the brand with the form and bounds the illustration", async ({ page }, info) => {
  await page.goto("/");
  await page.evaluate(() => document.fonts.ready);
  for (const [width, height] of [[880, 620], [1100, 760], [1659, 922], [2560, 1440]]) {
    await page.setViewportSize({ width, height });
    const [brand, language, title, submit, art] = await Promise.all(
      [".brand", "#language", "h1", "form .primary", ".art"].map(selector => page.locator(selector).boundingBox()),
    );
    expect(brand!.x).toBeCloseTo(title!.x, 0);
    expect(brand!.x).toBeCloseTo(submit!.x, 0);
    expect(language!.x + language!.width).toBeCloseTo(submit!.x + submit!.width, 0);
    expect(submit!.width).toBeCloseTo(372, 0);
    expect(art!.width).toBeCloseTo(Math.min(width * 0.33, 540, height * 0.65), 0);
    expect(art!.height).toBeLessThanOrEqual(670);
    expect(art!.x).toBeGreaterThan(submit!.x + submit!.width);
    expect(art!.y).toBeLessThan(brand!.y);
    expect(art!.y + art!.height).toBeGreaterThan(submit!.y + submit!.height);
    expect(art!.x + art!.width + brand!.x).toBeCloseTo(width, 0);
    await expect(page.locator(".art")).toBeInViewport({ ratio: 1 });
    if (width === 1659) await page.screenshot({ path: info.outputPath("desktop.png") });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await expect(page.locator("#password")).not.toBeFocused();
  await page.screenshot({ path: info.outputPath("mobile.png") });
});

test("local login, first use, and password change across two browsers", async ({ browser, page }, info) => {
  const origin = process.env.ZF_WEB_BASE_URL!;
  const other = await browser.newContext({ baseURL: origin, locale: "zh-CN" });
  const second = await other.newPage();
  async function signIn(target: typeof page, password: string) {
    await expect(target.getByLabel("用户名")).toHaveValue("zaofu");
    await target.getByLabel("密码", { exact: true }).fill(password);
    await target.getByRole("button", { name: "登录", exact: true }).click();
  }
  try {
    await page.goto("/?page=project");
    await expect(page.locator("header .brand")).toHaveText("ZaoFu");
    await expect(page.locator(".host")).toHaveCount(0);
    await expect(page.locator("body")).not.toContainText(new URL(origin).host);
    await expect(page.getByText("造", { exact: true })).toHaveCount(0);
    await page.evaluate(() => document.fonts.ready);
    expect(await page.evaluate(() => document.fonts.check('600 14.5px Geist', "ZaoFu"))).toBe(true);
    const signInButton = page.getByRole("button", { name: "登录", exact: true });
    await expect(signInButton).toHaveCSS("height", "46px");
    await expect(signInButton).toHaveCSS("border-radius", "9px");
    const labelColor = await signInButton.evaluate(el => getComputedStyle(el).color);
    await signInButton.hover();
    await expect(signInButton).toHaveCSS("color", labelColor);
    const toggle = page.getByRole("button", { name: "显示密码" });
    const password = page.getByLabel("密码", { exact: true });
    await expect(password).toBeFocused();
    const initialPosition = await signInButton.boundingBox();
    await toggle.click();
    await expect(password).toHaveAttribute("type", "text");
    await toggle.press("Space");
    await expect(password).toHaveAttribute("type", "password");
    await signIn(page, "wrong");
    await expect(page.getByRole("alert")).toContainText("用户名或密码错误");
    await expect(password).toHaveValue("");
    await expect(password).toBeFocused();
    expect(await signInButton.boundingBox()).toEqual(initialPosition);
    await page.screenshot({ path: info.outputPath("invalid.png") });
    await expect(page.getByLabel("用户名")).toHaveValue("zaofu");
    await password.fill("retry");
    await expect(page.getByRole("alert")).toBeEmpty();
    await expect(page.locator("[aria-invalid=true]")).toHaveCount(0);
    await page.route("**/api/web-session", route => route.fulfill({ status: 503, body: "{}" }), { times: 1 });
    await page.route("**/api/workspace/onboarding", route => route.fulfill({ status: 503, body: "{}" }), { times: 1 });
    await signIn(page, "zaofu");
    await expect(page.getByRole("alert")).toContainText("登录状态加载失败");
    await page.getByRole("button", { name: "重试" }).click();
    await expect(page.getByRole("alert")).toContainText("首次设置状态加载失败");
    await page.getByRole("button", { name: "重试" }).click();
    const wizard = page.getByTestId("welcome-wizard");
    await expect(wizard).toBeVisible();
    await page.getByTestId("welcome-assistant").selectOption("codex");
    await page.getByTestId("welcome-continue").click();
    await expect(page.getByRole("heading", { name: "环境检查" })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("heading", { name: "环境检查" })).toBeVisible();
    const logout = await page.request.post("/auth/local/logout", { headers: { Origin: origin }, data: {} });
    expect(logout.ok()).toBeTruthy();
    const previousUrl = page.url();
    await page.getByRole("button", { name: "跳过此步" }).click();
    await expect(page.getByRole("heading", { name: "登录工作区" })).toBeVisible();
    await expect(page.getByRole("status")).toContainText("会话已失效");
    await page.screenshot({ path: info.outputPath("expired.png") });
    await expect(page).toHaveURL(previousUrl);
    await signIn(page, "zaofu");
    await expect(page.getByRole("heading", { name: "环境检查" })).toBeVisible();
    await expect(page).toHaveURL(previousUrl);
    await page.getByRole("button", { name: "跳过此步" }).click();
    await expect(page.getByRole("heading", { name: "设置完成" })).toBeVisible();
    await expect(page.getByTestId("welcome-action-token")).toHaveCount(0);
    const legacy = await page.request.post("/api/workspace/onboarding", {
      headers: { Origin: origin }, data: { action: "step", step: 3 },
    });
    expect(legacy.ok()).toBeTruthy();
    await page.reload();
    await expect(page.getByRole("heading", { name: "设置完成" })).toBeVisible();
    await page.getByTestId("welcome-finish").click();
    await expect(wizard).toBeHidden();
    await second.goto("/");
    await signIn(second, "zaofu");
    await expect(second.locator(".rail-account .account-switcher summary")).toHaveAccessibleName("zaofu");
    await expect(second.getByTestId("welcome-wizard")).toHaveCount(0);

    for (const button of ["添加项目", "切换终端"]) {
      await page.locator(button === "添加项目" ? ".project-init-panel" : ".topbar").getByRole("button", { name: button }).click();
      const dialog = page.getByRole("dialog", { name: "添加或打开项目" });
      await expect(dialog).toBeVisible();
      await dialog.getByRole("button", { name: "关闭" }).click();
    }
    await page.getByRole("button", { name: /^(Settings|设置)$/ }).click();
    await page.getByRole("button", { name: /^(Password|密码)$/ }).click();
    await page.getByLabel(/^(Current password|当前密码)$/).fill("zaofu");
    await page.getByLabel(/^(New password|新密码)$/).fill("browser-test-password");
    const confirm = page.getByLabel(/^(Confirm new password|确认新密码)$/);
    await confirm.fill("mismatched");
    const save = page.getByRole("button", { name: /^(Update password|修改密码)$/ });
    await save.click();
    await expect(page.getByRole("alert")).toContainText(/match|不一致/);
    await confirm.fill("browser-test-password");
    await save.click();
    await expect(page.getByRole("heading", { name: "登录工作区" })).toBeVisible();
    await expect(page.getByRole("status")).toBeEmpty();
    await second.reload();
    await expect(second.getByRole("heading", { name: "登录工作区" })).toBeVisible();
    await expect(second.getByRole("status")).toContainText("会话已失效");
    await signIn(page, "browser-test-password");
    await page.locator(".rail-account .account-switcher summary").click();
    await page.getByRole("button", { name: /Sign out|退出登录/ }).click();
    await expect(page.getByRole("heading", { name: "登录工作区" })).toBeVisible();
    await expect(page.getByRole("status")).toBeEmpty();
  } finally {
    await other.close();
  }
});

test("compact sign-in keeps the action visible and respects appearance preferences", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 736 });
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({
    language: "en", theme: "dark", motion: "reduce",
  })));
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("lang", "en");
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await expect(page.locator(".host")).toHaveCount(0);
  await expect(page.getByLabel("Password", { exact: true })).not.toBeFocused();
  expect(await page.locator(".art").evaluate(el => getComputedStyle(el, "::before").animationName)).toBe("none");
  const submit = page.getByRole("button", { name: "Sign in", exact: true });
  const original = await submit.boundingBox();
  await page.setViewportSize({ width: 390, height: 735 });
  expect(Math.abs((await submit.boundingBox())!.y - original!.y)).toBeLessThan(2);
  for (const [width, height] of [[320, 568], [390, 420], [844, 390], [390, 662], [390, 663], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await expect(submit).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    const banner = await page.locator(".art").boundingBox();
    if (height <= 662) expect(banner).toBeNull();
    else expect(banner!.width / banner!.height).toBeCloseTo(2);
  }
  await page.screenshot({ path: info.outputPath("mobile-dark.png") });
  await page.getByRole("button", { name: "Can’t sign in?" }).click();
  await expect(page.getByRole("dialog")).toContainText("zf web --reset-password");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
  await page.getByRole("button", { name: "中文" }).click();
  await expect(page.getByRole("heading", { name: "登录工作区" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
  await page.getByRole("button", { name: "登录", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("请输入用户名和密码");
});

test("a delayed challenge blocks duplicate submissions and supports a network retry", async ({ page }, info) => {
  await page.goto("/");
  let requests = 0;
  let release!: () => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/auth/local/login", async route => {
    requests++;
    await hold;
    if (requests === 1) return route.fulfill({ status: 429, json: { error: "limited" } });
    return route.abort();
  });
  const password = page.locator("#password");
  await password.fill("test-only");
  await password.press("Enter");
  try {
    const pending = page.getByRole("button", { name: "正在登录…" });
    await expect(pending).toBeDisabled();
    await expect(password).not.toBeEditable();
    await password.press("Enter");
    await page.screenshot({ path: info.outputPath("pending.png") });
  } finally {
    release();
  }
  await expect(page.getByRole("alert")).toContainText("登录尝试过多");
  expect(requests).toBe(1);
  await expect(password).toBeEditable();
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.getByRole("alert")).toContainText("Too many attempts");
  await password.press("Enter");
  await expect(page.getByRole("alert")).toContainText("Connection failed");
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeEnabled();
});

test("a remote address shows only the browser host, never the query or fragment", async ({ page }) => {
  const login = await page.request.get("/", { headers: { Accept: "text/html" } });
  await page.route("https://dashboard.example.test:8443/**", async route => {
    if (route.request().isNavigationRequest()) return route.fulfill({ response: login });
    const asset = new URL(route.request().url()).pathname;
    return route.fulfill({ response: await page.request.get(asset) });
  });
  await page.goto("https://dashboard.example.test:8443/?project=private-project#details");
  await expect(page.locator(".host")).toContainText("远程");
  await expect(page.locator("#host")).toHaveText("dashboard.example.test:8443");
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.locator(".host")).toContainText("Remote");
  await expect(page.locator("body")).not.toContainText("private-project");
});
