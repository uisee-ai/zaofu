import { expect, test, type Page } from "@playwright/test";

async function refreshWorkspace(page: Page) {
  const connection = page.getByRole("button", { name: /Workspace connection/ });
  await connection.click();
  const panel = page.getByRole("region", { name: "Dashboard data status" });
  await panel.getByRole("button", { name: /^(Refresh workspace|Retry connection)$/ }).click();
  await connection.click();
  await expect(panel).toHaveCount(0);
}

function snapshot(project: string, title = `Task ${project}`) {
  return { seq: 10, generated_at: "2026-10-26T00:00:00Z", project: { project_id: project, name: project, root: "/fixture", state_dir: "/fixture/state" },
    tasks: [{ id: `TASK-${project}`, title, status: "in_progress", assigned_to: "dev-1", retry_count: 0, priority: 2, kanban_column: "in_progress" }],
    archive_tasks: [], features: [], delivery_features: [], traces: [], fanouts: [], channels: [], agents: [], roles: [], workdirs: [], workers: [], runs: [], active_runs: [],
    cost: { total_usd: 0.00000123, input_tokens: 123456789, output_tokens: 3 }, skills: {},
    runtime: { live: false, web_session: { mode: "read_only" }, actions: { mutation_enabled: false, allowed: [] }, sessions: {}, workdirs: {} } };
}
const projects = ["a", "b"].map(project_id => ({ project_id, name: project_id, root: "/fixture", can_open_board: true, lifecycle: { initialized: true, can_open_board: true } }));

function taskBootstrap(project: string) {
  return { project_id: project, source: "TaskStore", derived_state: "pending",
    tasks: snapshot(project, `Stored ${project}`).tasks, archive_tasks: [] };
}

async function mockApi(page: Page) {
  await page.route(/^http:\/\/[^/]+\/api\//, async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/workspace/projects") return route.fulfill({ json: { items: projects, active_project_id: "a" } });
    if (path === "/api/workspace/onboarding") return route.fulfill({ json: { completed: true, skipped: true, backends: [] } });
    if (path === "/api/web-session") return route.fulfill({ json: { mode: "read_only" } });
    if (path.endsWith("/stream")) return route.fulfill({ contentType: "text/event-stream", body: ": fixture\n\n" });
    if (path.endsWith("/health/summary")) return route.fulfill({ json: { seq: 10, runtime_state: "stopped", active: 1, blocked: 0, projection: { state: "ready" } } });
    if (path.endsWith("/snapshot/board")) return route.fulfill({ json: snapshot(path.split("/")[3]) });
    if (path.endsWith("/snapshot/light")) return route.fulfill({ json: snapshot(path.split("/")[3]) });
    if (path.endsWith("/overview-pulse")) return route.fulfill({ json: { schema_version: "overview-pulse.v1", run_pulse: { events_per_bucket: [], loop: {}, sessions: {} }, task_flow: null, attention: null, why_not: null } });
    return route.fulfill({ json: { ok: true, items: [], summary: { task_count: 0, total: 0 } } });
  });
}

async function installMetricStream(page: Page) {
  await page.addInitScript(() => {
    const streams: { onmessage: ((event: MessageEvent) => void) | null }[] = [];
    (window as any).__pushMetricEvent = (seq: number) => streams.forEach(s => s.onmessage?.(new MessageEvent("message", {
      data: JSON.stringify({ id: `event-${seq}`, seq, type: "worker.progress", actor: "dev-a", payload: {} }),
    })));
    (window as any).EventSource = class {
      onmessage = null; onerror = null; onopen: (() => void) | null = null;
      constructor() { streams.push(this); setTimeout(() => this.onopen?.(), 0); }
      addEventListener() {} close() { const i = streams.indexOf(this); if (i >= 0) streams.splice(i, 1); }
    };
  });
}

function monitoring(project = "a", seq = 10, tokens = 123456) {
  return { project_id: project, source_seq: seq, source_version: `v${seq}`, status: "ready",
    generated_at: "2026-10-27T01:00:00Z", agents: [{
      instance_id: `dev-${project}`, parent_role: "dev", role_type: "dev", backend: "codex",
      state: "running", skills: [], cost: { usd: 0.123456789, input_tokens: tokens, output_tokens: 7, entries: 1 },
    }], agent_live: { tasks: [] }, agent_cockpit: { workers: [], summary: { workers: 1, stuck: 0, silent: 0 } },
    cost: { total_usd: 0.123456789, per_role: {} }, metrics_snapshot: {}, fleet_stats: { role_efficiency: [] } };
}

