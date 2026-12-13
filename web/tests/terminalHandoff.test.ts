import { buildTerminalHandoff } from "../src/components/main-bot/terminalHandoff.js";
import { matchesTerminalHandoff, terminalBindingKey, terminalHandoffBlocker } from "../src/components/terminal/handoff.js";
import type { TerminalSession } from "../src/components/terminal/types.js";

function assert(ok: unknown, message: string) {
  if (!ok) throw new Error(message);
}

const runtime = { project_id: "one", thread_id: "chat", conversation_id: "main", checkout_id: "first",
  provider_sessions: { "codex-headless": "native-id", "qoder-headless": "qoder-id", "claude-code": "claude-id" } };
const context = { projectId: "one", threadId: "chat", conversationId: "main", checkoutId: "first", cwd: "/one",
  provider: "codex-headless" as const, runtime, title: "Chat" };
const resume = buildTerminalHandoff(context);
assert(resume.providerSessionId === "native-id", "the active chat can resume its Codex session");
assert(buildTerminalHandoff(context).requestId !== resume.requestId, "each invocation is distinct");
for (const input of [{ projectId: "elsewhere" }, { conversationId: "other" }, { threadId: "different" },
  { checkoutId: "linked" }, { runtime: null }, { provider: "qoder-headless" as const }]) {
  assert(!buildTerminalHandoff({ ...context, ...input }).providerSessionId, "never carry a foreign or unsupported session");
}
const claude = buildTerminalHandoff({ ...context, provider: "claude-headless" });
assert(claude.provider === "claude-code" && claude.providerSessionId === "claude-id", "use the provider's native alias");
const key = await terminalBindingKey(resume);
assert(!key.includes("native-id"), "do not publish native IDs in the binding key");
const session = { state: "active", project_id: "one", provider: "codex", cwd: "/one", link_mode: "resume",
  linked_binding_key: key } as TerminalSession;
assert(matchesTerminalHandoff(session, resume, key), "a resumed terminal can be reopened without exposing IDs");
for (const changes of [{ cwd: "/other" }, { provider: "claude-code" as const }, { project_id: "other" },
  { linked_binding_key: "main-bot:chat/other", provider_session_id: "native-id" },
  { state: "stopped" }, { provider_session_id: "older-id" }, { link_mode: "standalone" },
  { linked_binding_key: await terminalBindingKey({ ...resume, providerSessionId: "rotated" }) }]) {
  assert(!matchesTerminalHandoff({ ...session, ...changes }, resume, key), "never match a stale or unrelated session");
}
assert(terminalHandoffBlocker({ allowed_providers: ["claude-code"] }, resume), "never fall back to an unrelated CLI");
assert(!terminalHandoffBlocker({ allowed_providers: ["codex"] }, resume), "support a legacy host with matching provider");
