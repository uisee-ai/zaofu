import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("switch from all changes to one turn, request a repair from consecutive old lines and inspect a rerun", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  let tree = "start123";
  const choice = { path: "total.test.cjs", command: "node --test --test-reporter=tap -- ./total.test.cjs", blob: "testcode" };
  const checks: Record<string, unknown>[] = [];
  const checksSent: Record<string, unknown>[] = [];
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "orders",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/*/review?*", (route) => {
    const query = new URL(route.request().url()).searchParams;
    const checkpoint = query.get("checkpoint_id") || "";
    const check = query.get("check_id") || "";
    const target = checkpoint ? "start123" : check ? "fixed123" : tree;
    const rows = [
      ...(!checkpoint ? [{ kind: "header", file: "total.cjs", text: "total.cjs" }] : []),
      ...(!check ? [
        { kind: "header", file: "cart.ts", text: "cart.ts" },
        { kind: "del", side: "old", lineNumber: 10, file: "cart.ts", text: "-old ten" },
        { kind: "del", side: "old", lineNumber: 11, file: "cart.ts", text: "-old eleven" },
      ] : []),
    ];
    return route.fulfill({ json: {
      checkout_id: query.get("checkout_id"), checkpoint_id: checkpoint, check_id: check,
      branch: "main", head: "1234567", workspace_tree: tree, target_tree: target, stale: target !== tree,
      base_tree: checkpoint ? "previous" : check ? "start123" : "original",
      additions: 0, deletions: 2, files: [], rows,
      turns: [{ checkpoint_id: "trim", turn_id: "turn-two", title: "Trim two lines" }],
      tests: [choice], checks: checks.map((item) => ({ ...item, stale: item.tree !== tree })),
    } });
  });
  await page.route("**/main-bot/threads/orders/review/checks", (route) => {
    const body = route.request().postDataJSON();
    checksSent.push(body);
    const passed = tree === "fixed123";
    const check = {
      ...choice, tree: body.tree, head: body.head, id: passed ? "green" : "red",
      status: passed ? "passed" : "failed", summary: "negative quantity",
      created_at: "2026-12-01T00:01:00Z", previous_failure_id: passed ? "red" : "",
    };
    checks.unshift(check);
    return route.fulfill({ json: { check } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  await page.getByTestId("mb-header-diff-pill").click();
  const viewer = page.getByTestId("mb-diff-viewer");
  const scope = page.getByTestId("mb-review-scope");
  await expect(viewer).toContainText("total.cjs");
  await scope.selectOption("trim");
  await expect(viewer).not.toContainText("total.cjs");
  const deletions = viewer.getByTestId("mb-diff-line-del");
  await expect(deletions.locator(".mb-diff-ln")).toHaveText(["10", "11"]);
  await page.getByTestId("mb-run-review-test").click();
  const results = page.getByTestId("mb-review-check");
  await expect(results).toContainText("failed");
  for (const [index, note] of ["restore guard", "restore exception"].entries()) {
    await deletions.nth(index).click();
    await page.getByTestId("mb-diff-note-input").fill(note);
    await page.getByTestId("mb-diff-note-save-btn").click();
  }
  await expect(page.getByTestId("mb-review-notes-banner")).toContainText("Old 11");
  await page.screenshot({ path: info.outputPath("review-lines.png") });
  await page.getByTestId("mb-send-review-notes-btn").click();
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => writes.filter((row) => row.path.endsWith("/chat-orchestrator")).length).toBe(1);
  const repair = writes.find((row) => row.path.endsWith("/chat-orchestrator"))!.body.payload as Record<string, unknown>;
  expect(repair.message).toContain("cart.ts (old:10)");
  expect(repair.message).toContain("cart.ts (old:11)");
  expect(repair.review_notes).toMatchObject([10, 11].map((lineNumber) => ({
    side: "old", lineNumber, checkpointId: "trim", targetTree: "start123", checkoutId: "primary", threadId: "orders",
  })));
  tree = "fixed123";
  await page.getByTestId("mb-review-refresh").click();
  await expect(page.getByTestId("mb-pane-diff").getByRole("alert")).toContainText("reselect");
  await expect(deletions.first()).toBeDisabled();
  await expect(results).toContainText("Stale");
  await page.getByTestId("mb-run-review-test").click();
  await expect(results.first()).toContainText("passed");
  await results.first().locator("summary").click();
  await results.first().getByRole("button", { name: /View repair diff/ }).click();
  await expect(scope).toHaveValue("check:green");
  await expect(viewer).toContainText("total.cjs");
  await expect(viewer).not.toContainText("cart.ts");
  await page.screenshot({ path: info.outputPath("review-rerun.png") });
  expect(checksSent).toMatchObject(["start123", "fixed123"].map((version) => ({
    ...choice, confirmed: true, tree: version, head: "1234567", checkout_id: "primary", request_id: expect.any(String),
  })));
  tree = "edited";
  await page.getByTestId("mb-review-refresh").click();
  await expect(results.first()).toContainText("Stale");
  expect(errors).toEqual([]);
});