test("Board shows stored tasks while the complete projection is pending, then replaces them", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/projects/a/snapshot/board", async route => {
    await pending;
    await route.fulfill({ json: snapshot("a", "Complete a") }).catch(() => {});
  });
  await page.route("**/projects/a/board-tasks", route => route.fulfill({ json: taskBootstrap("a") }));
  try {
    await page.goto("/?project=a&page=board");
    await expect(page.locator(".board-grid")).toContainText("Stored a");
    await expect(page.getByTestId("board-tasks-loading-details")).toBeVisible();
    await expect(page.getByLabel("Project", { exact: true }).locator("option")).toHaveCount(2);
    release();
    await expect(page.locator(".board-grid")).toContainText("Complete a");
    await expect(page.locator(".board-grid")).not.toContainText("Stored a");
    await expect(page.getByTestId("board-tasks-loading-details")).toHaveCount(0);
  } finally { release(); }
});

test("Board displays derived card state before the other resources without enabling actions", async ({ page }) => {
  await mockApi(page);
  const writes: string[] = [];
  page.on("request", request => { if (request.method() === "POST" && /\/action/.test(request.url())) writes.push(request.url()); });
  let releaseCards!: () => void;
  let releaseSnapshot!: () => void;
  const cards = new Promise<void>(resolve => { releaseCards = resolve; });
  const complete = new Promise<void>(resolve => { releaseSnapshot = resolve; });
  await page.route("**/projects/a/board-tasks", route => route.fulfill({ json: taskBootstrap("a") }));
  await page.route("**/projects/a/board-cards", async route => {
    await cards;
    await route.fulfill({ json: { ...taskBootstrap("a"), source: "projection",
      tasks: snapshot("a", "Derived a").tasks, read_projection: { state: "ready" } } }).catch(() => {});
  });
  await page.route("**/projects/a/snapshot/board", async route => {
    await complete;
    await route.fulfill({ json: snapshot("a", "Complete a") }).catch(() => {});
  });
  try {
    await page.goto("/?project=a&page=board");
    await expect(page.locator(".board-grid")).toContainText("Stored a");
    releaseCards();
    await expect(page.locator(".board-grid")).toContainText("Derived a");
    await expect(page.getByTestId("board-tasks-loading-details")).toContainText(/任务状态|Task status loaded/);
    const card = await page.locator('.task-card[data-task-id="TASK-a"]').boundingBox();
    const target = await page.locator('.board-column[data-column-id="ready"]').boundingBox();
    expect(card).not.toBeNull(); expect(target).not.toBeNull();
    await page.mouse.move(card!.x + 10, card!.y + 10);
    await page.mouse.down();
    await page.mouse.move(target!.x + 10, target!.y + 80, { steps: 5 });
    await page.mouse.up();
    await expect(page.getByText(/Cannot move TASK-a/)).toBeVisible();
    expect(writes).toEqual([]);
    releaseSnapshot();
    await expect(page.locator(".board-grid")).toContainText("Complete a");
    await expect(page.getByTestId("board-tasks-loading-details")).toHaveCount(0);
  } finally { releaseCards(); releaseSnapshot(); }
});

