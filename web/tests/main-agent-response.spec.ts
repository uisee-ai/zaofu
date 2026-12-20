import { expect, test, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

test.use({ locale: "en-US" });

async function conversation(page: Page, state: string, handedOff = false, plain = false) {
  const fixture = await installUiFixture(page);
  const thread = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  const started = Date.now() - 12_000;
  const iso = (offset: number) => new Date(started + offset).toISOString();
  await page.route("**/main-bot/overview*", route => route.fulfill({ json: {
    ...thread, default_thread_id: thread.thread_id, counts: {},
    threads: handedOff ? [{ ...thread, l1_read_only_lock: { read_only: true, task_id: "FEAT-1" } }] : [],
    child_activities: [], git_hooks: {},
  } }));
  await page.route("**/main-bot/threads/orders/checkpoints", route => route.fulfill({ json: {
    checkpoints: [{ ...thread, message_id: "question", turn_id: "current", checkpoint_id: "before" }],
  } }));
  await page.route("**/main-bot/turns/current/diagnostics", route => route.fulfill({ json: {
    turn_id: "current", tokens_in: 12, tokens_out: 0, token_scope: "last_request",
  } }));
  await page.route("**/webchat/runtime?**", route => {
    const finished = ["completed", "cancelled", "failed"].includes(state);
    return route.fulfill({ json: {
      ...thread, capabilities: {}, interactions: [], queue: [], threads: [], artifacts: [],
      turns: [{ ...thread, turn_id: "current", state, backend: "codex-headless", request: { payload: { model: "example-model" } },
        created_at: iso(-4000), updated_at: iso(8000), started_at: iso(0), ended_at: finished ? iso(8000) : undefined,
        terminal_reason: state === "failed" ? "Check failed" : "" }],
      messages: [
        { role: "user", message_id: "question", created_at: iso(-4000), content: "Check order discounts" },
        ...(state === "completed" ? [{ role: "assistant", message_id: "answer", attachment_refs: [{turn_id: "current"}],
          content: "Discounts are correct.", created_at: iso(8000) }] : []),
      ],
      context_dividers: plain ? [
        { id: "handoff", kind: "handoff", message_id: "question", sources: ["claude-headless"], target: "codex-headless" },
      ] : [],
      turn_parts: { current: plain ? [] : [
        {kind: "tool", state: "committed", refs: { tool_name: "Read", file_path: "cart.ts" }},
        {kind: "tool", state: "committed", refs: { tool_name: "Shell", command: "/bin/zsh -lc 'npm test'", tool_call_id: "test" }},
        ...(finished ? [{ kind: "tool_result", preview: "Checked cart totals", refs: { tool_call_id: "test" } }] : []),
      ] },
    } });
  });
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("mb-turn-user")).toHaveCount(1);
  return { ...fixture, update(next: string) { state = next; } };
}

test("live activity folds into a stable duration with tool details and preserves the final answer", async ({ page }, info) => {
  const { errors, update } = await conversation(page, "running");
  const toggle = page.getByTestId("mb-response-toggle");
  const reply = page.getByTestId("mb-turn-assistant");
  const clock = reply.getByRole("status");
  await expect(clock).toHaveText(/Working for \d+s/);
  const initial = await clock.innerText();
  await expect.poll(() => clock.innerText()).not.toBe(initial);
  await expect(toggle).toHaveAccessibleName("Running npm");
  await expect(reply).not.toContainText(/zsh|npm test/);
  await expect(reply).not.toContainText("cart.ts");
  await expect(reply).not.toContainText("example-model");
  await page.screenshot({ path: info.outputPath("working.png") });
  await toggle.click();
  await expect(reply).toContainText("cart.ts");
  update("completed");
  await expect(toggle).toHaveText(/Worked for\s*8s/);
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).toHaveAccessibleName("Worked for 8s");
  await expect(page.getByTestId("mb-response-latest")).toHaveCount(0);
  await expect(reply).toContainText("Discounts are correct.");
  await expect(reply).not.toContainText(/Generating|Checkpoint saved|files? touched|npm test|example-model/);
  await page.screenshot({ path: info.outputPath("completed.png") });
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(reply).not.toContainText(/example-model|New session|Session resumed|Handoff|tokens|characters/i);
  await expect(reply.getByTestId("mb-turn-usage")).toHaveCount(0);
  await expect(reply.getByTestId("mb-context-usage")).toHaveCount(0);
  await expect(reply.getByTestId("mb-part-card-shell")).toHaveCount(1);
  const shell = reply.getByTestId("mb-part-card-shell");
  await expect(shell).toHaveText("npm test");
  await shell.getByRole("button").click();
  await expect(shell).toContainText("/bin/zsh -lc 'npm test'");
  await expect(reply).toContainText("Checked cart totals");
  await toggle.click();
  await expect(reply).not.toContainText("Checked cart totals");
  await expect(toggle).toHaveText(/Worked for\s*8s/);
  const edit = page.getByTitle("Edit from here");
  await edit.focus();
  await expect(edit.locator("..")).toHaveCSS("opacity", "1");
  expect(errors).toEqual([]);
});

