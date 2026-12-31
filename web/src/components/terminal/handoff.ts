import type { TerminalHandoffRequest, TerminalSession, TerminalSessionsPage } from "./types";

function threadBinding(request: TerminalHandoffRequest) {
  return [`main-bot:${request.threadId}`, request.checkoutId].filter(Boolean).join("/");
}

// The public terminal projection omits native IDs. Bind the resume to this exact
// provider session without copying the raw ID into a publicly displayed key.
export async function terminalBindingKey(request: TerminalHandoffRequest) {
  const key = threadBinding(request);
  if (!request.providerSessionId) return key;
  // In insecure contexts, a missing fingerprint must never select an older binding.
  if (!crypto.subtle) return `${key}/${request.requestId}`;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(request.providerSessionId));
  return `${key}/${Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("")}`;
}

export function matchesTerminalHandoff(
  session: TerminalSession, request: TerminalHandoffRequest, binding: string,
): boolean {
  if (session.state !== "active" || session.project_id !== request.projectId || session.provider !== request.provider
      || (request.cwd && request.cwd !== session.cwd)) return false;
  if (!request.providerSessionId) return session.link_mode === "standalone" && session.linked_binding_key === binding;
  if (session.provider_session_id) {
    return session.provider_session_id === request.providerSessionId
      && (!session.linked_binding_key || session.linked_binding_key === binding || session.linked_binding_key === threadBinding(request));
  }
  return session.link_mode === "resume" && session.linked_binding_key === binding;
}

export function terminalHandoffBlocker(page: Pick<TerminalSessionsPage, "allowed_providers" | "providers">, request: TerminalHandoffRequest) {
  const provider = page.providers?.find(item => item.id === request.provider);
  if (!page.allowed_providers?.includes(request.provider) || provider?.available === false) {
    return "This provider is unavailable for this project.";
  }
  if (request.providerSessionId && provider?.native_resume_supported === false) {
    return "This provider cannot resume the selected conversation.";
  }
  return "";
}
