import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, uiTasks } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1390, height: 930 }, locale: "en-US" });
const path = "/?project=ui-review&page=";
const base = { project: "ui-review", connections: [], bindings: [], items: [], repositories: {}, audit: [], rules: [] };
const account = {
  provider: "github",
  id: "workspace",
  site: "https://github.com",
  identity: "operator",
  revision: 1,
  capabilities: ["issues", "git_read"],
  resources: [
    { id: "42", name: "org/app" },
    { id: "51", name: "org/api" },
  ],
  status: "connected",
  projects: [],
  auth: "token",
};
const binding = {
  id: "source",
  name: "org/app",
  connection: "workspace",
  resource: "42",
  status: "current",
  last_success: 1777777777,
  revision: 1,
  enabled: true,
  next_sync: 1777777999,
  filters: {},
  labels: {},
  types: {},
};
const bug = {
  provider: "github",
  key: "bug",
  binding: "source",
  qualified: "org/app#42",
  title: "Date picker is blank",
  state: "open",
  status: "Open",
  labels: ["bug"],
  assignee: "",
  revision: "2026-11-18T05:00:00Z",
  digest: "v1",
  remote_id: "44",
  identity: "operator",
  source: "org/app",
  link: {},
  kind: "bugfix",
  reason: "label",
  observed: 1777777777,
};
const feature = {
  ...bug,
  key: "feature",
  qualified: "org/app#43",
  title: "Add the week view",
  labels: ["enhancement"],
  kind: "feat",
  remote_id: "45",
};
const release = { id: "F-7", title: "Calendar workspace", status: "active", priority: 1 };
const linked = [
  {
    ...bug,
    assignee: "Rowan",
    link: { feature_id: "F-7", task_id: "UI-104", route: "IssueFlow", request_id: "req-4", run_id: "run-1" },
  },
  {
    ...feature,
    key: "linear",
    provider: "linear",
    qualified: "DES-42",
    binding: "linear",
    title: "Keyboard shortcuts",
    assignee: "Min",
    state: "closed",
    status: "Resolved",
    link: { feature_id: "F-7", task_id: "UI-105" },
  },
  feature,
  {
    ...bug,
    key: "jira",
    provider: "jira",
    qualified: "DES-9",
    binding: "jira",
    title: "Clarify first day of week",
    kind: "triage",
  },
  {
    ...feature,
    key: "gitlab",
    provider: "gitlab",
    qualified: "org/server#43",
    binding: "gitlab",
    title: "Calendar events API",
    link: { task_id: "UI-103" },
  },
  { ...feature, key: "running", qualified: "org/app#96", title: "Agenda view", link: { task_id: "UI-102" } },
  { ...feature, key: "design", qualified: "org/app#97", title: "Scheduling interactions", link: { task_id: "UI-101" } },
];
const sources = [binding, ...["linear", "jira", "gitlab"].map((id) => ({ ...binding, id, name: id }))];
async function install(
  page: Page,
  options: { ambiguous?: boolean; bound?: boolean; rich?: boolean; empty?: boolean; workflows?: boolean } = {},
) {
  const { errors, writes } = await installUiFixture(page, {
    snapshot: options.rich
      ? {
          features: [release],
          tasks: uiTasks.map((t) =>
            t.id === "UI-101" ? { ...t, workflow_phase: "design", status: "in_progress" } : t,
          ),
        }
      : options.workflows
        ? { tasks: [], archive_tasks: [{ ...uiTasks[4], task_card: {
            lifecycle: { canonical_status: "done", display_status: "done", effective_terminal: true, outcome: "success" },
            owner: { actor_id: "dev", role: "dev" },
            execution: { workflow_run_id: "issue-run-4", request_id: "request-4", state: "completed" },
          } }] }
      : options.empty
        ? { tasks: [] }
        : undefined,
  });
  await page.route("**/ui-review/deliveries?**", (route) =>
    route.fulfill({
      json: {
        project_id: "ui-review",
        items: [],
        has_more: false,
      },
    }),
  );
  const actions: string[] = [];
  let bound = options.bound;
  await page.route(/\/projects\/ui-review\/integrations$/, async (route) => {
    const req = route.request();
    const json = (value: unknown) => route.fulfill({ json: value });
    if (req.method() === "GET")
      return json({
        ...base,
        connections: [account],
        bindings: options.rich ? sources : bound ? [binding] : [],
        items: options.rich ? linked : bound ? [bug, feature] : [],
      });
    const body = req.postDataJSON();
    actions.push(body.operation);
    switch (body.operation) {
      case "git-catalog":
        return json({
          policy: "local",
          keys: [],
          remotes: account.resources.slice(0, options.ambiguous ? 2 : 1).map((r) => ({
            alias: r.name,
            path: r.name,
            direction: "pull",
            transport: "https",
            matches: [{ connection: "workspace", resource: r.id }],
          })),
        });
      case "preview":
        return json({
          project: base.project,
          resource: account.resources.find((r) => r.id === body.resource)?.name,
          sample: [{ ...bug, included: true }],
        });
      case "bind":
        bound = true;
        return json(binding);
      case "detail":
        return json({
          description: "Observed on Friday",
          comments: [],
          changes: options.rich
            ? [
                {
                  repository: "org/app",
                  number: "37",
                  status: "open",
                  branch: "calendar",
                  title: "Calendar change",
                  url: "https://example.org/change",
                },
              ]
            : [],
          routes: [],
          dirty: false,
        });
      default:
        return route.abort();
    }
  });
  return { errors, actions, writes };
}

