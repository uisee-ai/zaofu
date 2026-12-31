import type { WebChatRuntime } from "../../api/types";
import type { TerminalHandoffRequest } from "../terminal/types";
import { toTerminalProvider, type MainBotProviderId } from "./types.js";

interface ChatTerminalContext {
  projectId: string;
  conversationId: string;
  threadId: string;
  provider: MainBotProviderId;
  runtime: Pick<WebChatRuntime, "project_id" | "conversation_id" | "thread_id" | "checkout_id" | "provider_sessions"> | null;
  checkoutId?: string;
  cwd?: string;
  title: string;
}

export function terminalSessionId({
  projectId, conversationId, threadId, provider, runtime, checkoutId,
}: ChatTerminalContext) {
  const terminal = toTerminalProvider(provider);
  // Only these CLIs can restore native chat history. The drawer also checks host support.
  const canResume = terminal === "codex" || terminal === "claude-code" || terminal === "antigravity";
  const sessions = canResume && runtime?.project_id === projectId && runtime.conversation_id === conversationId
    && runtime.thread_id === threadId && (runtime.checkout_id || "") === (checkoutId || "")
    ? runtime.provider_sessions : undefined;
  return (sessions?.[provider] || sessions?.[terminal])?.trim() || undefined;
}

export function buildTerminalHandoff(context: ChatTerminalContext): TerminalHandoffRequest {
  const { projectId, threadId, checkoutId, cwd, title, provider } = context;
  return {
    projectId, threadId, checkoutId, cwd, title, provider: toTerminalProvider(provider),
    requestId: crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"),
    providerSessionId: terminalSessionId(context),
  };
}
