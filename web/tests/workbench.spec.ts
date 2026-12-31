import { expect, test, type Locator } from "@playwright/test";

const token = process.env.ZF_WEB_ACTION_TOKEN_FOR_TEST ?? "";

test.describe.configure({ timeout: 120_000 });

async function expectWorkbenchLoaded(page: import("@playwright/test").Page) {
  await expect(page.locator(".status-pill.status-live"))
    .toBeVisible({ timeout: 90_000 });
}

async function expectEventTimeSeparated(row: Locator) {
  const metrics = await row.locator("span").evaluateAll((nodes) => (
    nodes.slice(0, 3).map((node) => {
      const rect = node.getBoundingClientRect();
      return {
        clientWidth: node.clientWidth,
        right: rect.right,
        scrollWidth: node.scrollWidth,
        x: rect.x,
      };
    })
  ));
  expect(metrics).toHaveLength(3);
  expect(metrics[0]!.scrollWidth).toBeLessThanOrEqual(metrics[0]!.clientWidth + 1);
  expect(metrics[1]!.scrollWidth).toBeLessThanOrEqual(metrics[1]!.clientWidth + 1);
  expect(metrics[0]!.right).toBeLessThanOrEqual(metrics[1]!.x);
  expect(metrics[1]!.right).toBeLessThanOrEqual(metrics[2]!.x);
  expect(metrics[1]!.x - metrics[0]!.right).toBeGreaterThanOrEqual(10);
  expect(metrics[2]!.x - metrics[1]!.right).toBeGreaterThanOrEqual(16);
}

async function expectWorkbenchKeyValueSeparated(workbench: Locator) {
  await expect(workbench.locator(".key-panel dt").first()).toBeVisible();
  const panels = await workbench.locator(".key-panel").evaluateAll((nodes) => (
    nodes.map((panel) => {
      const title = panel.querySelector("h3")?.textContent ?? "";
      return Array.from(panel.querySelectorAll("dt")).map((dt) => {
        const dd = dt.nextElementSibling as HTMLElement | null;
        const keyRect = dt.getBoundingClientRect();
        const valueRect = dd?.getBoundingClientRect();
        return {
          gap: valueRect ? valueRect.x - keyRect.right : 0,
          key: dt.textContent ?? "",
          keyClientWidth: dt.clientWidth,
          keyScrollWidth: dt.scrollWidth,
          title,
        };
      });
    }).flat()
  ));
  expect(panels.length).toBeGreaterThan(0);
  for (const row of panels) {
    expect(row.keyScrollWidth, `${row.title}.${row.key} key width`).toBeLessThanOrEqual(row.keyClientWidth + 1);
    expect(row.gap, `${row.title}.${row.key} key/value gap`).toBeGreaterThanOrEqual(20);
  }
}