test("Board keeps the last derived card generation through errors and refreshes it", async ({ page }) => {
  await page.clock.install();
  await mockApi(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let revision = 1;
  let fail = false;
  let reads = 0;
  await page.route("**/projects/a/snapshot/board", async route => {
    await pending;
    await route.fulfill({ json: snapshot("a") }).catch(() => {});
  });
  await page.route("**/projects/a/board-cards", route => {
    reads++;
    return fail ? route.fulfill({ status: 503, json: { status: "unavailable" } })
      : route.fulfill({ json: { ...taskBootstrap("a"), source: "projection",
        tasks: snapshot("a", `Derived revision ${revision}`).tasks, read_projection: { state: "ready" } } });
  });
  try {
    await page.goto("/?project=a&page=board");
    await expect(page.locator(".board-grid")).toContainText("Derived revision 1");
    fail = true;
    await page.clock.fastForward(5100);
    await expect.poll(() => reads).toBeGreaterThan(1);
    await expect(page.locator(".board-grid")).toContainText("Derived revision 1");
    await expect(page.getByTestId("board-tasks-loading-details")).toContainText(/上次结果|Showing the previous result/);
    fail = false; revision = 2;
    await page.clock.fastForward(5100);
    await expect(page.locator(".board-grid")).toContainText("Derived revision 2");
  } finally { release(); }
});

test("Board rejects a derived card response from a previous project", async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => localStorage.setItem("zf.activeProjectId", "a"));
  let release!: () => void;
  let started = false;
  const pending = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/snapshot/board", route => route.fulfill({ status: 503, json: { status: "unavailable" } }));
  await page.route("**/projects/a/board-cards", async route => {
    started = true; await pending;
    await route.fulfill({ json: { ...taskBootstrap("a"), source: "projection",
      tasks: snapshot("a", "Derived a").tasks, read_projection: { state: "ready" } } }).catch(() => {});
  });
  await page.route("**/projects/b/board-cards", route => route.fulfill({ json: {
    ...taskBootstrap("b"), source: "projection", tasks: snapshot("b", "Derived b").tasks,
    read_projection: { state: "ready" },
  } }));
  try {
    await page.goto("/?page=board");
    await expect.poll(() => started).toBe(true);
    await page.getByLabel("Project", { exact: true }).selectOption("b");
    await page.getByRole("button", { name: "Tasks", exact: true }).click();
    await expect(page.locator(".board-grid")).toContainText("Derived b");
    release();
    await expect(page.locator(".board-grid")).not.toContainText("Derived a");
  } finally { release(); }
});

test("Board preserves stored tasks on projection errors and rejects late bootstrap from another project", async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => localStorage.setItem("zf.activeProjectId", "a"));
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  let started = false;
  await page.route("**/snapshot/board", route => route.fulfill({ status: 503, json: { detail: "warming up" } }));
  await page.route("**/projects/a/board-tasks", async route => {
    started = true; await pending;
    await route.fulfill({ json: taskBootstrap("a") }).catch(() => {});
  });
  await page.route("**/projects/b/board-tasks", route => route.fulfill({ json: taskBootstrap("b") }));
  try {
    await page.goto("/?page=board");
    await expect.poll(() => started).toBe(true);
    await page.getByLabel("Project", { exact: true }).selectOption("b");
    await page.getByRole("button", { name: "Tasks", exact: true }).click();
    await expect(page.locator(".board-grid")).toContainText("Stored b");
    release();
    await refreshWorkspace(page);
    await expect(page.locator(".board-grid")).toContainText("Stored b");
    await expect(page.locator(".board-grid")).not.toContainText("Stored a");
    await expect(page.getByTestId("board-tasks-loading-details")).toBeVisible();
  } finally { release(); }
});

test("Agents shows unknown while loading and completes all metrics without detail requests", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const details: string[] = [];
  page.on("request", r => { if (/\/(agents|agent-live|agent-cockpit)$/.test(r.url())) details.push(r.url()); });
  await page.route("**/projects/a/agent-monitoring", async route => {
    await pending; await route.fulfill({ json: monitoring() }).catch(() => {});
  });
  try {
    await page.goto("/?project=a&page=agents");
    const cards = page.locator(".agent-fleet-summary-grid");
    await expect(cards).toHaveAttribute("aria-busy", "true");
    await expect(cards).not.toContainText("0 stuck");
    await expect(cards).toContainText("Loading");
    release();
    await expect(cards).toHaveAttribute("data-metrics-ready", "true");
    await expect(page.locator(".fleet-agent-open strong").filter({ hasText: /^dev-a$/ })).toBeVisible();
    await expect(cards).toContainText("0 stuck");
    expect(details).toEqual([]);
  } finally { release(); }
});

test("Agents refreshes on SSE and preserves the previous reading on errors", async ({ page }) => {
  await mockApi(page);
  await installMetricStream(page);
  let seq = 10;
  let fail = false;
  await page.route("**/projects/a/agent-monitoring", route => fail
    ? route.fulfill({ status: 503, json: { detail: "source changing" } })
    : route.fulfill({ json: monitoring("a", seq, seq * 1000) }));
  await page.goto("/?project=a&page=agents");
  const cards = page.locator(".agent-fleet-summary-grid");
  await expect(cards).toHaveAttribute("data-source-seq", "10");
  seq = 11;
  await page.evaluate(() => (window as any).__pushMetricEvent(11));
  await expect(cards).toHaveAttribute("data-source-seq", "11");
  fail = true;
  await page.evaluate(() => (window as any).__pushMetricEvent(12));
  await expect(page.getByRole("alert")).toContainText("Metrics refresh failed");
  await expect(cards).toHaveAttribute("data-source-seq", "11");
  await expect(cards).toHaveAttribute("data-metrics-ready", "false");
  fail = false; seq = 13;
  await page.evaluate(() => (window as any).__pushMetricEvent(13));
  await expect(cards).toHaveAttribute("data-source-seq", "13");
  await expect(cards).toHaveAttribute("data-metrics-ready", "true");
});

