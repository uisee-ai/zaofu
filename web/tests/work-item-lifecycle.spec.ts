import { readFileSync } from "node:fs";
import { expect, test, type Page } from "@playwright/test";
import { installUiFixture, uiTasks } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1390, height: 930 }, locale: "en-US" });
const path = "/?project=ui-review&page=";
const goal = { id: "F-7", title: "Calendar views", status: "active", priority: 1 };
const source = { id: "calendar", name: "qa/calendar", status: "current", enabled: true, next_sync: 1888888888 };
const labels = {
  triage: "Triage",
  ready: "Ready",
  design: "Design",
  building: "Build",
  review: "Review",
  closed: "Closed",
};
type Stage = keyof typeof labels;

function issue(n: number, link: Record<string, unknown> = {}) {
  return {
    key: "calendar-" + n,
    provider: "gitlab",
    binding: source.id,
    qualified: "qa/calendar#" + n,
    remote_id: String(n),
    title: "Calendar change " + n,
    state: "open",
    status: "Open",
    kind: "bugfix",
    labels: ["bug"],
    source: source.name,
    assignee: "",
    link,
    digest: "v1",
    observed: 1777777777,
    revision: "2026-12-10T12:00:00Z",
    identity: "operator",
    reason: "label",
  };
}
const task = (id: string, status: string, phase = "") => ({ ...uiTasks[1], id, status, workflow_phase: phase });
type Snapshot = { tasks: unknown[]; features: unknown[]; items: unknown[] };

async function install(page: Page, state: Snapshot) {
  const { errors } = await installUiFixture(page, { snapshot: state });
  await page.route("**/ui-review/deliveries?**", (route) =>
    route.fulfill({ json: { project_id: "ui-review", items: [], has_more: false } }),
  );
  await page.route(/\/projects\/ui-review\/integrations$/, async (route) => {
    const read = route.request().method() === "GET";
    if (!read && route.request().postDataJSON().operation !== "detail") errors.push("Unexpected integration write");
    await route.fulfill({
      json: read
        ? {
            project: "ui-review",
            connections: [],
            bindings: [source],
            items: state.items,
            repositories: {},
            rules: [],
            audit: [],
          }
        : { description: "Calendar change", comments: [], changes: [], routes: [] },
    });
  });
  return errors;
}

async function checkStep(page: Page, title: string, stage: Stage, counts: number[]) {
  const rows = page.locator(".ix-work-row");
  const row = rows.filter({ hasText: title });
  const quick = page.locator(".wi-quick button");
  const work = page.locator(".ix-work");
  await expect(row.locator(".wi-stage")).toHaveAttribute("data-stage", stage);
  await expect(quick.nth(1)).toHaveText("Needs attention" + (counts[1] || ""));
  for (const i of [1, 2, 3, 4, 5, 0]) {
    await quick.nth(i).click();
    await expect(rows).toHaveCount(counts[i]);
    if (i === 0 || i === { triage: 2, ready: 2, design: 3, building: 3, review: 4, closed: 5 }[stage]) {
      await expect(row).toBeVisible();
    }
  }
  await work.getByRole("button", { name: "Board", exact: true }).click();
  const lane = work.locator(".wi-board section").filter({ has: row });
  await expect(lane.locator("h3 .wi-stage")).toHaveAttribute("data-stage", stage);
  await work.getByRole("button", { name: "List", exact: true }).click();
  await row.click();
  await expect(work.locator(".wi-progress [aria-current=step]")).toHaveText(labels[stage]);
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(row.locator(".wi-stage")).toHaveAttribute("data-stage", stage);
}

