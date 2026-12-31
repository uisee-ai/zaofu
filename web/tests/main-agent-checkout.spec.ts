import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

const chat = "/?project=ui-review&page=chat";
const primary = { id: "primary", path: "/workspace/studio", name: "studio", branch: "main", head: "1234567" };
const linked = { id: "linked", path: "/workspace/linked", name: "linked", branch: "feature", head: "7654321" };

async function setup(page: Page, single = false) {
  const fixture = await installUiFixture(page);
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  const trees = single ? [primary] : [primary, linked];
  const writes: unknown[] = [];
  await page.route("**/main-bot/checkouts*", route => {
    const request = route.request();
    if (request.method() === "POST") {
      const body = request.postDataJSON();
      writes.push(body);
      trees.push({ ...linked, id: "new", name: "new", branch: body.branch });
    }
    return route.fulfill({ json: {
      host: "test-host", default_id: "primary", worktrees: trees, branches: ["main", "feature", "other"],
      selected_id: "new",
    } });
  });
  await page.route("**/main-bot/checkouts/*/service?summary=1", route => route.fulfill({ json: {
    checkout_id: new URL(route.request().url()).pathname.split("/").at(-2), running: false, port: null, has_start: false,
  } }));
  const bar = page.getByRole("group", { name: "Git workspace" });
  const branch = bar.getByRole("button", { name: /^Branch ·/ });
  return { ...fixture, bar, branch, checkouts: writes };
}

test("one folder, keyboard branch actions, worktree creation and switching without losing the draft", async ({ page }, info) => {
  const { bar, branch, errors, checkouts } = await setup(page, true);
  await page.goto(chat);
  await expect(bar).toContainText("studio");
  await expect(bar.getByRole("combobox", { name: "Worktree" })).toHaveCount(0);
  await expect(bar).not.toContainText(/Pull|Push|Worktree service/);
  const draft = page.getByTestId("mb-composer-textarea");
  await draft.fill("Stay here");
  await branch.press("ArrowDown");
  const menu = page.getByRole("menu", { name: "Branch" });
  await expect(menu.getByRole("menuitem", { name: "Switch branch" })).toBeFocused();
  await page.keyboard.press("End");
  await expect(menu.getByRole("menuitem", { name: "View changes" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(branch).toBeFocused();
  await branch.click();
  await expect(menu).toBeInViewport({ ratio: 1 });
  expect((await menu.boundingBox())!.y).toBeGreaterThan((await branch.boundingBox())!.y);
  await page.screenshot({ path: info.outputPath("branch-actions.png") });
  await menu.getByRole("menuitem", { name: "New branch and worktree…" }).click();
  await page.getByLabel("New branch name").fill("feature/new");
  await page.getByRole("button", { name: "Create and select" }).click();
  await expect(branch).toHaveText("feature/new");
  expect(checkouts).toEqual([{ source: "primary", branch: "feature/new", create: true }]);
  await branch.click();
  await menu.getByRole("menuitem", { name: "Switch branch" }).click();
  await page.getByRole("searchbox").fill("MAIN");
  await page.getByRole("dialog", { name: "Switch branch" }).getByRole("button", { name: "main", exact: true }).click();
  await expect(branch).toHaveText("main");
  await expect(draft).toHaveValue("Stay here");
  await branch.click();
  await menu.getByRole("menuitem", { name: "View changes" }).click();
  await expect(page.getByTestId("mb-pane-diff")).toBeVisible();
  expect(errors).toEqual([]);
});

test("branch menu fits a narrow viewport and a removed selection can be recovered", async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 700 });
  const { bar, branch, errors } = await setup(page, true);
  await page.addInitScript(() => localStorage.setItem('zf.chat.checkout.v1:["ui-review","test-thread"]', "deleted"));
  await page.goto(chat);
  const worktree = bar.getByRole("combobox", { name: "Worktree" });
  await expect(worktree).toHaveValue("");
  await worktree.selectOption("primary");
  await expect(branch).toHaveText("main");
  await branch.click();
  const menu = page.getByRole("menu", { name: "Branch" });
  await expect(menu).toBeInViewport({ ratio: 1 });
  await page.screenshot({ path: info.outputPath("branch-narrow.png") });
  await menu.getByRole("menuitem", { name: "Manage worktrees" }).click();
  await expect(page.getByRole("dialog", { name: "Manage worktrees" })).toContainText("/workspace/studio");
  await page.keyboard.press("Escape");
  await expect(branch).toBeFocused();
  expect(errors).toEqual([]);
});

test("Pull and Push keep the selected checkout and never write before approval", async ({ page }, info) => {
  const { bar, branch, errors } = await setup(page);
  const actions: Record<string, unknown>[] = [];
  const binding = { connection: "acct", resource: "repo", name: "org/app", alias: "origin", transport: "https", branch: "release" };
  await page.route("**/api/projects/ui-review/integrations", route => {
    const req = route.request();
    const json = (data: object) => route.fulfill({ json: data });
    if (req.method() === "GET") return json({
      project: "ui-review", items: [], bindings: [], audit: [], repositories: { pull: binding, push: binding },
      connections: [{ id: "acct", identity: "operator", provider: "github", site: "https://github.com", status: "connected",
        resources: [{ id: "repo", url: "https://github.com/org/app" }], capabilities: ["git_read", "git_write"] }],
    });
    const body = req.postDataJSON();
    if (body.operation === "git-catalog") return json({
      policy: "managed", keys: [], remotes: ["pull", "push"].map(direction => ({ direction, alias: "origin", matches: [binding] })),
    });
    actions.push(body);
    if (body.operation === "git-confirm") return json({ outcome: "completed", after: "9876543" });
    return json({ ...binding, direction: body.direction, operation_id: "plan-" + body.direction, checkout: body.checkout,
      branch: "feature", target: body.branch, head: "7654321", remote: "1234567", ahead: 1, behind: 0, commits: ["7654321 reviewed"] });
  });
  await page.goto(chat);
  await bar.getByRole("combobox", { name: "Worktree" }).selectOption("linked");
  await expect(branch).toHaveText("feature");
  for (const label of ["Pull", "Push"]) {
    await branch.click();
    await page.getByRole("menuitem", { name: label }).click();
    const dialog = page.getByRole("dialog", { name: label });
    await expect(dialog.getByRole("button", { name: "Preview " + label })).toBeEnabled();
    await expect(dialog).not.toContainText(label === "Pull" ? "Push destination" : "Pull source");
    await dialog.getByRole("button", { name: "Preview " + label }).click();
    await expect(dialog).toContainText("7654321 reviewed");
    expect(actions.at(-1)).toMatchObject({ operation: "git-preview", direction: label.toLowerCase(), checkout: "linked", branch: "release" });
    expect(actions.filter(a => a.operation === "git-confirm")).toHaveLength(0);
    await dialog.getByRole("button", { name: "Cancel" }).click();
    if (label === "Push") {
      await dialog.getByRole("button", { name: "Preview Push" }).click();
      await page.screenshot({ path: info.outputPath("push-preview.png") });
      await dialog.getByRole("button", { name: "Confirm push" }).click();
      await expect(dialog).toContainText("completed");
      expect(actions.at(-1)).toMatchObject({ operation: "git-confirm", checkout: "linked", confirmed: true, operation_id: "plan-push" });
    }
    await dialog.getByRole("button", { name: "Close" }).click();
  }
  expect(actions.map(a => a.operation)).toEqual(["git-preview", "git-preview", "git-preview", "git-confirm"]);
  expect(errors).toEqual([]);
});
