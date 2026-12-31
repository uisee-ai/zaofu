import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test("Fanouts waits for the snapshot and a single click opens Candidates", async ({page}) => {
  await installUiFixture(page);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/snapshot/observability", async route => {
    await gate;
    await route.fallback();
  });
  await page.goto("/?project=ui-review&page=fanouts");
  const cockpit = page.getByTestId("observability-page");
  await expect(cockpit.locator(".observability-strip")).toContainText("Snapshot pending");
  await expect(cockpit).not.toContainText("No fanout executions yet");
  await expect(cockpit).not.toContainText("0 agents");
  await expect(cockpit.getByRole("button", {name:"Candidates",exact:true})).toBeVisible();
  release();
  await expect(cockpit).toContainText("No fanout executions yet");
  await cockpit.getByRole("button", {name:/^Candidates/}).click();
  await expect(cockpit).toContainText("No candidates yet");
  await expect(page).toHaveURL(/obs_tab=candidates/);
  await page.reload();
  await expect(cockpit.getByRole("button", {name:/^Candidates/})).toHaveClass(/active/);
});

test("Settings can read the selected workspace before a light snapshot", async ({page}) => {
  await installUiFixture(page);
  const project = { project_id: "ui-review", name: "Kite fixture", root: "/kite",
    state_dir_hint: "relative-only", state_dir_resolved: "/kite/state", can_open_board: true };
  await page.route("**/workspace/projects", route => route.fulfill({json:{
    active_project_id:"other", items: [{...project, project_id:"other", name:"Other project"}, project],
  }}));
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/snapshot/light", async route => { await gate; await route.fallback(); });
  try {
    await page.goto("/?project=ui-review&page=settings");
    for (const value of [project.name, project.root, project.state_dir_resolved]) {
      await expect(page.locator(".settings-readonly").filter({hasText: new RegExp("^" + value + "$")})).toBeVisible();
    }
    const offsets = await page.locator(".settings-readonly").evaluateAll(rows => rows.map(row => row.getBoundingClientRect().left));
    expect(new Set(offsets).size).toBe(1);
  } finally { release(); }
});

test("More keeps the exact task field inside narrow trace viewports", async ({page}) => {
  await installUiFixture(page);
  await page.setViewportSize({width:390,height:844});
  await page.goto("/?project=ui-review&page=traces");
  await page.locator(".trace-more-filters summary").click();
  const panel = page.locator(".trace-more-popover");
  await panel.locator("input").fill("TASK-KITE-R2-10");
  for (const width of [320, 390, 480, 600, 768]) {
    await page.setViewportSize({width,height:844});
    const rect = await panel.boundingBox();
    expect(rect?.x).toBeGreaterThanOrEqual(0);
    expect(rect!.x + rect!.width).toBeLessThanOrEqual(width);
    expect(await panel.evaluate(element => element.scrollWidth <= element.clientWidth)).toBeTruthy();
    const input = await panel.locator("input").boundingBox();
    expect(input!.height).toBeGreaterThanOrEqual(34);
    if (width <= 600) expect(input!.width).toBeGreaterThan(rect!.width - 40);
  }
});