test("Agents rejects a late response from the previous project", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  let started = false;
  await page.route("**/projects/a/agent-monitoring", async route => {
    started = true; await delayed;
    await route.fulfill({ json: monitoring("a") }).catch(() => {});
  });
  await page.route("**/projects/b/agent-monitoring", route => route.fulfill({ json: monitoring("b", 20) }));
  try {
    await page.goto("/?project=a&page=agents");
    await expect.poll(() => started).toBe(true);
    await page.getByLabel("Project", { exact: true }).selectOption("b");
    await page.getByRole("button", { name: "Agent Monitor", exact: true }).click();
    await expect(page.locator(".agent-fleet-summary-grid")).toHaveAttribute("data-source-seq", "20");
    release();
    await expect(page.locator(".fleet-agent-open strong").filter({ hasText: /^dev-b$/ })).toBeVisible();
    await expect(page.locator(".fleet-agent-open strong").filter({ hasText: /^dev-a$/ })).toHaveCount(0);
  } finally { release(); }
});

test("Board displays before workspace and health, and late health cannot restore an old snapshot", async ({ page }) => {
  await mockApi(page);
  let releaseWorkspace!: () => void;
  let releaseHealth!: () => void;
  const workspace = new Promise<void>(resolve => { releaseWorkspace = resolve; });
  const health = new Promise<void>(resolve => { releaseHealth = resolve; });
  let workspaceStarted = false;
  let revision = 1;
  const snapshotPaths: string[] = [];
  page.on("request", req => { if (req.url().includes("/snapshot/")) snapshotPaths.push(new URL(req.url()).pathname); });
  await page.route("**/api/workspace/projects", async route => {
    workspaceStarted = true;
    await workspace;
    await route.fulfill({ json: { items: projects, active_project_id: "a" } }).catch(() => {});
  });
  await page.route("**/health/summary", async route => {
    await health;
    await route.fulfill({ json: { seq: 10, active: 1, blocked: 0, runtime_state: "stopped", projection: { state: "ready" } } }).catch(() => {});
  });
  await page.route("**/snapshot/board", route => route.fulfill({ json: snapshot("a", `Revision ${revision}`) }));
  try {
    await page.goto("/?project=a&page=board");
    await expect(page.locator(".board-grid")).toContainText("Revision 1");
    await expect.poll(() => workspaceStarted).toBe(true);
    await expect(page.getByText("Loading board…", { exact: true })).toHaveCount(0);
    releaseWorkspace();
    revision = 2;
    await refreshWorkspace(page);
    await expect(page.locator(".board-grid")).toContainText("Revision 2");
    releaseHealth();
    await page.getByRole("button", { name: /Workspace connection/ }).click();
    await expect(page.getByRole("region", { name: "Dashboard data status" })).toContainText("1 active");
    await expect(page.locator(".board-grid")).toContainText("Revision 2");
    expect(snapshotPaths.every(path => path.endsWith("/snapshot/board"))).toBe(true);
  } finally { releaseWorkspace(); releaseHealth(); }
});

test("project switch and delayed Board refresh keep the current project's task", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  let hold = false;
  let seen = false;
  await page.route("**/projects/a/snapshot/board", async route => {
    if (hold) { seen = true; await held; }
    await route.fulfill({ json: snapshot("a") }).catch(() => {});
  });
  try {
    await page.goto("/?project=a&page=board");
    await expect(page.locator(".board-grid")).toContainText("Task a");
    await expect(page.getByLabel("Project", { exact: true })).toHaveValue("a");
    hold = true;
    await refreshWorkspace(page);
    await expect.poll(() => seen).toBe(true);
    await page.getByLabel("Project", { exact: true }).selectOption("b");
    await page.getByRole("button", { name: "Tasks", exact: true }).click();
    await expect(page.locator(".board-grid")).toContainText("Task b");
    release();
    await page.evaluate(() => new Promise(requestAnimationFrame));
    await expect(page.locator(".board-grid")).not.toContainText("Task a");
  } finally { release(); }
});

