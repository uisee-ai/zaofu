import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

for (const writable of [true, false]) {
  test(`Schedule Inbox link opens the exact occurrence, operator access ${writable}`, async ({ page }) => {
    const { errors } = await installUiFixture(page, { locked: !writable });
    const posts: unknown[] = [];
    const job = { id: "s1", name: "Review PRD", kind: "workflow", revision: 3, mode: "manual", timezone: "UTC" };
    const run = {
      ...job, occurrence: "occ-1", status: "waiting", trace_id: "evt-1", proposed: 1, dispatched: 0,
      trigger: "manual", scheduled_at: new Date().toISOString(), delivery: "delivered",
    };
    const candidate = {
      task_id: "T1", title: "Release checklist", status: "waiting", route: "delivery:prd",
      reason: "approval_required", proposal_digest: "sha-one", proposal_event_id: "proposal-1",
    };
    const queries: string[] = [];
    await page.route(/\/schedules(?:\?.*)?$/, async route => {
      const req = route.request();
      const query = new URL(req.url()).searchParams;
      if (req.method() === "POST") {
        posts.push(req.postDataJSON());
        return route.fulfill({ status: 202, json: { run: { ...run, status: "claimed", occurrence: "occ-2" } } });
      }
      if (query.has("occurrence")) {
        expect(query.get("occurrence")).toBe("occ-1");
        return route.fulfill({ json: { job, run, result: { candidates: [candidate] } } });
      }
      queries.push(query.get("q") || "");
      return route.fulfill({ json: {
        jobs: [], runs: [run], run_count: 1, hours: Array(24).fill(0), follows: [], templates: [], routes: [],
        errors: {}, bound: [], profiles: [], writable, enabled: true, scheduler: { available: true },
        policy: "current", as_of: new Date().toISOString(),
      } });
    });
    await page.goto("/?project=ui-review&page=automations&occurrence=occ-1");
    const row = page.locator(".sc-run").filter({ hasText: job.name });
    await expect(row).toBeVisible();
    expect(queries).toContain("occ-1");
    if (writable) {
      await row.click();
      await page.getByRole("button", { name: "Review and approve…" }).click();
      await expect(page.getByText("sha-one", { exact: true })).toBeVisible();
      expect(posts).toEqual([]);
      await page.getByRole("button", { name: "Confirm approval" }).click();
      await expect.poll(() => queries.includes("occ-2")).toBe(true);
      expect(posts).toEqual([{
        operation: "approve", occurrence: "occ-1", task_id: "T1", proposal_digest: "sha-one", policy: "current",
      }]);
    } else {
      await expect(row).toBeDisabled();
      expect(posts).toEqual([]);
    }
    expect(errors).toEqual([]);
  });
}
