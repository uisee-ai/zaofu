import { expect, test } from "@playwright/test";


const isolated = process.env.ZF_INBOX_BROWSER_FIXTURE === "needs-input";
const actionToken = isolated ? "zf-isolated-inbox-browser" : process.env.ZF_WEB_ACTION_TOKEN_FOR_TEST ?? "";

test.describe.configure({ mode: "serial", timeout: 90_000 });

async function authorize(page: import("@playwright/test").Page) {
  await page.addInitScript(({ token }) => {
    window.localStorage.setItem("zf.webActionToken", token);
  }, { token: actionToken });
}

test("Channel decisions and Inbox links close through their source surfaces", async ({
  page,
  request,
}) => {
  const projectId = isolated ? (await (await request.get("/api/workspace/projects")).json()).active_project_id
    : process.env.ZF_NEEDS_INPUT_PROJECT_ID;
  expect(projectId).toBeTruthy();
  const base = "/api/projects/" + encodeURIComponent(projectId);
  const pending = async () => {
    const response = await request.get(base + "/operator/inbox");
    expect(response.ok()).toBeTruthy();
    const body = await response.json();
    return body.pending.map((item: { deep_link: string }) =>
      new URL(item.deep_link, "http://localhost").searchParams.get("channel")).sort();
  };
  await expect.poll(pending).toEqual(["ch-running-decisions", "ch-waiting-decisions"]);
  expect(actionToken).not.toBe("");
  await authorize(page);

  await page.goto(
    `/?project=${encodeURIComponent(projectId)}&page=channels`
      + "&channel=ch-running-decisions",
  );
  await page.getByTestId("channel-progress-toggle").click();
  const running = page.getByTestId("channel-flow-next");
  await expect(page.getByTestId("channel-discussion-attention")).toHaveCount(0);
  await expect(page.getByTestId("channel-header-members")).toBeVisible();
  await expect(page.getByTestId("channel-participant-rail")).toHaveCount(0);
  await expect(running).toHaveAccessibleName("1 decision");
  await expect(page.getByTestId("channel-owner-question-shelf")).toHaveCount(0);
  await running.click();
  await expect(page.locator(".channel-drawer")).toHaveCount(0);
  const scope = page.locator(".channel-question-card").filter({hasText: "Which launch scope"});
  await expect(scope).toBeVisible();
  await expect(scope).toBeInViewport();
  if (!await scope.evaluate(node => (node as HTMLDetailsElement).open)) await scope.locator("summary").click();
  await expect(scope).toHaveJSProperty("open", true);
  await scope.locator("summary").click();
  await expect(scope).toHaveJSProperty("open", false);

  await page.goto(
    `/?project=${encodeURIComponent(projectId)}&page=channels`
      + "&channel=ch-waiting-decisions",
  );
  const question = page.locator(".channel-question-card");
  await expect(question).toHaveCount(1);
  await expect(page.getByTestId("channel-discussion-attention")).toHaveCount(0);
  await expect(page.locator(".channel-owner-question-shelf")).toHaveCount(0);
  await expect(question).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  if (!await question.evaluate(node => (node as HTMLDetailsElement).open)) await question.locator("summary").click();
  await expect(question.getByLabel("Developers")).toBeVisible();
  const bounds = await question.boundingBox();
  expect(bounds).not.toBeNull();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
  await question.getByLabel("Developers").check();
  await question.getByTestId("ask-user-submit").click();
  await expect(question).toHaveCount(0);
  await expect(page.getByTestId("channel-discussion-attention")).toHaveCount(0);
  await expect.poll(pending).toEqual(["ch-running-decisions"]);

  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`/?project=${encodeURIComponent(projectId)}&page=inbox`);
  await expect(page.locator(".inbox-pending-count")).toHaveText("1");
  await expect(page.getByText("Which workflow should execute this task?")).toHaveCount(0);
  await expect(page.locator(".inbox-reading-pane")).toContainText("Which launch scope should the team optimize for?");
  await page.locator('.inbox-reading-pane a[href*="channel=ch-running-decisions"]').click();
  await expect(page).toHaveURL(/page=channels/);
  await expect(page).toHaveURL(/channel=ch-running-decisions/);
  await expect(scope).toBeVisible();
  await expect.poll(pending).toEqual(["ch-running-decisions"]);
  const answers = await (await request.get(base + "/events?type=channel.question.resolved")).json();
  expect(answers.items).toHaveLength(1);
  const saved = await (await request.get(base + "/events/" + answers.items[0].id)).json();
  expect(saved.event.payload).toMatchObject({channel_id: "ch-waiting-decisions", resolution: "answered"});
  expect(saved.event.payload.answer).toContain("Developers");
});