test("Board resolves a removed persisted project before requesting its snapshot", async ({ page }) => {
  await mockApi(page);
  await page.addInitScript(() => localStorage.setItem("zf.activeProjectId", "removed"));
  const snapshots: string[] = [];
  page.on("request", req => { if (req.url().includes("/snapshot/")) snapshots.push(req.url()); });
  await page.goto("/?page=board");
  await expect(page.locator(".board-grid")).toContainText("Task a");
  await expect(page.getByLabel("Project", { exact: true })).toHaveValue("a");
  expect(snapshots.length).toBeGreaterThan(0);
  expect(snapshots.every(url => url.includes("/projects/a/snapshot/board"))).toBe(true);
});

test("Overview keeps its summary cards while using the body-free task snapshot", async ({ page }) => {
  await mockApi(page);
  const paths: string[] = [];
  page.on("request", req => { if (req.url().includes("/snapshot/")) paths.push(new URL(req.url()).pathname); });
  await page.goto("/?project=a&page=project");
  await expect(page.locator(".overview-metrics .workspace-stat")).toHaveCount(5);
  await expect(page.locator(".workspace-tools").getByRole("button")).toHaveCount(2);
  await expect(page.locator(".workspace-tools .lucide-refresh-cw")).toHaveCount(0);
  await expect(page.locator(".overview-metrics .workspace-stat").filter({ hasText: "Work Queue" }).locator("strong")).toHaveText("1");
  expect(paths.length).toBeGreaterThan(0);
  expect(paths.every(path => path.endsWith("/snapshot/board"))).toBe(true);
});

test("stream gap reloads the Board summary and reconnects at the recovered cursor", async ({ page }) => {
  await mockApi(page);
  let recovered = false;
  const streamUrls: string[] = [];
  const snapshots: string[] = [];
  page.on("request", req => { if (req.url().includes("/snapshot/")) snapshots.push(req.url()); });
  await page.route("**/projects/a/events?*", route => {
    recovered = true;
    return route.fulfill({ json: { items: [], current_seq: 42 } });
  });
  await page.route("**/projects/a/snapshot/board", route => route.fulfill({ json: snapshot("a", recovered ? "Recovered task" : "Initial task") }));
  await page.route("**/projects/a/stream*", route => {
    streamUrls.push(route.request().url());
    return route.fulfill({ contentType: "text/event-stream", body: streamUrls.length === 1
      ? 'event: stream.gap\ndata: {"type":"stream.gap","seq":11}\n\n'
      : ": fixture\n\n" });
  });
  await page.goto("/?project=a&page=board");
  await expect(page.locator(".board-grid")).toContainText("Recovered task");
  await expect.poll(() => streamUrls.some(url => new URL(url).searchParams.get("cursor") === "42")).toBe(true);
  expect(snapshots.every(url => url.includes("/snapshot/board"))).toBe(true);
});

test("Observability keeps its metrics and refreshes through its scoped snapshot", async ({ page }) => {
  await mockApi(page);
  const paths: string[] = [];
  const errors: string[] = [];
  const panelPaths: string[] = [];
  page.on("request", request => { if (/\/(integration-queue|repair-actions|task-pipeline)(\?|$)/.test(request.url())) panelPaths.push(new URL(request.url()).pathname); });
  let revision = 1;
  page.on("pageerror", error => errors.push(String(error)));
  page.on("request", request => { if (request.url().includes("/snapshot")) paths.push(new URL(request.url()).pathname); });
  await page.route("**/snapshot/observability", route => route.fulfill({ json: {
    ...snapshot("a"), tasks: [], archive_tasks: [],
    traces: Array.from({ length: revision }, (_, index) => ({ trace_id: `trace-${index}`, event_count: 42, first_seq: 1, last_seq: 42, task_ids: [], actors: [] })),
    runs: [{ run_id: "run1" }], active_runs: [],
    fanouts: [{ fanout_id: "fanout1" }],
    agents: [{ instance_id: "dev-1", context_usage_ratio: 0.25 }],
  } }));
  await page.goto("/?project=a&page=events");
  const traceCount = page.locator(".projection-summary-card").filter({ hasText: "Traces" }).locator("strong");
  await expect(traceCount).toHaveText("1");
  await expect(page.locator(".projection-summary-grid")).toContainText("25%");
  revision = 2;
  await expect(page.locator(".workspace-tools")).not.toContainText(/synced|Workspace connected|Reconnecting/i);
  await expect(page.locator(".workspace-tools").getByRole("button")).toHaveCount(2);
  await refreshWorkspace(page);
  await expect(traceCount).toHaveText("2");
  await expect(page.locator(".projection-summary-card")).toHaveCount(6);
  expect(paths.length).toBeGreaterThanOrEqual(2);
  expect(paths.every(path => path.endsWith("/snapshot/observability"))).toBe(true);
  expect(panelPaths).toEqual([]);
  await page.getByRole("button", { name: /^Integration/ }).click();
  await expect.poll(() => panelPaths.some(path => path.endsWith("/integration-queue"))).toBe(true);
  expect(panelPaths.every(path => path.endsWith("/integration-queue"))).toBe(true);
  expect(errors).toEqual([]);
});

