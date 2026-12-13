import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ viewport: { width: 1440, height: 960 }, locale: "en-US" });

async function openAgent(page: Page) {
  const { errors } = await installUiFixture(page);
  const project = {
    project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "test-thread",
  };
  const checkpoints = ["tests", "amount"].map((id) => ({
    ...project, checkpoint_id: id, turn_id: `turn-${id}`, message_id: `message-${id}`,
    tree_sha: "0123456789", head_sha: "1234567", branch: "main", checkout_id: "primary",
    prompt_preview: `Edit ${id}`, created_at: "2026-12-01T00:01:00Z",
  }));
  const requests: Record<string, unknown>[] = [];
  const previews: Record<string, unknown>[] = [];
  await page.route("**/main-bot/overview*", (route) => route.fulfill({ json: {
    ...project, default_thread_id: project.thread_id, counts: {}, threads: [], child_activities: [], git_hooks: {},
  } }));
  await page.route("**/webchat/runtime?**", (route) => route.fulfill({ json: {
    ...project, turns: [], queue: [], threads: [], interactions: [], artifacts: [],
    messages: ["amount", "tests", "unbound"].map((id, i) => ({
      message_id: `message-${id}`, role: "user", content: `Edit ${id}`, created_at: `2026-12-01T00:0${i}:00Z`,
    })),
  } }));
  await page.route("**/main-bot/threads/test-thread/checkpoints", (route) => route.fulfill({ json: { checkpoints } }));
  await page.route("**/main-bot/threads/test-thread/rewind/preview", (route) => {
    const body = route.request().postDataJSON();
    previews.push(body);
    return route.fulfill({ json: {
      ...body, branch: "main", head_sha: "1234567", preview_version: `version-${previews.length}`, messages: 2,
      overwrite: ["total.test.cjs"], preserve: ["total.cjs", "user notes.md"], staged: ["total.cjs"],
    } });
  });
  await page.route("**/main-bot/threads/test-thread/rewind", (route) => {
    const body = route.request().postDataJSON();
    requests.push(body);
    if (body.preview_version === "version-1") {
      return route.fulfill({ status: 409, json: { detail: "The worktree changed. Refresh the preview." } });
    }
    return route.fulfill({ json: { ok: true, files_restored: body.restore_files } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByRole("combobox", { name: "Worktree" })).toHaveValue("primary");
  if (!await page.getByTestId("mb-right-surface").isVisible()) await page.getByTestId("mb-toggle-right-btn").click();
  await expect(page.getByTestId("mb-surface-tab-checkpoints")).toHaveCount(0);
  await page.getByTestId("mb-surface-more-btn").click();
  await page.getByTestId("mb-menu-checkpoints").click();
  await expect(page.getByTestId("mb-surface-tab-checkpoints")).toHaveText(/Snapshot history/);
  await expect(page.getByTestId("mb-rewind-files-tests")).toBeVisible();
  return { errors, requests, previews };
}

test("Snapshot history previews retained edits, rejects stale confirmation and requires a fresh version", async ({ page }, info) => {
  const { errors, requests, previews } = await openAgent(page);
  await page.getByTestId("mb-composer-textarea").fill("Keep this draft");
  await page.getByTestId("mb-rewind-files-tests").click();
  const preview = page.getByTestId("mb-rewind-preview");
  const restore = page.getByTestId("mb-rewind-modal-chat-and-files");
  await expect(preview).toContainText("Overwrite or restore (1)");
  await expect(preview).toContainText("total.test.cjs");
  await expect(preview).toContainText("Keep current changes (2)");
  await expect(preview).toContainText("user notes.md");
  await expect(preview).toContainText("Keep staged changes (1)");
  expect(previews).toEqual([{ checkpoint_id: "tests", checkout_id: "primary" }]);
  expect(requests).toHaveLength(0);
  await page.screenshot({ path: info.outputPath("rewind-preview.png") });
  await restore.click();
  await expect(preview.getByRole("alert")).toContainText("worktree changed");
  await expect(restore).toBeDisabled();
  await preview.getByRole("button", { name: "Refresh preview" }).click();
  await restore.click();
  await expect(page.getByTestId("mb-rewind-modal")).toHaveCount(0);
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue("Keep this draft");
  expect(requests).toEqual(["version-1", "version-2"].map((preview_version) => ({
    checkpoint_id: "tests", checkout_id: "primary", restore_files: true, preview_version,
  })));
  expect(errors).toEqual([]);
});

test("Edit & Rewind uses the bound message and never falls back to the latest checkpoint", async ({ page }) => {
  const { errors, requests, previews } = await openAgent(page);
  const edit = page.getByTitle("Edit from here", { exact: true });
  await edit.last().click();
  await expect(page.getByTestId("mb-rewind-modal-chat-and-files")).toBeDisabled();
  await expect(page.getByTestId("mb-rewind-prompt-input")).toHaveValue("Edit unbound");
  await page.getByRole("button", { name: "Close rewind modal" }).click();
  expect(previews).toHaveLength(0);
  await edit.first().click();
  await expect(page.getByTestId("mb-rewind-modal-chat-and-files")).toBeEnabled();
  expect(previews).toEqual([{ checkpoint_id: "amount", checkout_id: "primary" }]);
  await page.getByTestId("mb-rewind-modal-chat-only").click();
  await expect(page.getByTestId("mb-composer-textarea")).toHaveValue("Edit amount");
  expect(requests).toEqual([{ checkpoint_id: "amount", checkout_id: "primary", restore_files: false }]);
  expect(errors).toEqual([]);
});
