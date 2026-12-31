/** Only the opaque handle and its scope survive refresh. Content stays in the existing stores. */
export type ReceiptKind = "send" | "queue" | "steer" | "dispatch" | "start" | "service";
export type TrackedRequest = { project: string; thread: string; kind: ReceiptKind };
export type PendingReceipt = TrackedRequest & { id: string };
export type ReceiptResult = {
  status: "unknown" | "pending" | "rejected" | "queued" | "provider_received" | "accepted";
  kind?: ReceiptKind;
  turn_id?: string;
  queue_id?: string;
  run_id?: string;
  request_id?: string;
  workflow_run_id?: string;
  task_id?: string;
  service_id?: string;
  state?: string;
};

export const receiptChanged = "zf:chat-receipt";
const inflight = new Set<string>();
const memory = new Map<string, string>();
const keyFor = ({ project, thread, kind }: TrackedRequest) => `zf.chat.receipt.v1:${JSON.stringify([project, thread, kind])}`;
const nonce = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) => v.toString(16).padStart(2, "0")).join("");

function get(key: string) {
  try { return localStorage.getItem(key) ?? memory.get(key); } catch { return memory.get(key); }
}

function set(key: string, value: string | null) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
    memory.delete(key);
  } catch {
    if (value) memory.set(key, value);
    else memory.delete(key);
  }
}

export function browserReceiptId() {
  const key = "zf.chat.receipt-browser.v1";
  const current = get(key);
  if (current && /^[a-f0-9]{32}$/.test(current)) return current;
  const id = nonce();
  set(key, id);
  return id;
}

export function pendingReceipts(project: string, thread: string): PendingReceipt[] {
  const kinds: ReceiptKind[] = ["send", "queue", "steer", "dispatch", "start", "service"];
  return kinds.flatMap((kind) => {
    const id = get(keyFor({ project, thread, kind }));
    return id && /^[a-f0-9]{32}$/.test(id) && !inflight.has(id) ? [{ project, thread, kind, id }] : [];
  });
}

export function forgetReceipt(item: PendingReceipt) {
  const key = keyFor(item);
  if (get(key) === item.id) set(key, null);
  window.dispatchEvent(new Event(receiptChanged));
}

function definite(response: Response, data: Record<string, unknown>, kind: ReceiptKind) {
  if (data.status === "duplicate_pending" || data.status === "interrupted_by_server_restart") return false;
  if (!response.ok) return [400, 401, 403, 404, 409, 422].includes(response.status);
  if (kind === "steer") {
    const receipt = data.receipt as Record<string, string> | undefined;
    return ["delivered", "rejected", "unavailable"].includes(receipt?.status || "");
  }
  if (kind === "queue") return !!(data.item as { queue_id?: string })?.queue_id;
  if (kind === "service") return !!data.service_id;
  return typeof data.ok === "boolean" || Boolean(data.turn_id || data.request_id || data.run_id);
}

export async function receiptFetch(url: string, init: RequestInit, scope?: TrackedRequest) {
  if (!scope || !scope.thread || !scope.project) return fetch(url, init);
  const key = keyFor(scope);
  if (get(key)) throw new Error("Check the unconfirmed request in this chat before sending another.");
  const id = nonce();
  const headers = new Headers(init.headers);
  headers.set("X-ZF-Client-Id", browserReceiptId());
  headers.set("X-ZF-Receipt-Id", id);
  headers.set("X-ZF-Receipt-Thread", encodeURIComponent(scope.thread));
  inflight.add(id);
  set(key, id);
  try {
    const response = await fetch(url, { ...init, headers });
    const data = await response.clone().json().catch(() => null);
    if (data && definite(response, data, scope.kind) && get(key) === id) set(key, null);
    return response;
  } finally {
    inflight.delete(id);
    window.dispatchEvent(new Event(receiptChanged));
  }
}
