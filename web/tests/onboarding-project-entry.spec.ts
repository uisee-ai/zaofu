import { expect, test } from "@playwright/test";

const zh = process.env.ZF_E2E_LOCALE === "zh-CN";
test.use({ locale: zh ? "zh-CN" : "en-US" });
const actionToken = process.env.ZF_WEB_ACTION_TOKEN_FOR_TEST ?? "";
const artifactDir = process.env.ZF_E2E_ARTIFACT_DIR ?? "";
const mobileViewport = process.env.ZF_E2E_VIEWPORT === "mobile";
const viewportLabel = mobileViewport ? "mobile" : "desktop";

test.skip(!actionToken, "Fresh onboarding E2E requires an action token.");
test.setTimeout(90_000);

test.beforeEach(async ({ page }) => {
  if (mobileViewport) await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript((token) => {
    window.localStorage.clear();
    window.localStorage.setItem("zf.webActionToken", token);
    window.localStorage.setItem("zf.themeMode", "light");
  }, actionToken);
});

test("completes host onboarding without creating a project", async ({ page }) => {
  const projectMutations: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST"
      && (
        request.url().endsWith("/api/workspace/projects/init")
        || request.url().endsWith("/api/workspace/projects/register")
      )
    ) {
      projectMutations.push(request.url());
    }
  });

  await page.goto("/?page=project");
  const wizard = page.getByTestId("welcome-wizard");
  await expect(wizard).toBeVisible();
  await expect(wizard).toContainText(zh ? "设置 ZaoFu · 第 1 步，共 4 步" : "Set up ZaoFu · Step 1 of 4");
  await expect(wizard.getByRole("heading")).toHaveText(zh ? "选择编程助手" : "Choose a coding assistant");
  if (artifactDir) await page.screenshot({ path: `${artifactDir}/onboarding-first.png` });
  await expect(page.getByTestId("welcome-rail-backend")).toBeVisible();
  await expect(page.getByTestId("welcome-rail-preflight")).toBeVisible();
  await expect(page.getByTestId("welcome-rail-access")).toBeVisible();
  await expect(page.getByTestId("welcome-rail-ready")).toBeVisible();
  await expect(page.getByTestId("welcome-rail-project")).toHaveCount(0);
  await expect(page.getByTestId("welcome-backend-mixed")).toHaveCount(0);

  await page.getByTestId("welcome-assistant").selectOption("codex");
  const mixedToggle = page.getByTestId("welcome-mixed-enabled");
  if (await mixedToggle.isEnabled()) await mixedToggle.check();
  await page.getByTestId("welcome-continue").click();
  await expect(page.getByRole("heading", { name: zh ? "环境检查" : "Environment check" })).toBeVisible();

  const environmentContinue = page.getByTestId("welcome-continue");
  if (await environmentContinue.isEnabled()) {
    await environmentContinue.click();
  } else {
    await page.getByRole("button", { name: zh ? "跳过此步" : "Skip this step" }).click();
  }
  await expect(page.getByRole("heading", { name: zh ? "访问权限" : "Access" })).toBeVisible();
  await expect(page.getByTestId("welcome-action-token")).toBeVisible();
  await expect(page.getByTestId("welcome-access-status")).toContainText(zh ? "已授权" : "authorized");
  await expect(wizard.getByLabel(zh ? "网页操作令牌" : "Web action token")).toHaveAttribute("placeholder", zh ? "替换操作令牌" : "Replace action token");
  if (artifactDir) await page.screenshot({ path: `${artifactDir}/onboarding-access.png` });

  await page.getByTestId("welcome-continue").click();
  await expect(page.getByRole("heading", { name: zh ? "设置完成" : "Setup complete" })).toBeVisible();
  await expect(wizard.getByText(zh ? /团队模式 · (混合团队|单一助手)/ : /Team mode · (Mixed team|Single assistant)/)).toBeVisible();
  await expect(wizard.getByText(/项目已建|第一个项目/)).toHaveCount(0);
  if (artifactDir) {
    await page.screenshot({
      fullPage: true,
      path: `${artifactDir}/onboarding-ready-${viewportLabel}.png`,
    });
  }

  const completed = page.waitForResponse((response) => (
    response.url().endsWith("/api/workspace/onboarding")
      && response.request().method() === "POST"
      && response.status() === 200
  ));
  await page.getByTestId("welcome-finish").click();
  await completed;
  await expect(wizard).toBeHidden();
  await expect(
    page.locator(".project-init-panel").getByRole("button", { name: zh ? "添加项目" : "Add Project" }),
  ).toBeVisible();
  if (artifactDir) {
    await page.screenshot({
      fullPage: true,
      path: `${artifactDir}/workspace-empty-${viewportLabel}.png`,
    });
  }
  await expect(page.locator(".project-init-panel")).toContainText(zh ? "尚未添加项目" : "No projects added yet");
  await page.reload();
  await expect(page.locator(".project-init-panel")).toBeVisible();
  await expect(wizard).toHaveCount(0);
  expect(projectMutations).toHaveLength(0);
});
