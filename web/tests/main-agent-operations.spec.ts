import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("handoff requires evidence, CI registration is scoped and analysis goes to a draft", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  const scope = { project_id: "ui-review", thread_id: "orders" };
  const head = "c".repeat(40);
  const sent: Record<string, unknown>[] = [];
  await page.route("**/main-bot/model-catalog?**", r => r.fulfill({ json: {
    backend: "codex-headless", models: [
      { model: "gpt-6.2-astra", label: "GPT-6.2-Astra", default: true, default_effort: "medium", efforts: ["medium"] },
      { model: "gpt-6-astra", label: "GPT-6-Astra", default_effort: "medium", efforts: ["medium", "high"] },
    ],
  } }));
  await page.route("**/main-bot/overview*", r => r.fulfill({ json: {
    ...scope, default_thread_id: "orders", conversation_id: "kanban-agent:ui-review",
    threads: [{ ...scope, title: "Order totals", bucket: "active" }], counts: {}, child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/*/recovery*", r => r.fulfill({ json: {
    ...scope, pending: [], runs: [], workers: [], requirements: [], reviews: [], ci: [],
  } }));
  await page.route("**/main-bot/threads/*/review?*", r => r.fulfill({ json: {
    head, workspace_tree: "orders-v2", checkout_id: "primary", checkpoint_id: "", check_id: "",
    branch: "main", target_tree: "orders-v2", base_tree: "orders-v1", files: [], rows: [], turns: [], checks: [], tests: [],
  } }));
  const check = { id: "check-1", status: "failed", check: "unit", step: "verify", repository: "shop/orders",
    failed_tests: ["total.test.cjs"], source_ref: "run/5/log", evidence_ref: "artifacts/ci.json",
    run_id: "run-5", checkout_id: "primary", head };
  let owner = "alice";
  const browser = "bob";
  await page.route("**/main-bot/threads/orders/operations/*", r => {
    const body = r.request().postDataJSON();
    const op = r.request().url().split("/").pop();
    sent.push({ op, ...body });
    switch (op) {
      case "register": return r.fulfill({ json: { browser } });
      case "handoff":
        if (body.action === "accept") owner = browser;
        return r.fulfill({ json: {
          browser, head, goal: "Reject negative quantities", cwd: "/workspace/studio", branch: "main", version: "version2",
          files: [{ path: "total.cjs", additions: 1, deletions: 1 }], total_files: 1, untested: ["total.test.cjs"],
          tree: "version2", checks: [], history: [],
          handoff: { owner, recipient: owner === "alice" ? browser : "", next_step: "Verify cart", revision: "r1", version: "version2" },
        } });
      case "ci-list": return r.fulfill({ json: { items: [
        { ...check, id: "unconfirmed", status: "needs_evidence", created_at: "2026-12-17T04:11:00Z",
          failed_tests: [], source_ref: "", evidence_ref: "", run_id: "run-4" },
        { ...check, received_at: "2026-12-17T04:12:00Z" },
      ] } });
      case "ci-wait": return r.fulfill({ json: { ...check, id: "check-2", callback_token: "fixture-only" } });
      case "analyze":
        if (body.model === "gpt-6.2-astra") return r.fulfill({ status: 409, json: {
          detail: "The provider rejected this model. Choose another model in chat. · gpt-6.2-astra",
        } });
        if (body.verify_version) return r.fulfill({ json: { version: "v2" } });
        return r.fulfill({ json: { head, version: "v2", tree: "version2", artifact_ref: { ref: "analysis.json" },
          advice: { mode: "worker", reason: "One isolated change", tasks: ["orders"], files: ["total.cjs"],
            tests: ["total.test.cjs"], questions: [], risks: ["negative input"], steps: ["Verify cart"] } } });
      default: return r.abort();
    }
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  await page.getByTestId("mb-header-diff-pill").click();
  await page.getByTestId("mb-surface-tab-operations").click();
  const panel = page.getByTestId("mb-pane-operations");
  const button = (name: string) => panel.getByRole("button", { name, exact: true });
  await button("Handoff").click();
  await button("Identify this browser").click();
  await expect(panel).toContainText("Verify cart");
  await expect(panel).toContainText("total.test.cjs");
  await page.screenshot({ path: info.outputPath("handoff.png") });
  await button("Accept write access").click();
  await expect(panel).toContainText("This browser");
  expect(sent.at(-1)).toMatchObject({ action: "accept", revision: "r1", version: "version2", checkout_id: "primary" });
  await button("CI").click();
  await expect(panel).toContainText("run/5/log");
  await expect(panel.locator('time[datetime="2026-12-17T04:11:00Z"]')).toBeVisible();
  await expect(panel.locator('time[datetime="2026-12-17T04:12:00Z"]')).toBeVisible();
  const pending = panel.locator("section").filter({ hasText: "run-4" }).last();
  await expect(pending).toContainText("Evidence needed");
  await expect(pending).toContainText("summary");
  await expect(pending).toContainText("source_ref");
  await expect(pending).not.toContainText("needs_evidence");
  await panel.locator("summary").click();
  for (const [name, value] of [["Repository (org/repo)", "shop/orders"], ["CI run ID", "run-6"],
    ["Waiting step", "verify"], ["Check name", "integration"]]) {
    await panel.getByLabel(name).fill(value);
  }
  await button("Register this check").click();
  await expect(panel).toContainText("/ci/check-2/result");
  await expect(panel).not.toContainText("fixture-only");
  await page.evaluate(() => Object.defineProperty(navigator, "clipboard", { value: undefined }));
  await button("Copy X-ZF-CI-Token").click();
  await panel.getByText("Reveal token to copy manually").click();
  await expect(panel.getByLabel("X-ZF-CI-Token")).toHaveValue("fixture-only");
  await button("Forget token").click();
  await expect(panel.getByLabel("X-ZF-CI-Token")).toHaveCount(0);
  expect(sent.find(s => s.op === "ci-wait")).toMatchObject({ head, check: "integration", run_id: "run-6" });
  await button("Investigate CI result").click();
  await expect(panel.getByRole("alert")).toContainText("Choose another model in chat. · gpt-6.2-astra");
  const picker = page.getByTestId("agent-model-picker");
  const menu = page.getByRole("dialog", { name: "Choose agent and model" });
  await picker.click();
  await menu.getByRole("button", { name: "Codex · GPT-6-Astra", exact: true }).click();
  await menu.getByRole("button", { name: "High", exact: true }).click();
  await expect(panel.getByRole("alert")).toHaveCount(0);
  await expect(panel.getByTestId("mb-analysis-model")).toContainText("gpt-6-astra · high");
  await button("Investigate CI result").click();
  await expect(panel).toContainText("One isolated change");
  await button("Plan a change").click();
  await panel.getByLabel("Proposed requirement or objective").fill("Reject negatives");
  await button("Analyze with Agent").click();
  await expect(panel).toContainText("negative input");
  await picker.click();
  await menu.getByRole("button", { name: "Medium", exact: true }).click();
  await expect(button("Check version and add to draft")).toHaveCount(0);
  await expect(panel.getByLabel("Proposed requirement or objective")).toHaveValue("Reject negatives");
  await button("Execution mode").click();
  await button("Analyze with Agent").click();
  await expect(panel).toContainText("One worker");
  await page.screenshot({ path: info.outputPath("analysis.png") });
  await button("Check version and add to draft").click();
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue(/Reject negatives[\s\S]*Verify cart/);
  expect(sent.filter(s => s.op === "analyze").map(s => [s.kind, s.model, s.reasoning_effort])).toEqual([
    ["ci", "gpt-6.2-astra", "medium"], ["ci", "gpt-6-astra", "high"], ["impact", "gpt-6-astra", "high"],
    ["mode", "gpt-6-astra", "medium"], ["mode", "gpt-6-astra", "medium"],
  ]);
  expect(sent.at(-1)).toMatchObject({ verify_version: "v2", verify_ref: "analysis.json" });
  expect(writes.some(w => w.path.endsWith("chat-orchestrator"))).toBeFalsy();

  await button("Handoff").click();
  await button("Identify this browser").click();
  let environmentBusy = true;
  await page.route("**/actions/task-escalate-from-l1", route => {
    if (environmentBusy) return route.fulfill({ status: 409, json: {
      detail: "The checkout environment is in use by a provider, service or test. Wait for it to exit and retry.",
    } });
    sent.push(route.request().postDataJSON().payload);
    return route.fulfill({ json: { ok: true, task_id: "BUG-102", status: "escalated" } });
  });
  await panel.getByLabel("Task title").fill("Restore totals");
  await panel.getByRole("group", { name: "Task type" }).getByText("Bug").click();
  await panel.getByRole("button", { name: /Confirm handoff/ }).click();
  await expect(panel.getByRole("alert")).toContainText("environment is in use");
  await expect(panel.getByLabel("Task title")).toHaveValue("Restore totals");
  environmentBusy = false;
  await panel.getByRole("button", { name: /Confirm handoff/ }).click();
  await expect(panel.getByRole("link", { name: /BUG-102/ })).toHaveAttribute("href", /task=BUG-102/);
  expect(sent.at(-1)).toMatchObject({ thread_id: "orders", worktree_path: "/workspace/studio", work_type: "bugfix",
    handoff_version: "version2", include_untracked: [], workflow_name: "IssueFlow" });
  await expect(page.getByTestId("mb-composer-textarea")).toHaveCount(0);
  await expect(page.locator(".mb-handoff-notice a")).toHaveAttribute("href", /task=BUG-102/);
  await page.screenshot({ path: info.outputPath("handoff-read-only.png") });
  expect(errors).toEqual([]);
});
