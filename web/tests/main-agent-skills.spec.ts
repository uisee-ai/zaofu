import { expect, test } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

test("skill suggestions follow checkout and provider, insertion only references the skill", async ({ page }, info) => {
  const { errors, writes } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/model-catalog?**", (route) => {
    const backend = new URL(route.request().url()).searchParams.get("backend");
    const label = backend === "codex-headless" ? "GPT-6" : "Gemini Carbon";
    return route.fulfill({ json: { backend, models: [{
      model: label.toLowerCase().replace(" ", "-"), label, default: true, default_effort: "medium", efforts: ["medium", "high"],
    }] } });
  });
  await page.route("**/main-bot/skills-commands?**", (route) => {
    const params = new URL(route.request().url()).searchParams;
    const provider = params.get("provider");
    const checkout = params.get("checkout_id");
    const id = checkout === "primary" ? "primary-only" : checkout === "linked" ? "review" : "wrong-checkout";
    const native = provider === "antigravity-headless";
    const source = `skills/${id}/SKILL.md`;
    return route.fulfill({ json: { commands: [], skills: [{
      id, name: `$${id}`, kind: "skill", description: "Review changes", source, publication: "developer_mirrors",
      mirror_status: native ? "not_applicable" : (checkout === "linked" ? "drifted" : "matched"),
      provider_source: native ? `.agy/${source}` : "", mirror_source: native ? "" : `.codex/${source}`,
    }, ...["explicit_only", "role_or_on_demand"].map((publication) => ({
      id: publication, name: `$special-${publication}`, publication, kind: "skill",
      description: "Special method", source: "", mirror_status: "not_applicable",
      provider_source: "", mirror_source: "",
    }))] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const trigger = page.getByTestId("agent-model-picker");
  await expect(trigger).toContainText("GPT-6");
  const draft = page.getByTestId("mb-composer-textarea");
  const menu = page.getByTestId("mb-autocomplete-popover");
  await draft.fill("$");
  await expect(menu).toContainText("skills/primary-only/SKILL.md");
  await expect(menu).toContainText("Codex · .codex/skills");
  await expect(menu).not.toContainText("No project entry");
  await expect(menu).toContainText("Mirror matches");
  await expect(menu).not.toContainText("$special");
  await draft.fill("$special");
  await expect(menu).toContainText("Explicit invocation only");
  await expect(menu).toContainText("Role or on demand");
  await draft.fill("$");
  await page.getByRole("combobox", { name: "Worktree" }).selectOption("linked");
  await expect(menu).toContainText("skills/review/SKILL.md");
  await expect(menu).not.toContainText("primary-only");
  await expect(menu).toContainText("Files differ");
  await page.screenshot({ path: info.outputPath("skill-menu.png") });
  await draft.fill("");
  await trigger.click();
  const panel = page.getByRole("dialog", { name: "Choose agent and model" });
  await panel.getByRole("button", { name: "Antigravity", exact: true }).click();
  await panel.getByRole("button", { name: "Antigravity · Gemini Carbon" }).click();
  await panel.getByRole("button", { name: "High", exact: true }).click();
  await expect(trigger).toContainText("Gemini Carbon");
  await draft.fill("$rev");
  await expect(menu).toContainText("Antigravity · Project entry found");
  await expect(menu).not.toContainText("Files differ");
  await menu.getByRole("option").click();
  await expect(draft).toHaveValue("$review ");
  const refs = page.getByTestId("mb-skill-references");
  await expect(refs).toHaveText("Referenced · $review · Loading unconfirmed");
  await page.screenshot({ path: info.outputPath("skill-reference.png") });
  await draft.fill("$reviewer ");
  await expect(refs).toHaveCount(0);
  await draft.fill("$review Check this change");
  await page.getByTestId("mb-send-btn").click();
  await expect.poll(() => writes.find((w) => w.path.endsWith("/chat-orchestrator"))?.body.payload).toMatchObject({
    checkout_id: "linked", backend: "antigravity-headless", message: "$review Check this change",
  });
  expect(errors).toEqual([]);
});

test("Enter cannot send a partial skill while the menu is loading", async ({ page }) => {
  const { writes } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/main-bot/skills-commands?**", async (route) => {
    await pending;
    await route.fulfill({ json: { commands: [], skills: [] } });
  });
  await page.goto("/?project=ui-review&page=chat");
  const draft = page.getByTestId("mb-composer-textarea");
  const request = page.waitForRequest("**/main-bot/skills-commands?**");
  await draft.fill("$rev");
  await request;
  try {
    await draft.press("Enter");
    await draft.press("Tab");
    await expect(draft).toBeFocused();
    await expect(draft).toHaveValue("$rev");
    expect(writes.filter((w) => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
    await draft.press("Escape");
    await draft.press("Enter");
    await expect.poll(() => writes.find((w) => w.path.endsWith("/chat-orchestrator"))?.body.payload)
      .toMatchObject({ message: "$rev" });
  } finally {
    release();
  }
});

test("skill search distinguishes an empty checkout, hidden skills, no matches and errors", async ({ page }) => {
  const { writes } = await installUiFixture(page);
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", default_thread_id: "test-thread",
    counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  let catalog: object = { commands: [], skills: [] };
  await page.route("**/main-bot/skills-commands?**", (route) => route.fulfill({ json: catalog }));
  await page.goto("/?project=ui-review&page=chat");
  const draft = page.getByTestId("mb-composer-textarea");
  const hint = page.getByTestId("mb-skill-hint");
  await draft.fill("$");
  await expect(hint).toContainText("No skills available for this checkout and provider.");
  await draft.press("Escape");
  await expect(hint).toBeHidden();
  await expect(draft).toHaveValue("$");
  catalog = { commands: [], skills: [{
    id: "review", name: "$review", kind: "skill", description: "Review changes",
    publication: "explicit_only", source: "skills/review/SKILL.md",
  }] };
  await page.reload();
  await draft.fill("$");
  await expect(hint).toContainText("Type a skill name to search.");
  await draft.fill("$missing");
  await expect(hint).toContainText("No matching skills.");
  await draft.fill("$rev");
  await expect(hint).toBeHidden();
  await expect(page.getByTestId("mb-autocomplete-popover")).toContainText("$review");
  catalog = { commands: [], skills: [], skill_error: "unavailable" };
  await page.reload();
  await draft.fill("$");
  await expect(page.getByText("Skill list unavailable for this checkout.")).toBeVisible();
  await expect(hint).toBeHidden();
  await draft.press("Escape");
  await expect(page.getByText("Skill list unavailable for this checkout.")).toBeHidden();
  expect(writes.filter((w) => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
});
