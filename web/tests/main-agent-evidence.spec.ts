import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("distinguish PR links, mentions and verified attempts, inspect read-only cleanup and prompt sources", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  const pr = "https://github.com/org/orders/pull/42";
  const stamp = "2026-12-01T08:00:00Z";
  const patch: unknown[] = [];
  let current = { link: "ORD-14", has_link: true, digest: "old" };
  const thread = {
    thread_id: "orders", title: "Order totals", archived: false, link: pr, checks: [],
    executions: ["rev-two", "rev-one"].map((head) => ({
      source: "worker", id: head, status: "terminal", task_id: "T1", actor: "developer", head,
      branch: "order-fix", workdir: "/work/old", missing: true, created_at: stamp,
    })),
  };
  await page.route("**/main-bot/model-catalog?**", r => r.fulfill({ json: {
    backend: "codex-headless", models: [
      { model: "gpt-6-astra", label: "GPT-6-Astra", default: true, default_effort: "medium", efforts: ["medium"] },
    ],
  } }));
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/orders", (route) => {
    if (route.request().method() !== "PATCH") return route.fallback();
    patch.push(route.request().postDataJSON());
    current = { ...current, digest: "new", link: pr };
    return route.fulfill({ json: { ok: true } });
  });
  await page.route("**/main-bot/evidence?*", (route) => {
    const params = new URL(route.request().url()).searchParams;
    expect(route.request().method()).toBe("GET");
    const kind = params.get("kind");
    if (kind === "memory") return route.fulfill({ json: {
      sources: [{ source: "AGENTS.md", text: "Run focused tests first", digest: "abc", truncated: true }],
    } });
    if (kind === "worktrees") return route.fulfill({ json: {
      target_branch: "main", target_head: "abcdef",
      worktrees: ["", "changes", "active", "archive"].map((reason, i) => ({
        id: reason || "ready", branch: "fix-" + i, path: "/work/fix-" + i, head: "rev-one",
        merged: true, candidate: !reason, reasons: reason ? [reason] : [],
        changes: i === 1 ? ["?? local.txt"] : [], owners: i === 2 ? ["T10 dev-2"] : [], processes: [],
        archive: i === 3 ? "" : "reports/worktree-archives/" + i + "/manifest.json",
      })),
    } });
    const check = {
      created_at: stamp, path: "browser.test.cjs", command: "node --test browser.test.cjs", head: "rev-two",
      environment: { playwright_chromium: "123.0" }, current_environment: { playwright_chromium: "124.0" },
    };
    const checks = [
      { ...check, id: "green", tree: "fixed", status: "passed", verified: true, needs_recheck: true,
        output: "Docker browser ready", previous_failure_id: "red", repair_diff: "+channel: chromium" },
      { ...check, id: "red", tree: "broken", status: "failed", output: "Docker browser failed" },
    ];
    return route.fulfill({ json: {
      current, threads: params.get("q") ? [{ ...thread, checks: kind === "history" ? checks : [] }] : [],
      mentions: [{ thread_id: "discussion", message_id: "m1", created_at: stamp, role: "user", snippet: "See " + pr }],
    } });
  });
  const comparisons: Record<string, unknown>[] = [];
  await page.route("**/operations/analyze", r => {
    comparisons.push(r.request().postDataJSON());
    return r.fulfill({ json: { head: "rev-three", tree: "new", version: "3", artifact_ref: { ref: "proof" },
      advice: { mode: "direct", reason: "Version changed. Repeat the check.", tasks: [], files: [], tests: [],
        risks: [], questions: [], steps: ["Start Chromium"] } } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  if (!await page.getByTestId("mb-right-surface").isVisible()) await page.getByTestId("mb-toggle-right-btn").click();
  await page.getByTestId("mb-surface-tab-operations").click();
  await page.getByTestId("mb-ops-evidence").click();
  const panel = page.getByTestId("mb-evidence");
  const query = panel.getByTestId("mb-evidence-query");
  await query.fill(pr);
  await query.press("Enter");
  await expect(panel.getByTestId("mb-evidence-thread")).toContainText("rev-two");
  await expect(panel.getByTestId("mb-evidence-thread")).toContainText("rev-one");
  await expect(panel.getByTestId("mb-evidence-mention")).toContainText("discussion");
  await panel.getByTestId("mb-evidence-link").click();
  await expect(panel).toContainText("ORD-14 → " + pr);
  expect(patch).toHaveLength(0);
  await panel.getByRole("button", { name: "Confirm replacement" }).click();
  await expect(panel).toContainText("Current thread link · " + pr);
  expect(patch).toEqual([{ linked_issue: { url: pr }, expected_link_digest: "old" }]);
  await page.screenshot({ path: info.outputPath("issue-links.png") });
  await panel.getByTestId("mb-evidence-history").click();
  await query.fill("Docker");
  await query.press("Enter");
  await expect(panel).toContainText("Failed attempt");
  await panel.getByText("Recheck required", { exact: false }).click();
  await expect(panel.getByText("Docker browser ready")).toBeVisible();
  await expect(panel).toContainText("124.0");
  await panel.getByRole("button", { name: "Compare with current worktree" }).click();
  await expect(panel).toContainText("Version changed. Repeat the check.");
  expect(comparisons).toHaveLength(1);
  expect(comparisons[0]).toMatchObject({ source_thread: thread.thread_id, repair_id: "green", kind: "history",
    checkout_id: "primary", confirmed: true });
  expect(comparisons[0]).not.toHaveProperty("repair_diff");
  await page.screenshot({ path: info.outputPath("history-recheck.png") });
  await panel.getByTestId("mb-evidence-worktrees").click();
  await expect(panel.getByTestId("mb-evidence-tree")).toHaveCount(4);
  await expect(panel.getByText("Candidate", { exact: true })).toHaveCount(1);
  await expect(panel).toContainText("local.txt");
  await expect(panel).toContainText("T10 dev-2");
  await expect(panel).toContainText("Missing or invalid archive");
  await page.screenshot({ path: info.outputPath("worktrees-readonly.png") });
  await panel.getByTestId("mb-evidence-memory").click();
  await expect(panel).toContainText("AGENTS.md");
  await expect(panel).toContainText("Run focused tests first");
  await page.screenshot({ path: info.outputPath("memory-sources.png") });
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});
