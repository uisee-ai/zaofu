import { test, expect, type Page } from "@playwright/test";
import { installWorkspacePages } from "./workspace-pages.fixture";

const path = "/?project=ui-review&page=behavior-loop";
function event(seq: number, type: string) {
  return { id: "evt-" + seq, type, seq, ts: new Date(Date.UTC(2026, 1, 1, 0, seq)).toISOString(), trace_id: "run" };
}
const end = event(4, "task.attempt.failed");
const follow = event(9, "task.attempt.succeeded");
const attempt = (seq: number, terminal: typeof end) => ({
  attempt_id: "a-" + seq,
  role: "developer",
  started_ts: event(seq, "start").ts,
  terminal,
  open: false,
  counted: true,
});
const terminalSpan = {
  trace_id: "run",
  span_id: "span-4",
  kind: "task.attempt",
  status: "failed",
  name: "Attempt",
  started_at: event(3, "start").ts,
  ended_at: end.ts,
  task_id: "alpha",
  source_event_ids: ["evt-3", "evt-4"],
  first_seq: 3,
  last_seq: 4,
  role: "developer",
  duration_seconds: 60,
  source: "events",
  truth_class: "paired_lifecycle",
};
async function install(page: Page) {
  const { errors, writes } = await installWorkspacePages(page);
  const promise = {
    chain: [{ event: "run.completed", satisfied: true, seq: 10 }],
    satisfied: 1,
    latched: true,
    source: "generic fallback",
  };
  const evidence = {
    goal: { start: event(1, "run.goal.started"), end: event(11, "run.goal.completed") },
    plans: [
      { ...event(2, "task_map.admitted"), tasks: ["alpha"], replaces: {}, digest: "a".repeat(64) },
      {
        ...event(7, "task_map.admitted"),
        tasks: ["beta"],
        replaces: { alpha: event(6, "task.superseded") },
        digest: "b".repeat(64),
      },
    ],
    refs: { 4: { ...end, cause: event(3, "dev.blocked") }, 9: follow, 10: event(10, "ship.completed") },
  };
  const timeline = {
    tasks: [
      { id: "alpha", attempts: [attempt(1, event(2, "task.attempt.succeeded")), attempt(3, end)] },
      { id: "beta", attempts: [attempt(8, follow)] },
      { id: "signal", attempts: [], signals: [event(2, "worker.state.changed")] },
    ],
    failed_attempt_count: 1,
    attempt_count: 3,
    signal_count: 1,
    evidence,
  };
  await page.route("**/loop-view", (r) =>
    r.fulfill({
      json: {
        project_id: "ui-review",
        timeline,
        run: { run_id: "run", promise, first_ts: end.ts, last_ts: follow.ts },
        tasks: [],
        stages: [],
        faults: [],
        backflows: [],
        companions: {},
        pump: { total: 0 },
        subscriber_chains: [{ topic: "ready", seq: 4, result_seq: 9, subscriber: "task", result: "result" }],
        loops: {
          delivery: {
            id: "delivery",
            shape: ["dev", "check"],
            closure_edge: ["check", "dev"],
            counts: { failed: 3 },
            health: "closed",
            arc: { label: "done" },
          },
        },
      },
    }),
  );
  await page.route("**/traces?*", (r) => r.fulfill({ json: { items: [], has_more: false, as_of_seq: 10 } }));
  await page.route("**/traces/run/spans?*", (r) => {
    const q = new URL(r.request().url()).searchParams;
    const match = q.get("focus_task_id") === "alpha" && q.get("focus_event_id") === "evt-4";
    return r.fulfill({
      json: {
        trace_id: "run",
        span_count: 2,
        has_more: true,
        coverage: {},
        items: [
          { ...terminalSpan, span_id: "latest", last_seq: 9, task_id: "beta", source_event_ids: ["evt-8", "evt-9"] },
        ],
        focused_item: match ? terminalSpan : null,
      },
    });
  });
  await page.route("**/traces/run?*", (r) => {
    const focused = new URL(r.request().url()).searchParams.get("focus_event_id") === "evt-4";
    return r.fulfill({
      json: {
        trace_id: "run",
        timeline: focused ? [end] : [follow],
        event_count: 300,
        tasks: ["alpha", "beta"],
        actors: [],
        focus_seq: focused ? 4 : null,
      },
    });
  });
  return { errors, writes };
}

test("review a revision, jump to an off-page interval and return with the same Loop filters", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { errors, writes } = await install(page);
  await page.goto(path);
  const root = page.getByTestId("loop-studio");
  await expect(root.locator(".mo-title")).toContainText("alpha");
  const tabs = root.locator(":scope > .mo-tabs button");
  for (const [n, text] of ["alpha", "Only B", "Matched via alias", "delivery", "Temporal only"].entries()) {
    await tabs.nth(n + 1).click();
    await expect(root.locator(".mo-report")).toContainText(text);
  }
  await tabs.first().click();
  await root.getByRole("searchbox").fill("alpha");
  await root.getByRole("button", { name: "Failures", exact: true }).click();
  await root.getByTitle("Zoom in").click();
  await root.locator(".mo-jump a").click();
  await expect(page).toHaveURL(/span_id=span-4/);
  await page.locator(".nearby .current").click();
  await expect(page.locator(".trace-event-list .selected")).toContainText("task.attempt.failed");
  await page.getByRole("link", { name: "Back to Loop" }).click();
  await expect(root.getByRole("searchbox")).toHaveValue("alpha");
  await expect(root.locator(".mo-controls")).toContainText("2×");
  await expect(root.locator(".mo-inspector")).toContainText("#4");
  await expect(root.getByRole("button", { name: "Failures", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});

test("narrow drawer exposes the selected attempt and keeps foreign runs out", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const { errors } = await install(page);
  await page.goto(path + "&task=beta&expected_run=run&replay=attempt-seq:9");
  await page.locator(".mo-mobile button").click();
  await expect(page.locator(".mo-inspector")).toContainText("beta");
  await expect(page.locator(".mo-jump a")).toBeInViewport();
  await page.goto(path + "&expected_run=old-run&task=alpha");
  await expect(page.getByTestId("loop-page-v2")).toBeVisible();
  await expect(page.locator(".mo-jump")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("a task beyond the summary cap can be found from the index", async ({ page }) => {
  const { errors } = await installWorkspacePages(page);
  await page.route("**/traces?*", (r) => {
    const task_id = new URL(r.request().url()).searchParams.get("task_id") || "";
    return r.fulfill({
      json: {
        membership_filters: { task_id, actor: "", q: "" },
        as_of_seq: 200,
        has_more: false,
        items:
          task_id === "late-task"
            ? [
                {
                  trace_id: "long-run",
                  task_ids: ["first", "second", "third", "fourth"],
                  task_ids_truncated: true,
                  actors: ["dev"],
                  backends: [],
                  event_count: 250,
                  last_type: "ship.completed",
                  duration_seconds: 240,
                },
              ]
            : [],
      },
    });
  });
  await page.goto("/?page=traces&project=ui-review&from_expected_run=long-run&from_task=late-task");
  await page.getByRole("button", { name: /From Loop.*late-task/ }).click();
  await expect(page.getByRole("button", { name: "long-run" })).toBeVisible();
  expect(errors).toEqual([]);
});