for (const [state, label] of [["waiting_input", "Waiting for your input"], ["cancelled", "Stopped"], ["failed", "Failed"]]) {
  test(`narrow response preserves ${state} without presenting it as running`, async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const { errors } = await conversation(page, state);
    const response = page.getByTestId("mb-response");
    await expect(response).toContainText(label);
    await expect(response).not.toContainText(/Working|npm test/);
    if (state === "waiting_input") await expect(response).not.toContainText(/\d+s/);
    else await expect(response).toContainText("8s");
    if (state === "failed") {
      const diagnostics = page.getByTestId("mb-diagnostics-current");
      await expect(diagnostics).toContainText("Check failed");
      await page.getByTestId("mb-diagnostics-toggle-current").click();
      await expect(diagnostics).toContainText("Last request tokens");
      await expect(diagnostics).toContainText("12 in / 0 out");
      await diagnostics.getByRole("button", { name: "Add to draft" }).click();
      await expect(page.getByTestId("mb-composer-textarea")).toHaveValue("Check order discounts");
    }
    expect(await response.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBeTruthy();
    await page.screenshot({ path: info.outputPath(state + ".png") });
    expect(errors).toEqual([]);
  });
}

test("adding a failed question preserves unsent text and never submits a duplicate", async ({ page }) => {
  const { writes, errors } = await conversation(page, "failed");
  const box = page.getByTestId("mb-composer-textarea");
  const restore = page.getByTestId("mb-diagnostics-current").getByRole("button", { name: "Add to draft" });
  await box.fill("Members must get HTTP 403.");
  await restore.click();
  await expect(box).toHaveValue("Check order discounts\n\nMembers must get HTTP 403.");
  await restore.click();
  await expect(box).toHaveValue("Check order discounts\n\nMembers must get HTTP 403.");
  expect(writes.filter(w => w.path.endsWith("/chat-orchestrator"))).toHaveLength(0);
  expect(errors).toEqual([]);
});

test("a transferred failure offers inspection without actions that need the original composer", async ({ page }) => {
  await conversation(page, "failed", true);
  await expect(page.locator(".mb-handoff-notice a")).toHaveText("FEAT-1");
  await expect(page.getByTestId("mb-diagnostics-current")).toBeVisible();
  await expect(page.getByRole("button", { name: "Add to draft" })).toHaveCount(0);
  await expect(page.getByTitle("Reply quoting this turn")).toHaveCount(0);
  await expect(page.getByTitle("Edit from here")).toHaveCount(0);
  await expect(page.getByTitle("Fork thread from here")).toHaveCount(1);
});

test("plain replies omit work details and confirmed handoffs belong to the prompt", async ({ page }) => {
  const { errors } = await conversation(page, "completed", false, true);
  const answer = page.getByTestId("mb-turn-assistant");
  await expect(answer).toContainText("Discounts are correct.");
  await expect(answer.getByTestId("mb-response")).toHaveCount(0);
  await expect(page.getByTestId("mb-divider-handoff")).toContainText("Context handoff · Claude → Codex");
  await expect(answer).not.toContainText(/New session|Context handoff|Worked for/);
  expect(errors).toEqual([]);
});