test("loads the ZaoFu workbench from FastAPI projections", async ({ page }) => {
  test.setTimeout(180_000);
  await page.goto("/");

  await expectWorkbenchLoaded(page);
  const snapshot = await page.request.get("/api/snapshot", { timeout: 60_000 });
  expect(snapshot.ok()).toBeTruthy();
  const data = await snapshot.json();

  const rail = page.getByRole("region", { name: "Navigation rail" });
  await expect(rail.getByRole("heading", { name: "ZaoFu" })).toBeVisible();
  await expect(rail.getByText("Workspace", { exact: true })).toBeVisible();
  await expect(rail.getByRole("combobox", { name: "Project", exact: true })).toHaveValue(data.project.project_id);
  await expect(rail.getByRole("button", { name: "Open Channels" })).toBeVisible();
  for (const label of ["Chat", "Overview", "Tasks", "Workflows", "Automations", "Settings"]) {
    await expect(rail.getByRole("button", { name: label, exact: true })).toBeVisible();
  }
  for (const label of ["Search", "New task", "Command Palette", "Triage", "Open zaofu", "Process"]) {
    await expect(rail.getByRole("button", { name: label, exact: true })).toHaveCount(0);
  }
  await expect(rail).not.toContainText(/state_dir|preset|ZaoFu Project/);
  const chat = page.getByRole("region", { name: "Chat", exact: true });
  await expect(chat.getByTestId("mb-thread-header").getByRole("heading")).toBeVisible();
  await expect(page.locator(".topbar")).toHaveCount(0);
  await expect(chat.getByRole("textbox", { name: "Message ZaoFu" })).toBeVisible();
  await expect(chat).not.toContainText(/headless|seq \d+|Workdir|PTY/);
  await expect(page.locator(".terminal-fallback")).toHaveCount(0);
  await expect(page.getByLabel("Operator xterm")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Request Fanout" })).toHaveCount(0);
  const picker = chat.getByTestId("agent-model-picker");
  await picker.click();
  const models = page.getByRole("dialog", { name: "Choose agent and model" });
  await expect(models).toBeVisible();
  await expect(models).not.toContainText("headless");
  await expect(models.getByRole("button", { name: /Codex/ }).first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(models).toHaveCount(0);
  await rail.getByRole("button", { name: "Overview", exact: true }).click();
  await page.locator(".ov-nav").getByText("Agent Monitor").click();
  const monitor = page.getByRole("region", { name: "Agent Monitor", exact: true });
  await expect(monitor.getByRole("heading", { name: "Runtime signals" })).toBeVisible();
  await expect(monitor.getByRole("region", { name: "Agent fleet" })).toBeVisible();
  await rail.getByRole("button", { name: "Tasks", exact: true }).click();
  await expect(page.getByRole("group", { name: "Task view" })).toBeVisible();
  await expect(page.getByRole("button", { name: "New task", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await expect(page.getByLabel("Signal", { exact: true })).toHaveValue("all");
  await page.getByRole("button", { name: "List", exact: true }).click();
  await expect(page.locator(".workbench-task-list")).toBeVisible();
  await expect(page.getByLabel("Task inspector")).toHaveCount(0);
  await page.getByRole("button", { name: "Board", exact: true }).click();
  await expect(page.locator(".board-column").first()).toBeVisible();
  const firstColumnWidth = await page.locator(".board-column").first().evaluate((el) =>
    Math.round(el.getBoundingClientRect().width),
  );
  expect(firstColumnWidth).toBeGreaterThanOrEqual(240);
  await expect(page.locator(".workspace-tools").getByRole("button", { name: /Refresh/ })).toHaveCount(0);
  await expect(rail.getByRole("button", { name: /Workspace connection/ })).toBeVisible();
  await expect(page.locator(".side-panel")).toHaveCount(0);
  await page.keyboard.press("Control+k");
  const commands = page.getByRole("dialog", { name: "Command Palette" });
  await expect(commands.getByRole("textbox").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(commands).toHaveCount(0);

  expect(data).toHaveProperty("seq");
  expect(data).toHaveProperty("tasks");
  expect(data).toHaveProperty("roles");
  expect(data).toHaveProperty("workdirs");
  expect(data.runtime).toHaveProperty("web_session");
  expect(data.runtime).toHaveProperty("agent_surface");
  expect(data.runtime.agent_surface.session_id).toContain("kanban-agent:");
  expect(data.runtime.agent_surface).toHaveProperty("default_backend");
  expect(data.runtime.agent_surface).toHaveProperty("backends");
  expect(data.runtime.agent_surface.shared_context.project_root).toBe(data.project.root);
  expect(data.runtime.agent_surface.shared_context.state_dir).toBe(data.project.state_dir);
  expect(data.runtime.agent_surface.boundary.scheduler).toBe(false);
  expect(data.runtime.agent_surface.status_model.run_completed_implies_task_done).toBe(false);
  expect(data.runtime.agent_surface.allowed_actions).toContain("update-task");
});

test("opens project home projection", async ({ page }) => {
  await page.goto("/?page=project");

  const projectHome = page.locator(".project-home");
  await expect(projectHome.getByRole("button", { name: "Project overview" })).toBeVisible();
  const snapshot = await (await page.request.get("/api/snapshot")).json();
  await expect(projectHome.getByRole("heading", { name: snapshot.project.name, exact: true })).toBeVisible();
  const details = projectHome.locator("details.ov-project-details");
  await details.locator(":scope > summary").click();
  await expect(details.getByRole("heading", { name: "Runtime health" })).toBeVisible();
  const runtime = details.locator("details.overview-runtime-details");
  await runtime.locator("summary").click();
  await expect(runtime.getByText("Snapshot", { exact: true })).toBeVisible();
  await expect(runtime.getByText("Actions", { exact: true })).toBeVisible();
  const shared = snapshot.runtime.agent_surface.shared_context;
  expect(shared.project_root).toBe(snapshot.project.root);
  expect(shared.state_dir).toBe(snapshot.project.state_dir);
  await details.getByRole("button", { name: "Open Tasks" }).click();
  await expect(page.getByLabel("Project", { exact: true })).toHaveValue(snapshot.project.project_id);
  await expect(page.getByLabel("Search tasks")).toBeVisible();
});

test("Loop V2 remains canonical and fills the dashboard workspace", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.addInitScript(() => window.localStorage.setItem("zf.loopV1", "1"));
  await page.goto("/?page=behavior-loop&v=1");
  await expectWorkbenchLoaded(page);
  const loopPage = page.getByTestId("loop-page-v2");
  await expect(loopPage).toBeVisible();
  await expect(page.locator("[data-testid=behavior-loop-graph]")).toHaveCount(0);
  await expect(page.getByTestId("loop-hero")).toHaveCount(0);
  await expect(page.getByTestId("loop-inbox-action")).toHaveCount(0);
  await expect(loopPage.getByRole("heading", { name: "Loop", exact: true })).toBeVisible();

  const [loopBox, projectionBox] = await Promise.all([
    loopPage.boundingBox(),
    page.locator(".projection-scroll").boundingBox(),
  ]);
  expect(loopBox).not.toBeNull();
  expect(projectionBox).not.toBeNull();
  expect(loopBox!.width).toBeGreaterThanOrEqual(projectionBox!.width - 1);
  expect(Math.abs(loopBox!.x - projectionBox!.x)).toBeLessThan(1);
  await page.screenshot({ path: testInfo.outputPath("loop-dashboard-desktop.png"), fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  const [mobileLoopBox, mobileProjectionBox] = await Promise.all([
    loopPage.boundingBox(),
    page.locator(".projection-scroll").boundingBox(),
  ]);
  expect(mobileLoopBox).not.toBeNull();
  expect(mobileProjectionBox).not.toBeNull();
  expect(mobileLoopBox!.width).toBeGreaterThanOrEqual(mobileProjectionBox!.width - 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: testInfo.outputPath("loop-dashboard-mobile.png"), fullPage: true });
});

test("settings exposes appearance theme controls", async ({ page }) => {
  await page.goto("/?page=settings");
  await expectWorkbenchLoaded(page);
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await page.getByRole("button", { name: "Appearance", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Appearance" })).toBeVisible();

  const themeGroup = page.getByRole("group", { name: "Theme" });
  await expect(themeGroup.getByRole("button", { name: /System/ })).toBeVisible();
  await expect(themeGroup.locator("button > .appearance-preview")).toHaveCount(3);
  await themeGroup.getByRole("button", { name: /Light/ }).click();
  await expect(themeGroup.getByRole("button", { name: /Light/ })).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await themeGroup.getByRole("button", { name: /Dark/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("opens shared task details from the board and preserves direct task routes", async ({ page }, testInfo) => {
  let title = "";
  let taskId = "";
  if (token) {
    title = `Workbench drilldown ${Date.now()}`;
    const created = await page.request.post("/api/actions/create-task", {
      data: { title, source: "playwright" },
      headers: { "X-ZF-Web-Token": token },
    });
    expect(created.ok()).toBeTruthy();
    taskId = String((await created.json()).task_id);
  } else {
    const snapshot = await page.request.get("/api/snapshot");
    const data = await snapshot.json();
    for (const item of [...data.tasks, ...data.archive_tasks]) {
      const id = String(item.id ?? "");
      if (!id) continue;
      const detail = await page.request.get(`/api/tasks/${encodeURIComponent(id)}`);
      if (detail.ok()) {
        taskId = id;
        title = String(item.title ?? "");
        break;
      }
    }
  }
  test.skip(!taskId, "task drilldown needs at least one projected task");

  await page.goto("/?page=board");
  await expectWorkbenchLoaded(page);
  await expect(page.locator(".tasks-heading h2")).toBeVisible();
  if (title) {
    await page.getByRole("button", { name: "Filter", exact: true }).click();
    await page.getByLabel("Signal", { exact: true }).selectOption("all");
    await page.locator(".task-open").filter({ hasText: title }).click();
  } else {
    await page.goto(`/?page=task&task=${encodeURIComponent(taskId)}`);
  }

  await expect(page.locator(".reader-article h1")).toBeVisible();
  await expect(
    page.locator(".task-detail").getByText(taskId, { exact: true }).first(),
  ).toBeVisible({ timeout: 15_000 });
  const reader = page.getByRole("region", { name: "任务详情" });
  await expect(reader.locator(".tab-row")).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath("task-detail.png"), fullPage: true });
  await expect(reader.getByText(/执行路线与更多动态|执行现场|^Contract$/)).toHaveCount(0);
  await expect(reader.locator(".reader-status")).toBeVisible();
  await expect(reader.getByRole("region", { name: "Task conversation" })).toBeVisible();
  await expect(reader.getByLabel("Move task status")).toHaveCount(0);
  await expect(page.locator(".task-card-actions")).toHaveCount(0);
  await reader.getByRole("button", { name: "返回看板" }).click();
  await expect(page.locator(".tasks-heading h2")).toBeVisible();
});

test("keeps event timeline readable and inspector structured", async ({ page }) => {
  await page.goto("/?page=events");
  await expectWorkbenchLoaded(page);
  await expect(page.getByRole("heading", { name: "Observability" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Event Views" })).toBeVisible();
  await expect(page.locator(".event-list:not(.compact-events) .event-row").first())
    .toBeVisible();
  await expect(page.getByRole("heading", { name: "Event Stream" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "JSON Inspector" })).toBeVisible();
  await expect(page.getByLabel("Event inspector")).toBeVisible();
  await expect(page.locator(".event-inspector-summary")).toBeVisible();
  await expect(page.getByLabel("Audit projection summary")).toBeVisible();
  await expectEventTimeSeparated(page.locator(".event-list:not(.compact-events) .event-row").first());

  await page.goto("/?page=board");
  await expectWorkbenchLoaded(page);
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByLabel("Signal", { exact: true }).selectOption("all");
  await page.locator(".task-open").first().click();
  await expect(page.locator(".reader-article h1")).toBeVisible();
  await page.getByRole("link", { name: "查看任务事件" }).click();
  await page.getByText(/查看任务运行详情 ·/).click();
  await expectWorkbenchKeyValueSeparated(page.locator(".task-workbench"));
  await page.getByText("执行路线与事件", { exact: true }).click();
  await expect(page.locator(".compact-events .event-row").first()).toBeVisible();
  await expectEventTimeSeparated(page.locator(".compact-events .event-row").first());
});

test("opens task-scoped events as a task lens", async ({ page }) => {
  await page.goto("/");
  await expectWorkbenchLoaded(page);
  const eventsResponse = await page.request.get("/api/events?limit=120");
  expect(eventsResponse.ok()).toBeTruthy();
  const eventsData = (await eventsResponse.json()) as { items?: Array<{ task_id?: string | null }> };
  const taskId = eventsData.items?.find((event) => event.task_id)?.task_id ?? "";
  test.skip(!taskId, "requires at least one task-scoped event");

  await page.goto(`/?page=events&task=${encodeURIComponent(taskId)}`);
  await expectWorkbenchLoaded(page);
  await expect(page.getByRole("heading", { name: "Observability" })).toBeVisible();
  await expect(page.getByLabel("Active event filters")).toContainText(`task:${taskId}`);
  await expect(page.getByRole("heading", { name: "Event Stream" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "JSON Inspector" })).toBeVisible();
  await page.getByLabel("Event saved views").getByRole("button", { name: /Runtime/ }).click();
  await expect(page.getByLabel("Active event filters")).toContainText(`task:${taskId}`);
});

test("shows board action lock when dragging without an action token", async ({ page }) => {
  test.setTimeout(180_000);
  test.skip(!token, "ZF_WEB_ACTION_TOKEN_FOR_TEST is required for board mutation E2E setup");
  const title = `Locked drag ${Date.now()}`;
  const created = await page.request.post("/api/actions/create-task", {
    data: { title, source: "playwright" },
    headers: { "X-ZF-Web-Token": token },
  });
  expect(created.ok()).toBeTruthy();
  const taskId = String((await created.json()).task_id);

  await page.addInitScript(() => {
    window.localStorage.removeItem("zf.webActionToken");
  });
  await page.goto("/?page=board");
  await expectWorkbenchLoaded(page);
  await expect(page.getByRole("group", { name: "Task view" })).toBeVisible();
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByLabel("Signal", { exact: true }).selectOption("all");
  const access = page.locator(".board-access");
  await access.locator("summary").click();
  await expect(access.getByText("board actions: token needed")).toBeVisible();
  await access.locator("summary").click();

  const source = page.locator(".task-card").filter({ hasText: title }).first();
  const target = page.locator('.board-column[data-column-id="in_progress"]');
  await expect(target).toBeVisible();
  await source.scrollIntoViewIfNeeded();
  await expect(source).toBeVisible();
  const sourceBox = await source.boundingBox();
  const targetBox = await target.boundingBox();
  expect(sourceBox).toBeTruthy();
  expect(targetBox).toBeTruthy();
  await page.mouse.move(
    sourceBox!.x + sourceBox!.width / 2,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28),
  );
  await page.mouse.down();
  await page.mouse.move(
    sourceBox!.x + sourceBox!.width / 2 + 24,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28) + 12,
    { steps: 5 },
  );
  await page.mouse.move(
    targetBox!.x + targetBox!.width / 2,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28),
    { steps: 20 },
  );
  await page.mouse.up();

  await expect(page.getByText(new RegExp(`Cannot move ${taskId}: board actions are token needed`))).toBeVisible();
  const snapshot = await page.request.get("/api/snapshot", { timeout: 30_000 });
  const data = await snapshot.json();
  const task = data.tasks.find((item: { id?: string }) => item.id === taskId);
  expect(task?.status).toBe("backlog");

  await access.locator("summary").click();
  const lockNotice = access.locator(".board-access-popover");
  await lockNotice.getByPlaceholder("action token").fill(token);
  await lockNotice.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("board actions: token needed")).toHaveCount(0);

  await source.scrollIntoViewIfNeeded();
  const retrySourceBox = await source.boundingBox();
  const retryTargetBox = await target.boundingBox();
  expect(retrySourceBox).toBeTruthy();
  expect(retryTargetBox).toBeTruthy();
  await page.mouse.move(
    retrySourceBox!.x + retrySourceBox!.width / 2,
    retrySourceBox!.y + Math.min(retrySourceBox!.height / 2, 28),
  );
  await page.mouse.down();
  await page.mouse.move(
    retrySourceBox!.x + retrySourceBox!.width / 2 + 24,
    retrySourceBox!.y + Math.min(retrySourceBox!.height / 2, 28) + 12,
    { steps: 5 },
  );
  await page.mouse.move(
    retryTargetBox!.x + retryTargetBox!.width / 2,
    retrySourceBox!.y + Math.min(retrySourceBox!.height / 2, 28),
    { steps: 20 },
  );
  await page.mouse.up();
  await expect.poll(async () => {
    const nextSnapshot = await page.request.get("/api/snapshot", { timeout: 30_000 });
    const nextData = await nextSnapshot.json();
    const nextTask = nextData.tasks.find((item: { id?: string }) => item.id === taskId);
    return nextTask?.status ?? "";
  }, { timeout: 45_000 }).toBe("in_progress");
});

test("moves a board card by drag and drop through the controlled action path", async ({ page }) => {
  test.setTimeout(180_000);
  test.skip(!token, "ZF_WEB_ACTION_TOKEN_FOR_TEST is required for board mutation E2E");
  const title = `Drag move ${Date.now()}`;
  const created = await page.request.post("/api/actions/create-task", {
    data: { title, source: "playwright" },
    headers: { "X-ZF-Web-Token": token },
  });
  expect(created.ok()).toBeTruthy();
  const taskId = String((await created.json()).task_id);

  await page.addInitScript((value) => {
    window.localStorage.setItem("zf.webActionToken", value);
  }, token);
  await page.goto("/?page=board");
  await expectWorkbenchLoaded(page);
  await expect(page.getByRole("group", { name: "Task view" })).toBeVisible();
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByLabel("Signal", { exact: true }).selectOption("all");

  const source = page.locator(".task-card").filter({ hasText: title }).first();
  const target = page.locator('.board-column[data-column-id="in_progress"]');
  await expect(target).toBeVisible();
  await source.scrollIntoViewIfNeeded();
  await expect(source).toBeVisible();

  const sourceBox = await source.boundingBox();
  const targetBox = await target.boundingBox();
  expect(sourceBox).toBeTruthy();
  expect(targetBox).toBeTruthy();
  await page.mouse.move(
    sourceBox!.x + sourceBox!.width / 2,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28),
  );
  await page.mouse.down();
  await page.mouse.move(
    sourceBox!.x + sourceBox!.width / 2 + 24,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28) + 12,
    { steps: 5 },
  );
  await page.mouse.move(
    targetBox!.x + targetBox!.width / 2,
    sourceBox!.y + Math.min(sourceBox!.height / 2, 28),
    { steps: 20 },
  );
  await page.mouse.up();

  await expect.poll(async () => {
    const detail = await page.request.get(`/api/tasks/${taskId}`, { timeout: 30_000 });
    const data = await detail.json();
    return data.task?.status ?? "";
  }, { timeout: 45_000 }).toBe("in_progress");
  await page.goto("/?page=board");
  await expectWorkbenchLoaded(page);
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByLabel("Signal", { exact: true }).selectOption("all");
  await page.getByLabel("Search tasks", { exact: true }).fill(title);
  await expect(
    page.locator('.board-column[data-column-id="in_progress"] .task-card').filter({ hasText: title }),
  ).toBeVisible({ timeout: 60_000 });
});

test("New task label has readable contrast in every workbench theme", async ({ page }) => {
  await page.goto("/?page=board&view=board");
  const button = page.getByRole("button", { name: "New task", exact: true });
  await expect(button).toBeVisible();
  const results = await button.evaluate((element) => {
    const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const luminance = (css: string) => {
      canvas.fillStyle = css;
      canvas.fillRect(0, 0, 1, 1);
      const [r, g, b] = Array.from(canvas.getImageData(0, 0, 1, 1).data).map((byte) => {
        const value = byte / 255;
        return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const root = document.documentElement;
    root.dataset.motion = "reduce";
    const samples = [];
    for (const theme of ["light", "dark"]) {
      for (const accent of ["indigo", "blue", "violet", "teal", "rose", "graphite"]) {
        root.dataset.theme = theme;
        root.dataset.accent = accent;
        element.getAnimations().forEach((animation) => animation.finish());
        const style = getComputedStyle(element);
        const a = luminance(style.color);
        const b = luminance(style.backgroundColor);
        samples.push({ theme, accent, ratio: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05) });
      }
    }
    return samples;
  });
  for (const { theme, accent, ratio } of results) {
    expect(ratio, theme + "/" + accent).toBeGreaterThanOrEqual(4.5);
  }
});