test("first SQLite generation stays loading until ready, without a fake empty Board", async ({ page }) => {
  await mockApi(page);
  let ready = false;
  await page.route("**/projects/a/snapshot/board", route => route.fulfill(ready
    ? { json: { ...snapshot("a"), read_projection: { state: "ready", generated_at_epoch: 1_790_000_000 } } }
    : { status: 202, json: { read_projection: { state: "building" } } }));
  await page.goto("/?project=a&page=board");
  await expect(page.getByText("Loading board…", { exact: true })).toBeVisible();
  await expect(page.locator(".board-grid .task-card")).toHaveCount(0);
  ready = true;
  await expect(page.locator(".board-grid")).toContainText("Task a");
});

test("stale SQLite generation updates quietly without an event seq change", async ({ page }) => {
  await mockApi(page);
  let ready = false;
  await page.route("**/projects/a/snapshot/board", route => route.fulfill({ json: {
    ...snapshot("a", ready ? "Updated projection" : "Previous projection"),
    read_projection: { state: ready ? "ready" : "refreshing", generated_at_epoch: 1_790_000_000 },
  } }));
  await page.goto("/?project=a&page=board");
  await expect(page.locator(".board-grid")).toContainText("Previous projection");
  await expect(page.getByText(/正在更新数据|当前显示上次结果|数据截至/)).toHaveCount(0);
  ready = true;
  await expect(page.locator(".board-grid")).toContainText("Updated projection");
  await expect(page.getByText("正在更新数据", { exact: false })).toHaveCount(0);
});

test("projection errors remain visible without stale-result timestamps", async ({ page }) => {
  await mockApi(page);
  await page.route("**/projects/a/snapshot/board", route => route.fulfill({ json: {
    ...snapshot("a"), read_projection: { state: "error", generated_at_epoch: 1_790_000_000 },
  } }));
  await page.goto("/?project=a&page=board");
  await expect(page.getByText("数据更新失败。", { exact: true })).toBeVisible();
  await expect(page.getByText(/保留上次结果|数据截至/)).toHaveCount(0);
});

test("ready projection refreshes clock-derived values without new events", async ({ page }) => {
  await page.clock.install();
  await mockApi(page);
  let changed = false;
  await page.route("**/projects/a/snapshot/board", route => route.fulfill({ json: {
    ...snapshot("a", changed ? "Clock refreshed" : "Initial clock"),
    read_projection: { state: "ready", generated_at_epoch: 1_790_000_000 },
  } }));
  await page.goto("/?project=a&page=board");
  await expect(page.locator(".board-grid")).toContainText("Initial clock");
  changed = true;
  await page.clock.fastForward(31_000);
  await expect(page.locator(".board-grid")).toContainText("Clock refreshed");
});


