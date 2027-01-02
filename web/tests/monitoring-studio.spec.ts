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
async function install(page: Page, dense = false) {
  const { errors, writes } = await installWorkspacePages(page);
  const promise = {
    chain: [{ event: "run.completed", satisfied: true, seq: 10, ts: event(10, "run.completed").ts }],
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
  const signals = Array.from({ length: 45 }, (_, n) => event(n + 30, n === 0 ? "worker.failed" : "worker.state.changed"));
  const timeline = {
    tasks: [
      {
        id: "alpha",
        stage_id: "develop",
        signals,
        attempts: [attempt(1, event(2, "task.attempt.succeeded")), attempt(3, end)],
      },
      { id: "beta", attempts: [attempt(8, follow)] },
      { id: "signal", attempts: [], signals },
      ...(dense
        ? [
            {
              id: "many",
              attempts: Array.from({ length: 85 }, (_, i) => ({
                ...attempt(90 + i, event(91 + i, "task.attempt.succeeded")),
                started_ts: event(100, "start").ts,
                terminal: { ...event(101, "task.attempt.succeeded"), seq: 200 + i },
              })),
            },
          ]
        : []),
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
        scope: { kind: "business_delivery" },
        stages: [
          {
            id: "develop",
            last_ts: event(3, "start").ts,
            last_status: "ready",
            rounds: 2,
            warn: false,
            observation: event(3, "start"),
          },
          { id: "verify", last_ts: event(5, "check").ts, last_status: "blocked", rounds: 1, warn: true },
        ],
        faults: [{ owner_loop: "delivery", kind: "worker.failed", count: 2 }],
        backflows: [{ from_stage: "verify", to_stage: "develop", kind: "retry", count: 1 }],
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

test("stage and condition bookmarks, signals, fault navigation and observed admissions", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { errors, writes } = await install(page);
  const open = (parts: unknown[]) =>
    page.goto(path + "&expected_run=run&replay=" + encodeURIComponent(JSON.stringify(parts)));
  // A saved stage summary can precede a new observation for that same stage.
  await open(["stage", "verify", null, Date.parse(event(1, "check").ts), "running"]);
  const root = page.getByTestId("loop-studio");
  const panel = root.locator(".mo-inspector");
  await expect(panel).toContainText("No explicit assignment");
  await expect(root.getByTestId("loop-stage").last()).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(root.getByTestId("loop-stage").last()).toHaveAttribute("aria-pressed", "true");
  await root.getByTestId("loop-backflow").click();
  await expect(panel).toContainText("Confirmed attempts · 2");
  await expect(panel.locator(".mo-jump a")).toHaveAttribute("href", /focus_event=evt-3/);
  await page.reload();
  await expect(root.getByTestId("loop-stage").first()).toHaveAttribute("aria-pressed", "true");
  await open(["condition", null, 10, Date.parse(event(10, "run.completed").ts), "run.completed"]);
  await expect(panel).toContainText("View conditions");
  await open(["attempt", "alpha", "develop", "a-3"]);
  await expect(panel).toContainText("#4");
  await panel.getByRole("button", { name: "Events 45" }).click();
  await expect(panel.locator(".mo-signal")).toHaveCount(40);
  await panel.getByText(/Load more/).click();
  await expect(panel.locator(".mo-signal")).toHaveCount(45);
  await panel.getByLabel("Event date").selectOption({ index: 1 });
  await expect(panel.getByLabel("Event date")).toHaveValue(/^2026-/);
  await panel.getByLabel("Event date").selectOption("");
  await panel.getByLabel("Event type").selectOption("worker.failed");
  await expect(panel.locator(".mo-signal")).toHaveCount(1);
  await expect(panel.locator(".mo-signal a")).toHaveAttribute("href", /focus_event=evt-30/);
  await panel.getByLabel("Event type").selectOption("");
  await panel.getByRole("button", { name: "Issues only" }).click();
  await expect(panel.locator(".mo-signal")).toHaveCount(1);
  const orphan = root.locator(".mo-signals");
  await orphan.locator("summary").first().click();
  await orphan.locator("summary").last().click();
  await expect(orphan.locator(".mo-signal").first()).toBeVisible();
  const tabs = root.locator(":scope > .mo-tabs button");
  await tabs.nth(2).click();
  await root.getByRole("button", { name: "Plan vs actual" }).click();
  await expect(root.locator(".mo-report")).toContainText("Observed outside this batch · 1");
  await root.getByLabel("Admission", { exact: true }).selectOption("0");
  await expect(root.locator(".mo-plan-task").first()).toContainText("alpha");
  await tabs.nth(4).click();
  await root.locator(".mo-fault").click();
  await expect(page).toHaveURL(/loop_cycle=delivery/);
  expect({ errors, writes }).toEqual({ errors: [], writes: [] });
});
test("compressed gaps and paged dense attempts keep the terminal sequence", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await install(page, true);
  await page.goto(path);
  const root = page.getByTestId("loop-studio");
  await root.getByRole("button", { name: "Compress gaps" }).click();
  await expect(root.locator(".mo-ruler .mo-gap")).toHaveCount(1);
  await root.locator(".mo-cluster").click();
  await expect(page).toHaveURL(/attempt-seq%3A200/);
  const pager = root.locator(".mo-grid .mo-pager");
  await expect(pager).toContainText("1–40 / 85");
  await pager.getByText("Next page").click();
  await expect(pager).toContainText("41–80 / 85");
  await root.getByRole("button", { name: "Compressed", exact: true }).click();
  await expect(root.locator(".mo-gap")).toHaveCount(0);
  await expect(page).toHaveURL(/attempt-seq%3A200/);
});
test("redacted start, end and verified source evidence stay bound to their interval", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const { errors, writes } = await install(page);
  let foreign = false,
    otherRun = false;
  await page.route("**/events/evt-*", (r) => {
    const seq = Number(r.request().url().split("-").at(-1));
    return r.fulfill({
      json: {
        event_id: "evt-" + seq,
        event: {
          ...event(seq, "task.event"),
          task_id: seq === 2 ? null : "alpha",
          correlation_id: seq === 2 && !otherRun ? null : "run",
          payload:
            seq === 4
              ? { source_event_id: "evt-2", workflow_run_id: "run" }
              : { task_id: foreign ? "beta" : "alpha", workflow_run_id: otherRun ? "another" : "run" },
        },
      },
    });
  });
  await page.goto(path);
  await page.locator(".mo-jump a").click();
  await expect(page).toHaveURL(/span_id=span-4/);
  await page.getByRole("tab", { name: "Raw" }).click();
  const panel = page.locator("#trace-inspector-raw");
  await expect(panel.locator("h5")).toContainText("evt-4");
  await panel.getByText("Start event").click();
  await expect(panel.locator("h5")).toContainText("evt-3");
  await panel.getByText("Source event").click();
  await expect(panel.locator("h5")).toContainText("evt-2");
  await panel.getByText("End event").click();
  await expect(panel.locator("h5")).toContainText("evt-4");
  // Reload so the immutable event cache cannot serve the earlier response.
  foreign = true;
  await page.reload();
  await page.getByRole("tab", { name: "Raw" }).click();
  await panel.getByText("Source event").click();
  await expect(panel.getByRole("alert")).toContainText("Could not verify");
  await expect(panel).not.toContainText("beta");
  foreign = false;
  otherRun = true;
  await page.reload();
  await page.getByRole("tab", { name: "Raw" }).click();
  await panel.getByText("Source event").click();
  await expect(panel.getByRole("alert")).toContainText("Could not verify");
  await expect(panel).not.toContainText("another");
  expect({ errors, writes }).toEqual({ errors: [], writes: [] });
});

test("an unscoped stage bookmark stays unbound until an explicit selection", async ({ page }) => {
  const { errors, writes } = await install(page);
  const root = page.getByTestId("loop-studio");
  const legacy = ["stage", "verify", null, Date.parse(event(1, "check").ts), "running"];
  for (const bookmark of [legacy, ["stage", "verify"]]) {
    await page.goto(path + "&replay=" + encodeURIComponent(JSON.stringify(bookmark)));
    await expect(root).toContainText("Replay record not found or ambiguous");
    await page.reload();
    await expect(root).toContainText("Replay record not found or ambiguous");
    await expect(root.getByTestId("loop-stage").last()).toHaveAttribute("aria-pressed", "false");
  }
  await root.getByTestId("loop-stage").last().click();
  await expect(page).toHaveURL(/expected_run=run/);
  await page.reload();
  await expect(root.getByTestId("loop-stage").last()).toHaveAttribute("aria-pressed", "true");
  expect(errors).toEqual([]);
  expect(writes).toEqual([]);
});
