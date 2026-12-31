import { mbFetch } from "./mainBotClient";

export type ServiceBinding = {
  checkout_id: string;
  service_id: string;
  cwd: string;
  head: string;
  source_digest: string;
  url: string;
  pid: number;
};

export type ServiceAction = "prepare" | "start" | "stop";
type Command = { origin: string; command: string; digest: string };

export type ServiceStatus = Omit<ServiceBinding, "pid"> & {
  pid: number | null;
  port: number | null;
  prepare: Command;
  start: Command;
  required: string[];
  setup_issue?: string;
  exit_code?: number | null;
  ready: boolean;
  running: boolean;
  log: string;
};

function path(checkout: string) {
  return `/checkouts/${encodeURIComponent(checkout)}/service`;
}

export type ServiceSummary = Pick<ServiceStatus, "checkout_id" | "running" | "port"> & { has_start: boolean };

export function readServiceSummary(project: string, checkout: string, signal: AbortSignal) {
  return mbFetch<ServiceSummary>(project, path(checkout) + "?summary=1", { signal });
}

export function readService(project: string, checkout: string) {
  return mbFetch<ServiceStatus>(project, path(checkout));
}

export function changeService(project: string, current: ServiceStatus, action: ServiceAction, thread: string) {
  return mbFetch<ServiceStatus>(project, path(current.checkout_id), {
    method: "POST",
    receipt: action === "start" ? { project, thread, kind: "service" } : undefined,
    body: {
      action,
      confirmed: true,
      digest: action === "stop" ? "" : current[action].digest,
      service_id: current.service_id,
      idempotency_key: "worktree-" + crypto.getRandomValues(new Uint32Array(4)).join("-"),
    },
  });
}
