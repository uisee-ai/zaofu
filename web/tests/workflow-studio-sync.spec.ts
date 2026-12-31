import { expect, test, type Page, type Route } from "@playwright/test";
import { studioFixture } from "./workflowStudio.fixture";

async function setup(page: Page) {
  await page.clock.install();
  const { project, request, run, graph, loop } = studioFixture();
  const row = { request_id: request, run_id: run, revision: 1, proposal_digest: "dg", kind: "prd",
    task_id: "ROOT", objective: "Review workflow", status: "running" };
  const snapshot = (seq: number, label: string) => ({
    ...graph, timeline: [], versions: [],
    scope: { ...graph.scope, revision: row.revision, proposal_digest: row.proposal_digest, head_seq: seq, source_seq: seq },
    nodes: graph.nodes.map(node => node.id === "task:A" ? { ...node, label } : node),
  });
  await page.route("**/api/projects/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/workflow-requests")) return route.fulfill({ json: { items: [row] } });
    if (path.endsWith("/" + request)) return route.fulfill({ json: { result: row, links: { run_id: run },
      proposal: {}, requirement: {}, operation: {}, artifacts: {}, lifecycle: { submitted: true, activity: [] } } });
    if (path.endsWith("/loop-view")) return route.fulfill({ json: loop });
    return route.fulfill({ json: { items: [], next_cursor: null, trace_id: run, spans: [] } });
  });
  let calls = 0;
  const task = page.getByTestId("studio-canvas").locator('.ws-node [data-task="A"]');
  async function open(read: (route: Route, count: number) => Promise<void>) {
    await page.route("**/workflow-requests/" + request + "/graph?*", route => {
      expect(new URL(route.request().url()).searchParams.get("view")).toBe("studio");
      if (++calls === 1) return route.fulfill({ json: snapshot(1, "Initial"), headers: { ETag: '"one"' } });
      return read(route, calls);
    });
    await page.goto(`/tests/inbox-workflow.html?surface=graph-refresh&graph=studio&project=${project}&request=${request}`);
    await page.locator("#root").evaluate(el => { el.style.height = "100vh"; });
    await expect(task).toContainText("Initial");
  }
  const emit = () => page.getByRole("button", { name: "Graph event", exact: true }).dispatchEvent("click");
  return { row, task, snapshot, open, emit, calls: () => calls };
}

test("Studio catches up after a burst precedes publication without polling repeatedly", async ({ page }) => {
  const { open, snapshot, task, emit, calls } = await setup(page);
  await open((route, count) => {
    expect(route.request().headers()["if-none-match"]).toBe(count > 3 ? '"four"' : '"one"');
    if (count === 3) return route.fulfill({ json: snapshot(4, "Caught up"), headers: { ETag: '"four"' } });
    return route.fulfill({ status: 304 });
  });
  await emit(); await emit(); await emit();
  await page.clock.runFor(350);
  await expect(task).toContainText("Caught up");
  expect(calls()).toBe(3);
  await emit();
  await page.clock.runFor(350);
  await expect.poll(calls).toBe(5);
  await page.clock.runFor(3000);
  expect(calls()).toBe(5);
});

test("Studio reconciles on network recovery without a new stream event and rejects a regressed head", async ({ page }) => {
  const { open, task, snapshot, calls } = await setup(page);
  await open((route, count) => {
    expect(route.request().headers()["if-none-match"]).toBe(count === 2 ? '"one"' : '"eight"');
    return count === 2
      ? route.fulfill({ json: snapshot(8, "Current"), headers: { ETag: '"eight"' } })
      : route.fulfill({ json: snapshot(5, "Obsolete") });
  });
  await page.context().setOffline(true);
  await expect.poll(() => page.evaluate(() => navigator.onLine)).toBe(false);
  await page.context().setOffline(false);
  await page.clock.runFor(350);
  await expect(task).toContainText("Current");
  const connection = page.getByRole("button", { name: "Graph connection", exact: true });
  await connection.dispatchEvent("click");
  await connection.dispatchEvent("click");
  await page.clock.runFor(350);
  await expect.poll(calls).toBe(3);
  await expect(page.locator(".ws-control button[title]").filter({ hasText: /重试|retry/i })).toBeVisible();
  await expect(task).toContainText("Current");
});

test("Studio replanning discards an older in-flight graph and resets the conditional read", async ({ page }) => {
  const { open, task, row, snapshot, emit, calls } = await setup(page);
  let release!: () => void;
  const delayed = new Promise<void>(resolve => { release = resolve; });
  await open(async (route, count) => {
    if (count === 2) {
      const old = snapshot(2, "Obsolete");
      await delayed;
      return route.fulfill({ json: old }).catch(() => {});
    }
    expect(route.request().headers()["if-none-match"]).toBeUndefined();
    return route.fulfill({ json: snapshot(3, "Replanned") });
  });
  await emit();
  await page.clock.runFor(350);
  await expect.poll(calls).toBe(2);
  row.revision++; row.proposal_digest = "replanned";
  await page.clock.runFor(8500);
  await expect(task).toContainText("Replanned");
  release();
  await page.clock.runFor(1000);
  await expect(task).toContainText("Replanned");
  expect(calls()).toBe(3);
});

test("Studio discards a stalled read across disconnection and reconciles once when visible", async ({ page }) => {
  const { open, task, snapshot, emit, calls } = await setup(page);
  let release!: () => void;
  const stalled = new Promise<void>(resolve => { release = resolve; });
  await open(async (route, count) => {
    if (count === 2) {
      await stalled;
      return route.fulfill({ json: snapshot(2, "Abandoned") }).catch(() => {});
    }
    return route.fulfill({ json: snapshot(4, "Recovered") });
  });
  const visibility = (value: string) => page.evaluate(state => {
    Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
    document.dispatchEvent(new Event("visibilitychange"));
  }, value);
  await emit();
  await page.clock.runFor(350);
  await expect.poll(calls).toBe(2);
  await visibility("hidden");
  await page.context().setOffline(true);
  await expect.poll(() => page.evaluate(() => navigator.onLine)).toBe(false);
  await page.context().setOffline(false);
  await page.clock.runFor(500);
  expect(calls()).toBe(2);
  await visibility("visible");
  await page.clock.runFor(500);
  await expect(task).toContainText("Recovered");
  release();
  await page.clock.runFor(500);
  await expect(task).toContainText("Recovered");
  expect(calls()).toBe(3);
});
