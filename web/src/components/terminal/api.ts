import { webActionAuthHeaders } from "../../api/dashboardLaunch.js";
import type {
  TerminalAttachmentMode,
  TerminalAttachmentTicket,
  TerminalMutationResponse,
  TerminalProvider,
  TerminalSessionsPage,
} from "./types";

function projectTerminalPrefix(projectId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/terminal-sessions`;
}

export type TerminalRejectionHandler = (error?: TerminalRequestError) => void;

const TOKEN_REJECTED = "missing or invalid web action token/session";

export class TerminalRequestError extends Error {
  constructor(readonly status: number, reason: string, readonly sessionRejected = false) { super(reason); }

  get tokenRejected() { return this.status === 403 && this.message === TOKEN_REJECTED; }
}

async function responseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const value = await response.json().catch(() => ({})) as Record<string, unknown>;
    const detail = value.detail;
    const nested = typeof detail === "object" && detail !== null
      ? detail as Record<string, unknown>
      : null;
    const reason = String(value.reason ?? nested?.reason ?? value.error ?? value.status ?? `request failed: ${response.status}`);
    const sessionRejected = response.status === 401 || (response.status === 403 && (
      value.status === "unauthorized" || value.error === "read_only"
      || reason === TOKEN_REJECTED
    ));
    throw new TerminalRequestError(response.status, reason, sessionRejected);
  }
  return response.json() as Promise<T>;
}

export async function fetchTerminalSessions(projectId: string): Promise<TerminalSessionsPage> {
  const response = await fetch(projectTerminalPrefix(projectId), {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  return responseJson<TerminalSessionsPage>(response);
}

export interface CreateTerminalOptions {
  model?: string;
  linked_task_id?: string;
  linked_binding_key?: string;
  checkout_id?: string;
  link_mode?: "standalone" | "takeover" | "resume";
  stage?: string;
  resume_native?: boolean;
  resume_provider_session_id?: string;
}

export async function createTerminalSession(
  projectId: string,
  provider: TerminalProvider,
  slot: string,
  title: string,
  options?: CreateTerminalOptions,
): Promise<TerminalMutationResponse> {
  const response = await fetch(projectTerminalPrefix(projectId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify({ provider, slot, title, ...(options ?? {}) }),
  });
  return responseJson<TerminalMutationResponse>(response);
}

export async function renameTerminalSession(
  projectId: string,
  sessionId: string,
  title: string,
): Promise<TerminalMutationResponse> {
  const response = await fetch(
    `${projectTerminalPrefix(projectId)}/${encodeURIComponent(sessionId)}/rename`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify({ title }),
    },
  );
  return responseJson<TerminalMutationResponse>(response);
}

export async function stopTerminalSession(
  projectId: string,
  sessionId: string,
): Promise<TerminalMutationResponse> {
  const response = await fetch(
    `${projectTerminalPrefix(projectId)}/${encodeURIComponent(sessionId)}/stop`,
    {
      method: "POST",
      headers: { Accept: "application/json", ...webActionAuthHeaders() },
    },
  );
  return responseJson<TerminalMutationResponse>(response);
}

export async function issueTerminalAttachment(
  projectId: string,
  sessionId: string,
  mode: TerminalAttachmentMode,
  geometry: { cols: number; rows: number },
  takeover = false,
): Promise<TerminalAttachmentTicket> {
  const suffix = takeover ? "takeover" : "attachments";
  const response = await fetch(
    `${projectTerminalPrefix(projectId)}/${encodeURIComponent(sessionId)}/${suffix}`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify({ mode, ...geometry }),
    },
  );
  return responseJson<TerminalAttachmentTicket>(response);
}

export function terminalWebSocketUrl(
  projectId: string,
  sessionId: string,
  mode: TerminalAttachmentMode,
): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}${projectTerminalPrefix(projectId)}/${encodeURIComponent(sessionId)}/${mode}`;
}
