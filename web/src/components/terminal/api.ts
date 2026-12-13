import { localWebActionToken } from "../../api/dashboardLaunch.js";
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

function actionHeaders(): Record<string, string> {
  // This is the dashboard's existing mutation credential. Attachment tickets
  // returned by these calls remain memory-only and never enter storage/URLs.
  const token = localWebActionToken();
  return token
    ? { "X-ZF-Web-Token": token, Authorization: `Bearer ${token}` }
    : {};
}

export class TerminalRequestError extends Error {
  constructor(readonly status: number, reason: string) { super(reason); }
}

async function responseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const value = await response.json().catch(() => ({})) as Record<string, unknown>;
    const detail = value.detail;
    const nested = typeof detail === "object" && detail !== null
      ? detail as Record<string, unknown>
      : null;
    throw new TerminalRequestError(response.status, String(value.reason ?? nested?.reason ?? value.status ?? `request failed: ${response.status}`));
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
      ...actionHeaders(),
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
        ...actionHeaders(),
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
      headers: { Accept: "application/json", ...actionHeaders() },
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
        ...actionHeaders(),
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