test("triage, review, verification and review rework, cancellation, new attempt, closure and reopen", async ({
  page,
}) => {
  test.setTimeout(90000);
  const item = { ...issue(1), kind: "triage" };
  const data: Snapshot = { tasks: [], features: [], items: [item] };
  const errors = await install(page, data);
  await page.goto(path + "issues");
  await checkStep(page, item.title, "triage", [1, 1, 1, 0, 0, 0]);
  item.kind = "bugfix";
  item.link = { request_id: "request" };
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await checkStep(page, item.title, "ready", [1, 1, 1, 0, 0, 0]);
  item.link = { ...item.link, run_id: "first", task_ids: [], accepted: "v1" };
  await page.reload();
  await checkStep(page, item.title, "ready", [1, 0, 1, 0, 0, 0]);
  for (const [status, phase, stage, attention] of [
    ["in_progress", "issue-lanes-impl", "building", 0],
    ["in_progress", "issue-lanes-verify", "review", 0],
    ["in_progress", "issue-lanes-fix", "building", 0],
    ["testing", "issue-lanes-final", "review", 0],
    ["blocked", "issue-lanes-fix", "building", 1],
    ["cancelled", "", "review", 1],
    ["in_progress", "issue-lanes-impl", "building", 0],
    ["done", "", "review", 1],
  ] as const) {
    const id = item.link.run_id === "first" ? "A" : "B";
    item.link.task_ids = [id];
    item.link.verified_count = status === "done" ? 1 : 0;
    data.tasks = [task(id, status, phase)];
    await page.reload();
    await checkStep(page, item.title, stage, [
      1,
      attention,
      0,
      Number(stage === "building"),
      Number(stage === "review"),
      0,
    ]);
    if (status === "done") await expect(page.locator(".ix-work-row")).toContainText("Verified locally · Issue open");
    if (status === "cancelled") item.link = { run_id: "retry", accepted: "v1", history: [{ task_ids: ["A"] }] };
  }
  Object.assign(item, { state: "closed", status: "Closed", digest: "v2" });
  item.link.closure_confirmed = true;
  await page.reload();
  await checkStep(page, item.title, "closed", [1, 0, 0, 0, 0, 1]);
  Object.assign(item, { state: "open", status: "Open", digest: "v3" });
  item.link.closure_confirmed = false;
  await page.reload();
  await checkStep(page, item.title, "triage", [1, 1, 1, 0, 0, 0]);
  expect(errors).toEqual([]);
});

test("one feature with three linked issues keeps six tasks through partial and final acceptance", async ({ page }) => {
  const items = [1, 2, 3].map((n) => issue(n, { run_id: "r" + n, feature_id: goal.id, task_ids: ["a" + n, "b" + n] }));
  const features = [{ ...goal }];
  const tasks = items.flatMap((_, i) => [
    task("a" + (i + 1), "done"),
    task("b" + (i + 1), ["done", "testing", "in_progress"][i]),
  ]);
  const errors = await install(page, { tasks, items, features });
  await page.goto(path + "issues");
  await expect(page.getByRole("button", { name: "All deliveries" })).toBeVisible();
  await page.locator(".ix-work-row").filter({ hasText: items[2].title }).click();
  await expect(page.locator(".wi-delivery-link")).toHaveAttribute("href", new RegExp("page=delivery&feature=" + goal.id));
  await page.keyboard.press("Escape");
  await checkStep(page, items[2].title, "building", [3, 1, 0, 1, 2, 0]);
  await page.goto(path + "features");
  await checkStep(page, goal.title, "building", [1, 1, 0, 1, 0, 0]);
  await expect(page.locator(".wi-counts")).toContainText("Closed 0/3");
  await expect(page.locator(".wi-counts")).toContainText("Succeeded 4/6");
  for (const t of tasks) t.status = "done";
  await page.reload();
  await checkStep(page, goal.title, "review", [1, 1, 0, 0, 1, 0]);
  await expect(page.locator(".wi-counts")).toContainText("Succeeded 6/6");
  features[0].status = "done";
  await page.reload();
  await checkStep(page, goal.title, "closed", [1, 0, 0, 0, 0, 1]);
  expect(errors).toEqual([]);
});