for (const ambiguous of [true, false]) {
  test(
    "Settings requires a reviewed source " + (ambiguous ? "with several matches" : "with one match"),
    async ({ page }) => {
      const { actions, errors } = await install(page, { ambiguous });
      await page.goto(path + "settings&settings=integrations");
      await page.getByRole("button", { name: "Add source" }).click();
      const picker = page.getByLabel("Repository, team or project");
      await expect.poll(() => actions.includes("git-catalog")).toBe(true);
      await expect(picker).toHaveValue(ambiguous ? "" : "42");
      if (ambiguous) await picker.selectOption("42");
      await page.getByRole("button", { name: "Preview issues" }).click();
      await expect(page.getByText(/org\/app#42/)).toBeVisible();
      expect(actions).not.toContain("bind");
      await page.getByRole("button", { name: "Confirm and sync" }).click();
      await expect(page.getByRole("button", { name: "Sync now" })).toBeVisible();
      expect(actions.filter((op) => op === "bind")).toHaveLength(1);
      expect(errors).toEqual([]);
    },
  );
}

test("Issues and Features retain local work and never start delivery during browsing", async ({ page }) => {
  const { actions, errors } = await install(page, { bound: true });
  await page.goto(path + "issues");
  const rows = page.locator(".ix-work-row");
  await page.getByRole("button", { name: /Standalone tasks/ }).click();
  await expect(rows.filter({ hasText: "UI-101" })).toBeVisible();
  await page.locator(".wi-quick").getByRole("button", { name: "All", exact: true }).click();
  await rows.filter({ hasText: bug.title }).click();
  await expect(page.getByText("Observed on Friday")).toBeVisible();
  await page.getByPlaceholder("Key, title or URL").fill("org/app#43");
  await expect(rows).toHaveCount(1);
  await page.goto(path + "features");
  await expect(rows.filter({ hasText: feature.title })).toBeVisible();
  await expect(rows.filter({ hasText: bug.title })).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.locator(".ix-work").evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  expect(actions).toEqual(["detail"]);
  expect(errors).toEqual([]);
});

async function capture(page: Page, name: string) {
  if (process.env.ZF_WORK_SHOTS)
    await page.screenshot({ path: process.env.ZF_WORK_SHOTS + "/" + name + ".png", animations: "disabled" });
}

test("One rail entry, distinct feature progress, per-view search and a reversible child drilldown", async ({
  page,
}) => {
  const { errors, actions } = await install(page, { rich: true });
  await page.goto(path + "issues");
  const rail = page.getByRole("button", { name: "Work items", exact: true });
  const work = page.locator(".ix-work");
  const rows = work.locator(".ix-work-row");
  await expect(rail).toHaveAttribute("aria-current", "page");
  await expect(rows).toHaveCount(7);
  expect(await work.locator(".wi-results").evaluate((el) => el.getBoundingClientRect().bottom)).toBeGreaterThan(870);
  await capture(page, "list");
  await work.getByRole("button", { name: "Board", exact: true }).click();
  await expect(work.locator(".wi-board section")).toHaveCount(6);
  await capture(page, "board");
  await work.getByRole("button", { name: /^Needs attention/ }).click();
  await expect(rows).toHaveCount(2);
  await work.getByRole("searchbox").fill("org/app#42");
  await rows.click();
  await expect(work.getByText("Observed on Friday")).toBeVisible();
  await work.getByRole("button", { name: "Execution", exact: true }).click();
  await expect(work.getByText("Run · run-1")).toBeVisible();
  await expect(work.getByRole("link", { name: "req-4" })).toHaveAttribute("href", /page=workflows.*request=req-4/);
  await work.getByRole("button", { name: /Features 1/ }).click();
  await expect(page).toHaveURL(/page=features/);
  await expect(rail).toHaveAttribute("aria-current", "page");
  await expect(rows).toHaveCount(1);
  await expect(rows).toContainText(release.title);
  await expect(rows).toContainText("Closed 1/2");
  await expect(rows).toContainText("Succeeded 1/2");
  await work.getByRole("button", { name: "Filters", exact: true }).click();
  await work.getByRole("combobox", { name: "Source", exact: true }).selectOption("source");
  await expect(rows).toContainText("Closed 1/2");
  await rows.click();
  await expect(work.locator("aside .wi-related").first().locator("button")).toHaveCount(2);
  await capture(page, "goal");
  await work
    .locator("aside")
    .getByRole("button", { name: /Date picker/ })
    .click();
  await work.getByRole("button", { name: /Changes & evidence/ }).click();
  await expect(work.getByRole("link", { name: /Calendar change/ })).toBeVisible();
  await expect(work.getByText("No design or verification records yet")).toBeVisible();
  await work.getByRole("button", { name: "Back to parent" }).click();
  await expect(work.locator("aside")).toContainText(release.title);
  await work.getByRole("button", { name: /Issues 7/ }).click();
  await expect(page).toHaveURL(/page=issues/);
  await expect(work.getByRole("searchbox")).toHaveValue("org/app#42");
  await expect(work.locator(".wi-board")).toBeVisible();
  await expect(work.locator("aside")).toContainText(bug.title);
  await expect(work.getByText("Run · run-1")).toBeVisible();
  await work.getByRole("button", { name: /Features 1/ }).click();
  await expect(work.getByRole("combobox", { name: "Source", exact: true })).toHaveValue("source");
  await work.getByRole("button", { name: /Feature candidates/ }).click();
  await expect(rows.filter({ hasText: feature.title })).toBeVisible();
  await expect(rows.filter({ hasText: "Keyboard shortcuts" })).toHaveCount(0);
  expect(actions.every((op) => op === "detail")).toBe(true);
  expect(errors).toEqual([]);
});

test("Chinese board, mobile details and a quoted work item never send or submit automatically", async ({ page }) => {
  const { errors, writes, actions } = await install(page, { rich: true });
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN" })));
  await page.route("**/main-bot/overview*", (route) =>
    route.fulfill({
      json: {
        project_id: "ui-review",
        conversation_id: "kanban-agent:ui-review",
        default_thread_id: "calendar",
        threads: [],
        counts: {},
        child_activities: [],
        git_hooks: {},
      },
    }),
  );
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await expect(work.locator(".ix-work-row")).toHaveCount(7);
  await expect(work.getByRole("heading", { name: "工作项" })).toBeVisible();
  await capture(page, "list-zh");
  await work.getByRole("button", { name: "看板", exact: true }).click();
  await expect(work.locator(".wi-board")).toBeVisible();
  expect(await work.locator(".wi-results").evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await capture(page, "board-zh");
  await page.setViewportSize({ width: 390, height: 844 });
  await capture(page, "phone");
  await work.locator(".ix-work-row").filter({ hasText: bug.title }).click();
  await expect(work.getByText("Observed on Friday")).toBeVisible();
  expect(await work.locator(".wi-reader").evaluate((el) => el.getBoundingClientRect().height)).toBeGreaterThan(490);
  await capture(page, "phone-detail");
  expect(await work.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await work.getByRole("button", { name: "关闭", exact: true }).click();
  await work.getByRole("button", { name: "列表", exact: true }).click();
  await work.locator(".ix-work-row").filter({ hasText: bug.title }).click();
  await work.getByRole("button", { name: "与 AI 讨论" }).click();
  await expect(page).toHaveURL(/page=chat/);
  await expect(page.locator(".mb-chip-label").filter({ hasText: "工作项" })).toHaveAttribute("title", /org\/app#42/);
  expect(actions.every((op) => op === "detail")).toBe(true);
  expect(writes.filter((w) => w.path.includes("webchat"))).toEqual([]);
  expect(errors).toEqual([]);
});

test("Empty project links directly to Settings and new work opens Chat", async ({ page }) => {
  const { errors, actions } = await install(page, { empty: true });
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await expect(work.getByRole("link", { name: /Connect a source/ })).toHaveAttribute(
    "href",
    /project=ui-review.*page=settings.*settings=integrations/,
  );
  await capture(page, "empty");
  await work.getByRole("button", { name: "New in chat" }).click();
  await expect(page).toHaveURL(/page=chat/);
  expect(actions).toEqual([]);
  expect(errors).toEqual([]);
});

test("Paginated task membership uses the local status and preserves partial results on error", async ({ page }) => {
  const { errors } = await install(page, { rich: true });
  let broken = false;
  await page.route("**/ui-review/deliveries?**", (route) => {
    const url = new URL(route.request().url());
    expect(url.searchParams.get("detail")).toBe("execution");
    const second = url.searchParams.get("cursor") === "next";
    if (second && broken) return route.fulfill({ status: 503, json: { detail: "retry later" } });
    return route.fulfill({
      json: {
        project_id: "ui-review",
        items: second
          ? [{ id: "UI-106", feature_id: "F-7", status: "done" }]
          : [{ id: "UI-102", feature_id: "F-7", status: "done" }],
        has_more: !second,
        next_cursor: second ? "" : "next",
      },
    });
  });
  await page.goto(path + "features");
  const row = page.locator(".ix-work-row").filter({ hasText: release.title });
  await expect(row).toContainText("Succeeded 1/4");
  broken = true;
  await page.reload();
  await expect(page.getByText(/Some task links are unavailable/)).toBeVisible();
  await expect(row).toContainText("Succeeded 1/3");
  expect(errors).toEqual([]);
});

test("Changing detail tabs keeps edits. A prepared request needs a separate confirmation", async ({ page }) => {
  const { errors } = await install(page, { bound: true });
  const operations: string[] = [];
  let prepared = false;
  const request = { request_id: "manual-review", accepted: bug.digest, route: "IssueFlow" };
  await page.route("**/ui-review/integrations", (route) => {
    const req = route.request();
    if (req.method() === "GET")
      return route.fulfill({
        json: {
          ...base,
          connections: [account],
          bindings: [binding],
          items: [{ ...bug, link: prepared ? request : {} }],
        },
      });
    const body = req.postDataJSON();
    operations.push(body.operation);
    if (body.operation === "detail")
      return route.fulfill({
        json: {
          description: "Friday",
          routes: [{ id: "IssueFlow", kind: "issue" }],
          comments: [],
          changes: [],
          reviewed: prepared
            ? { route: "IssueFlow", objective: "Repair dates", scope: ["calendar"], acceptance: ["Pick a date"] }
            : undefined,
        },
      });
    if (body.operation === "prepare") {
      expect(body.objective).toBe("Repair dates");
      prepared = true;
      return route.fulfill({ json: request });
    }
    return route.fulfill({ json: { status: "submitted" } });
  });
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await work.locator(".ix-work-row").click();
  const details = work.locator("aside");
  await details.getByText("Prepare workflow", { exact: true }).click();
  await details.locator("details[open]").getByLabel("Reviewed objective").fill("Repair dates");
  await details.getByRole("button", { name: "Execution", exact: true }).click();
  await details.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(details.locator("details[open]").getByLabel("Reviewed objective")).toHaveValue("Repair dates");
  await details.locator("details[open]").getByLabel("Project scope", { exact: false }).fill("calendar");
  await details.locator("details[open]").getByLabel("Reviewed reproduction steps").fill("Open date picker");
  await details.locator("details[open]").getByLabel("Acceptance criteria", { exact: false }).fill("Pick a date");
  await details.getByRole("button", { name: "Prepare reviewed request" }).click();
  await expect(work.locator(".ix-work-row")).toContainText("Awaiting approval");
  await details.getByText("Prepare workflow", { exact: true }).click();
  const approve = details.getByRole("button", { name: "Approve saved request" });
  page.once("dialog", (dialog) => dialog.dismiss());
  await approve.click();
  expect(operations).not.toContain("review");
  page.once("dialog", (dialog) => dialog.accept());
  await approve.click();
  await expect.poll(() => operations.filter((op) => op === "review")).toHaveLength(1);
  expect(errors).toEqual([]);
});

test("Switching projects clears the work item reader and filters", async ({ page }) => {
  const { errors } = await install(page, { rich: true });
  const projects = ["ui-review", "second"].map((project_id) => ({
    project_id,
    name: project_id,
    root: "/workspace/" + project_id,
    state_dir: "/workspace/" + project_id + "/state",
  }));
  await page.route("**/workspace/projects", (route) =>
    route.fulfill({
      json: { items: projects, projects, active_project_id: "ui-review", server_default_project_id: "ui-review" },
    }),
  );
  await page.route("**/projects/second/integrations", (route) =>
    route.fulfill({ json: { ...base, project: "second" } }),
  );
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await work.getByRole("searchbox").fill("org/app#42");
  await work.locator(".ix-work-row").click();
  await expect(work.getByText("Observed on Friday")).toBeVisible();
  await page.getByRole("combobox", { name: "Project", exact: true }).selectOption("second");
  await page.getByRole("button", { name: "Work items", exact: true }).click();
  await expect(page).toHaveURL(/project=second.*page=issues/);
  await expect(work.getByRole("searchbox")).toHaveValue("");
  await expect(work.locator(".ix-work-row")).toHaveCount(0);
  await expect(work.locator("aside")).toHaveCount(0);
  await expect(work.getByText("Observed on Friday")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("Open a linked goal from an issue and inspect the selected task's design and evidence", async ({ page }) => {
  const { errors, actions } = await install(page, { rich: true });
  await page.addInitScript(() =>
    localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN", theme: "dark" })),
  );
  await page.route("**/ui-review/tasks/UI-104", (route) =>
    route.fulfill({
      json: {
        task: { id: "UI-104", status: "done", verify_state: "passed" },
        evidence: { commit: "d".repeat(40), verified_at: "2026-12-17T04:00:00Z" },
        contract: { spec_ref: "docs/calendar.md", acceptance_criteria: ["Select any weekday"] },
        deliverables: [{ name: "calendar.spec.ts", sha256: "f00" }],
      },
    }),
  );
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await work.locator(".ix-work-row").filter({ hasText: bug.title }).click();
  await work.getByRole("button", { name: /所属功能/ }).click();
  await expect(page).toHaveURL(/page=features/);
  await expect(work.locator("aside")).toContainText(release.title);
  await capture(page, "goal-zh");
  await work.locator("summary").filter({ hasText: "设计与验收" }).click();
  await expect(work.getByText("docs/calendar.md")).toBeVisible();
  await expect(work.getByText("Select any weekday")).toBeVisible();
  await expect(work.getByText(/calendar.spec.ts/)).toBeVisible();
  await expect(work.getByText("已验证提交")).toBeVisible();
  await expect(work.getByText("d".repeat(40))).toBeVisible();
  await expect(work.getByText("落地提交")).toHaveCount(0);
  await work.getByRole("combobox", { name: "任务证据" }).selectOption("UI-105");
  await expect(work.getByText("docs/calendar.md")).toHaveCount(0);
  await expect(work.getByText("d".repeat(40))).toHaveCount(0);
  expect(actions.every((op) => op === "detail")).toBe(true);
  expect(errors).toEqual([]);
});

test("Plan an agent separately, inspect recursive progress and navigate from a task to its issue and goal", async ({
  page,
}) => {
  const { errors } = await installUiFixture(page, {
    snapshot: {
      features: [release],
      tasks: uiTasks.map((task) => {
        if (task.id === "UI-102") return { ...task, title: "Build the weekly calendar", retry_count: 1 };
        if (task.id === "UI-105") return { ...task, title: "Document touch gestures" };
        return task;
      }),
    },
  });
  await page.route("**/ui-review/deliveries?**", (route) =>
    route.fulfill({ json: { project_id: "ui-review", items: [], has_more: false } }),
  );
  const writes: string[] = [];
  let owner = "";
  await page.route("**/ui-review/integrations", async (route) => {
    const req = route.request();
    if (req.method() === "GET")
      return route.fulfill({
        json: {
          ...base,
          connections: [{ ...account, capabilities: [...account.capabilities, "comment"] }],
          bindings: [binding],
          items: [
            {
              ...bug,
              key: "parent",
              remote_id: "p",
              title: "Calendar release",
              kind: "group",
              children: ["c"],
              link: { agent_id: owner },
            },
            {
              ...feature,
              key: "child",
              remote_id: "c",
              parent: "p",
              children: ["g"],
              link: {
                feature_id: "F-7",
                request_id: "calendar-week-17",
                run_id: "calendar-week-17",
                task_ids: ["UI-102", "UI-105"],
                verified_count: 1,
              },
            },
            {
              ...bug,
              key: "leaf",
              remote_id: "g",
              parent: "c",
              state: "closed",
              title: "Mobile support",
              qualified: "org/app#44",
              status: "Closed",
              link: { task_ids: ["UI-105"], verified_count: 1 },
            },
          ],
        },
      });
    const body = req.postDataJSON();
    if (body.operation === "detail")
      return route.fulfill({
        json: { description: "Calendar scope", agents: ["dev-1", "verify-1"], changes: [], comments: [], routes: [] },
      });
    writes.push(body.operation);
    if (body.operation === "assign") {
      expect(body.previous).toBe(owner);
      owner = body.agent_id;
      return route.fulfill({ json: { agent_id: owner } });
    }
    return route.abort();
  });
  await page.route("**/ui-review/tasks/*/timeline?**", (route) => {
    const id = route.request().url().split("/tasks/")[1].split("/")[0];
    return route.fulfill({
      json: {
        task_id: id,
        event_count: id === "UI-105" ? 203 : 2,
        timeline: [
          {
            type: "task.dispatched",
            actor: "dev-1",
            seq: 1,
            ts: "2026-12-16T12:00:00Z",
            payload: { attempt_id: id + "-1" },
          },
          {
            type: "task.retry_requested",
            actor: "dev-1",
            seq: 2,
            ts: "2026-12-16T12:10:00Z",
            payload: { attempt_id: id + "-2" },
          },
        ],
      },
    });
  });
  await page.route("**/ui-review/events?*task_id=UI-105*", (route) => {
    const cursor = new URL(route.request().url()).searchParams.get("cursor");
    return route.fulfill({
      json: {
        items: [{ task_id: "UI-105", type: cursor === "0" ? "task.created" : "task.assigned" }],
        next_cursor: cursor === "0" ? 1 : 2,
        limit: 1,
      },
    });
  });
  await page.goto(path + "issues&work=issue%3Aparent");
  const aside = page.locator(".ix-work aside");
  await expect(aside).toContainText("Closed 1/2");
  await expect(aside).toContainText("Succeeded 1/2");
  await aside.getByLabel("Responsible agent").selectOption("dev-1");
  await aside.getByRole("button", { name: "Save assignment" }).click();
  await expect(aside).toContainText("Assigned · dev-1");
  expect(writes).toEqual(["assign"]);
  await capture(page, "subtree");
  await aside.getByRole("button", { name: "Execution", exact: true }).click();
  await expect(aside).toContainText("Linked tasks · 0");
  await aside.getByLabel("Include all sub-issues").check();
  await expect(aside).toContainText("Linked tasks · 2");
  await expect(aside.locator(".wi-history li").first()).toContainText("UI-102-2");
  await aside.getByLabel("Timeline task").selectOption("UI-105");
  await expect(aside.locator(".wi-history li").first()).toContainText("UI-105-2");
  await aside.locator(".wi-history li").last().scrollIntoViewIfNeeded();
  await capture(page, "timeline");
  await aside.getByRole("button", { name: /Browse full history/ }).click();
  await expect(aside.locator(".wi-history")).toContainText("task.created");
  await aside.getByRole("button", { name: "Next", exact: true }).click();
  await expect(aside.locator(".wi-history")).toContainText("task.assigned");
  await aside.getByRole("button", { name: "Back to latest" }).click();
  await aside.getByRole("button", { name: "Overview", exact: true }).click();
  await aside.getByRole("button", { name: /Add the week view/ }).click();
  await expect(aside).toContainText("Verified for this issue 1/2");
  await aside.getByText("Delivery comment", { exact: true }).click();
  await expect(aside.getByRole("button", { name: "Review and publish" })).toBeDisabled();
  await aside.getByRole("button", { name: "Execution", exact: true }).click();
  await aside.getByRole("button", { name: /UI-102/ }).click();
  const origins = page.getByRole("navigation", { name: "Source work items" });
  await expect(origins.getByRole("link", { name: "Feature · F-7" })).toHaveAttribute("href", /work=goal%3AF-7/);
  await origins.getByRole("link", { name: "org/app#43" }).click();
  await expect(aside).toContainText("Add the week view");
  await page.setViewportSize({ width: 390, height: 844 });
  await aside.getByRole("button", { name: "Execution", exact: true }).click();
  await expect(aside.locator(".wi-history li").first()).toContainText("UI-102-2");
  expect(await aside.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await aside.locator(".wi-history li").last().scrollIntoViewIfNeeded();
  await capture(page, "timeline-phone");
  await page.addInitScript(() => localStorage.setItem("zf.uiPreferences.v1", JSON.stringify({ language: "zh-CN" })));
  await page.setViewportSize({ width: 1390, height: 930 });
  await page.goto(path + "issues&work=issue%3Aparent");
  await expect(aside.getByText(/子工单进度/)).toBeVisible();
  await aside.getByText(/子工单进度/).scrollIntoViewIfNeeded();
  await capture(page, "subtree-zh");
  await page.goto(path + "issues&work=issue%3Achild");
  await aside.getByRole("button", { name: "执行记录", exact: true }).click();
  await expect(aside.locator(".wi-history li").first()).toContainText("UI-102-2");
  await aside.locator(".wi-history li").last().scrollIntoViewIfNeeded();
  await capture(page, "timeline-zh");
  await page.setViewportSize({ width: 390, height: 844 });
  await aside.locator(".wi-history li").last().scrollIntoViewIfNeeded();
  await capture(page, "timeline-phone-zh");
  expect(writes).toEqual(["assign"]);
  expect(errors).toEqual([]);
});

test("archived local workflow is accessible without a remote source and preserves issue counts", async ({ page }, info) => {
  const { actions, errors } = await install(page, { workflows: true });
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await expect(work.getByRole("button", { name: "Issues 0" })).toBeVisible();
  await expect(work.getByText(/Issues count external records only/)).toBeVisible();
  await work.getByRole("button", { name: "Local workflows 1" }).click();
  await work.getByRole("searchbox").fill("issue-run-4");
  await work.locator(".ix-work-row").filter({ hasText: "UI-105" }).click();
  await expect(work.getByRole("link", { name: "View run" })).toHaveAttribute("href",
    /project=ui-review&page=workflows&request=request-4&expected_run=issue-run-4/);
  await expect(work.getByRole("button", { name: "Open task" })).toBeVisible();
  await page.screenshot({ path: info.outputPath("local-workflow.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await work.evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  expect(actions).toEqual([]);
  expect(errors).toEqual([]);
});

test("a local approval opens the proposed workflow before its first run", async ({ page }) => {
  const { errors, actions } = await install(page);
  await page.route("**/ui-review/workflow-requests", route => route.fulfill({ json: {
    ok: true, items: [{ task_id: "UI-101", request_id: "prepare-UI-101", status: "proposed", run_id: "" }],
  } }));
  await page.goto(path + "issues");
  const work = page.locator(".ix-work");
  await work.getByRole("button", { name: "Local workflows 1" }).click();
  const task = work.locator(".ix-work-row").filter({ hasText: "UI-101" });
  await expect(task).toContainText("Awaiting approval");
  await task.click();
  await expect(work.getByRole("link", { name: "View plan" })).toHaveAttribute("href",
    "?project=ui-review&page=workflows&request=prepare-UI-101");
  await expect(work.getByRole("link", { name: "View run" })).toHaveCount(0);
  await expect(work.locator(".ix-detail")).not.toContainText("Not scheduled");
  expect(actions).toEqual([]);
  expect(errors).toEqual([]);
});