test("Traces refresh the index and selected details on SSE without losing values on errors", async ({ page }) => {
  await mockApi(page);
  await installMetricStream(page);
  let seq = 10;
  let fail = false;
  let spanReads = 0;
  const summary = () => ({ trace_id: "trace-live", first_seq: 1, last_seq: seq,
    first_ts: "2026-10-27T01:00:00Z", last_ts: "2026-10-27T01:02:00Z",
    duration_seconds: 120, event_count: seq, task_ids: ["TASK-a"], actors: ["dev-a"],
    backends: ["codex"], status: "running", last_type: "worker.progress" });
  await page.route("**/projects/a/traces?*", route => fail
    ? route.fulfill({ status: 503, json: { detail: "unavailable" } })
    : route.fulfill({ json: { items: [summary()], as_of_seq: seq, has_more: false, next_cursor: null } }));
  await page.route("**/projects/a/traces/trace-live?*", route => route.fulfill({ json: {
    ...summary(), schema_version: "trace-detail.v2", tasks: ["TASK-a"], timeline: [],
    empty: false, has_more: false, next_cursor: null, as_of_seq: seq,
  } }));
  await page.route("**/projects/a/traces/trace-live/spans?*", route => {
    spanReads++;
    return route.fulfill({ json: { schema_version: "trace-spans.v1", trace_id: "trace-live",
      items: [], span_count: 0, has_more: false, next_cursor: null, as_of_seq: seq,
      coverage: { status: "unobserved", reason: "No paired boundaries" },
    } });
  });
  await page.goto("/?project=a&page=traces");
  const index = page.getByRole("table", { name: "Trace index" });
  await expect(index.getByRole("cell", { name: "10", exact: true })).toBeVisible();
  seq = 11;
  await page.evaluate(() => (window as any).__pushMetricEvent(11));
  await expect(index.getByRole("cell", { name: "11", exact: true })).toBeVisible();
  fail = true;
  await page.evaluate(() => (window as any).__pushMetricEvent(12));
  await expect(page.getByRole("alert")).toContainText("Trace index unavailable");
  await expect(index.getByRole("cell", { name: "11", exact: true })).toBeVisible();
  fail = false; seq = 13;
  await page.evaluate(() => (window as any).__pushMetricEvent(13));
  await expect(index.getByRole("cell", { name: "13", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "trace-live", exact: true }).click();
  await expect(page.getByLabel("Trace summary")).toContainText("13 events");
  await expect.poll(() => spanReads).toBeGreaterThan(0);
  const previousSpanReads = spanReads;
  seq = 14;
  await page.evaluate(() => (window as any).__pushMetricEvent(14));
  await expect(page.getByLabel("Trace summary")).toContainText("14 events");
  await expect.poll(() => spanReads).toBeGreaterThan(previousSpanReads);
});

test("Features can read local links before the full board without paging through deliveries", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const task = { ...snapshot("a").tasks[0], contract: {
    work_item_kind: "feat", feature_id: "", source_key: "", parent_task_id: "",
  } };
  let deliveries = 0;
  page.on("request", request => { if (new URL(request.url()).pathname.endsWith("/deliveries")) deliveries++; });
  await page.route("**/projects/a/board-tasks?work_items=true", route => route.fulfill({
    json: { ...taskBootstrap("a"), features: [], tasks: [{ ...task, title: "Stored feature" }] },
  }));
  await page.route("**/projects/a/snapshot/board", async route => {
    await pending;
    await route.fulfill({
      json: { ...snapshot("a"), tasks: [{ ...task, title: "Updated feature" }] },
    }).catch(() => {});
  });
  try {
    await page.goto("/?project=a&page=features");
    await expect(page.locator(".wi-results")).toContainText("Stored feature");
    release();
    await expect(page.locator(".wi-results")).toContainText("Updated feature");
    expect(deliveries).toBe(0);
  } finally { release(); }
});

test("Workflow titles precede the live list and search reaches rows beyond the first page", async ({ page }) => {
  await mockApi(page);
  let release!: () => void;
  const pending = new Promise<void>(resolve => { release = resolve; });
  const rows = Array.from({ length: 105 }, (_, index) => ({
    request_id: "request-" + index, objective: "Live workflow " + index, status: "running",
  }));
  await page.route("**/projects/a/workflow-titles", route => route.fulfill({
    json: { derived_state: "pending", items: [{ request_id: rows[0].request_id, objective: "Stored title" }] },
  }));
  await page.route("**/projects/a/workflow-requests?observations=true", async route => {
    await pending;
    await route.fulfill({ json: { items: rows } }).catch(() => {});
  });
  await page.route("**/projects/a/workflow-archive", route => route.fulfill({ json: snapshot("a") }));
  try {
    await page.goto("/?project=a&page=workflows");
    await expect(page.locator(".wfi-row")).toContainText("Stored title");
    release();
    await expect(page.locator(".wfi-row")).toHaveCount(80);
    await page.locator(".wfi input[type=search]").fill("Live workflow 104");
    await expect(page.locator(".wfi-row")).toHaveCount(1);
    await expect(page.locator(".wfi-row")).toContainText("Live workflow 104");
  } finally { release(); }
});