for (const view of ["issues", "features"]) {
  test(view + " follow live task, lane and verification events without manual refresh", async ({ page }) => {
    const linked = issue(1, { run_id: "active", feature_id: goal.id, task_ids: [] });
    const data: Snapshot & { seq: number } = { seq: 1, items: [linked], features: [goal], tasks: [] };
    const errors = await install(page, data);
    await page.goto(path + view);
    const row = page.locator(".ix-work-row .wi-stage");
    await expect(row).toHaveAttribute("data-stage", "ready");
    const push = async (seq: number, type: string, phase: string, stage: Stage) => {
      data.seq = seq;
      data.tasks = [task("lane", "in_progress", phase)];
      await page.evaluate(
        ({ seq, type }) =>
          window.dispatchEvent(
            new CustomEvent("fixture:sse", {
              detail: { id: "event-" + seq, seq, type, task_id: "lane", payload: {} },
            }),
          ),
        { seq, type },
      );
      await expect(row).toHaveAttribute("data-stage", stage);
    };
    linked.link.task_ids = ["lane"];
    await push(101, "task.dispatched", "issue-lanes-impl", "building");
    await push(102, "fanout.child.dispatched", "issue-lanes-verify", "review");
    await push(103, "verify.failed", "issue-lanes-fix", "building");
    expect(errors).toEqual([]);
  });
}

test("reviewing a GitLab delivery updates Closed without dispatching or writing to GitLab", async ({ page }) => {
  const linked = {
    ...issue(1, {
      accepted: "accepted",
      run_id: "run",
      task_ids: ["A"],
      verified_count: 1,
      scope_version: "scope",
    }),
    state: "closed",
    status: "Closed",
    freshness: "current",
  };
  const errors = await install(page, { items: [linked], tasks: [task("A", "done")], features: [] });
  const writes: unknown[] = [];
  await page.route(/\/projects\/ui-review\/integrations$/, async (route) => {
    if (route.request().method() === "GET") return route.fallback();
    const body = route.request().postDataJSON();
    if (body.operation === "detail")
      return route.fulfill({
        json: {
          dirty: true,
          previous: { title: linked.title, state: "open" },
          description: "Calendar",
          comments: [],
          changes: [],
          routes: [],
        },
      });
    writes.push(body);
    if (body.operation === "review-delivery") linked.link.delivery_reviewed = true;
    return route.fulfill({ json: { status: "reviewed" } });
  });
  await page.goto(path + "issues");
  const row = page.locator(".ix-work-row");
  await expect(row.locator(".wi-stage")).toHaveAttribute("data-stage", "triage");
  await row.click();
  const review = page.getByRole("button", { name: "Review delivery revision" });
  page.once("dialog", (d) => d.dismiss());
  await review.click();
  expect(writes).toHaveLength(0);
  page.once("dialog", (d) => d.accept());
  await review.click();
  await expect(page.getByText("Reviewed for delivery only")).toBeVisible();
  expect(writes).toEqual([
    {
      operation: "review-delivery",
      key: linked.key,
      digest: "v1",
      accepted: "accepted",
      scope_version: "scope",
      confirmed: true,
    },
  ]);
  await page.keyboard.press("Escape");
  await checkStep(page, linked.title, "closed", [1, 0, 0, 0, 0, 1]);
  expect(errors).toEqual([]);
});

// Optional operator evidence from paused workflows. The default suite is self-contained.
const replay = process.env.ZF_WORK_REPLAY;
if (replay) {
  for (const [name, stage] of [
    ["issue-build", "building"],
    ["issue-verify", "review"],
    ["issue-judge", "review"],
    ["issue-result", "review"],
    ["prd-product-scan", "design"],
    ["prd-tech-scan", "design"],
    ["prd-planner", "design"],
    ["prd-plan-critic", "design"],
    ["prd-dev-lane-0", "building"],
    ["prd-verify-lane-0", "review"],
    ["prd-flow-discovery", "review"],
    ["judge-prd", "review"],
    ["prd-result", "closed"],
  ] as const) {
    test("paused workflow " + name, async ({ page }) => {
      const snap = JSON.parse(readFileSync(replay + "/" + name + ".json", "utf8"));
      const errors = await install(page, snap);
      const feature = !name.startsWith("issue");
      await page.goto(path + (feature ? "features" : "issues"));
      const active = Number(stage === "design" || stage === "building");
      const title = feature ? snap.features[0].title : snap.items[0].qualified;
      await checkStep(page, title, stage, [
        feature ? 1 : 2,
        Number(name === "issue-result"),
        feature ? 0 : 1,
        active,
        Number(stage === "review"),
        Number(stage === "closed"),
      ]);
      expect(errors).toEqual([]);
    });
  }
}