test("a reply opens its frozen diff and never counts reads, another turn or workspace edits", async ({page}, info) => {
  const { errors } = await installUiFixture(page);
  const thread = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  await page.route("**/main-bot/overview*", r => r.fulfill({json: {
    ...thread, default_thread_id: thread.thread_id, counts: {}, threads: [], child_activities: [], git_hooks: {},
  }}));
  await page.route("**/webchat/runtime?**", r => r.fulfill({json: {
    ...thread, queue: [], threads: [], interactions: [], artifacts: [],
    turns: ["read", "edit"].map((turn_id, i) => ({ ...thread, state: "completed", turn_id,
      created_at: `2026-12-01T00:0${2-i}:00Z`, started_at: `2026-12-01T00:0${2-i}:00Z`,
      ended_at: `2026-12-01T00:0${2-i}:32Z` })),
    messages: ["edit", "read"].map((id,i) => ({
      role: "assistant", message_id: id, created_at: `2026-12-01T00:0${i+1}:32Z`,
      content: id === "edit" ? "Updated the calculation." : "Checked the requirements.", attachment_refs: [{turn_id:id}],
    })),
    turn_parts: { read: [{kind:"tool", refs:{tool_name:"Read", file_path:"notes.md"}}] },
  }}));
  let workspaceFile = "later.ts";
  await page.route("**/main-bot/threads/orders/review?*", r => {
    const query = new URL(r.request().url()).searchParams;
    const checkpoint = query.get("checkpoint_id") || "";
    return r.fulfill({json: {
      checkout_id: query.get("checkout_id"), workspace_tree: "live", target_tree: checkpoint ? "then" : "live",
      base_tree: "base", head: "head", checkpoint_id: checkpoint, branch: "main", stale: Boolean(checkpoint),
      tests: [], checks: [], files: [], additions: checkpoint ? 2 : 41, deletions: 1,
      turns: [
        {checkpoint_id: "other", turn_id: "other", title: "Another task", changes:{files:3, additions:99, deletions:0}},
        {checkpoint_id: "before", turn_id: "edit", title: "Update totals", changes:{files:1, additions:2, deletions:1}},
        {checkpoint_id: "read-only", turn_id: "read", title: "Read notes", changes:null},
      ],
      rows: [{kind:"header", file:"cart.ts", text: checkpoint === "before" ? "cart.ts" : workspaceFile}],
    }});
  });
  await page.goto("/?project=ui-review&page=chat");
  const summary = page.getByTestId("mb-turn-changes");
  await expect(summary).toHaveCount(1);
  await expect(summary).toHaveText(/1 file changed\+2−1View changes/);
  await expect(page.getByTestId("mb-turn-assistant").filter({hasText:"Checked the requirements."})).not.toContainText("View changes");
  workspaceFile = "external.ts";
  const workspace = page.getByTestId("mb-header-diff-pill");
  await workspace.click();
  await expect(page.getByTestId("mb-diff-viewer")).toContainText(workspaceFile);
  await summary.click();
  await expect(page.getByTestId("mb-review-scope")).toHaveValue("before");
  await expect(page.getByTestId("mb-diff-viewer")).toContainText("cart.ts");
  await page.screenshot({path: info.outputPath("turn-diff.png")});
  workspaceFile = "restored.ts";
  await workspace.click();
  await expect(page.getByTestId("mb-review-scope")).toHaveValue("");
  await expect(page.getByTestId("mb-diff-viewer")).toContainText(workspaceFile);
  expect(errors).toEqual([]);
});
