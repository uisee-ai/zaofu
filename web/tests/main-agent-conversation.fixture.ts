import { expect, type Page } from "@playwright/test";
import { installUiFixture } from "./ui-alignment.fixture";

export async function conversation(page: Page, state: string, handedOff = false, plain = false, answer = "Discounts are correct.", beforeOpen?: () => Promise<void>) {
  const fixture = await installUiFixture(page);
  const thread = { project_id: "ui-review", conversation_id: "kanban-agent:ui-review", thread_id: "orders" };
  let parts: object[] | undefined;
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
      turns: [{ ...thread, turn_id: "current", state, permission_profile: "project_writer", backend: "codex-headless", request: { payload: { model: "example-model" } },
        created_at: iso(-4000), updated_at: iso(8000), started_at: iso(0), ended_at: finished ? iso(8000) : undefined,
        terminal_reason: state === "failed" ? "Check failed" : "" }],
      messages: [
        { role: "user", message_id: "question", created_at: iso(-4000), content: "Check order discounts" },
        ...(state === "completed" ? [{ role: "assistant", message_id: "answer", attachment_refs: [{turn_id: "current"}],
          content: answer, created_at: iso(8000) }] : []),
      ],
      context_dividers: plain ? [
        { id: "handoff", kind: "handoff", message_id: "question", sources: ["claude-headless"], target: "codex-headless" },
      ] : [],
      turn_parts: { current: parts ?? (plain ? [] : [
        {kind: "tool", state: "committed", refs: { tool_name: "Read", file_path: "cart.ts" }},
        {kind: "tool", state: "committed", refs: { tool_name: "Shell", command: "/bin/zsh -lc 'npm test'", tool_call_id: "test" }},
        ...(finished ? [{ kind: "tool_result", preview: "Checked cart totals", refs: { tool_call_id: "test" } }] : []),
      ]) },
    } });
  });
  await beforeOpen?.();
  await page.goto("/?project=ui-review&page=chat");
  await expect(page.getByTestId("mb-turn-user")).toHaveCount(1);
  return { ...fixture, iso, update(next: string, steps?: object[]) { state = next; parts = steps; } };
}
