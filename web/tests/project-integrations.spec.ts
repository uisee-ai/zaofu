import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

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
async function install(page: Page, options: { ambiguous?: boolean; bound?: boolean } = {}) {
  const { errors } = await installUiFixture(page);
  const actions: string[] = [];
  let bound = options.bound;
  await page.route(/\/projects\/ui-review\/integrations$/, async (route) => {
    const req = route.request();
    const json = (value: unknown) => route.fulfill({ json: value });
    if (req.method() === "GET")
      return json({
        ...base,
        connections: [account],
        bindings: bound ? [binding] : [],
        items: bound ? [bug, feature] : [],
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
        return json({ description: "Observed on Friday", comments: [], changes: [], routes: [], dirty: false });
      default:
        return route.abort();
    }
  });
  return { errors, actions };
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
  await expect(rows.filter({ hasText: "UI-101" })).toBeVisible();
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
