import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type SetStateAction } from "react";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
import type { Retry } from "./mainBotRecovery";

export interface Delivery {
  id: string; thread_id: string; run_id: string; request_id: string; task_id: string; event_id: string;
  ts: string; status: "running" | "paused" | "blocked" | "cancelled" | "failed" | "completed" | "unconfirmed";
  verified: boolean; stage: string; summary: string; reason: string; next_action: string;
  commit: string; files: string[]; evidence_refs: string[]; verification_summary: string; unverified: string[];
  preview: { status: string; digest: string; entry: string; reason: string };
  candidate_event_id: string; parent_run_id: string; continuation_run_id: string;
  repair_round?: number; repair_cap?: number;
  role: string; operation_status: string; operation_id: string; attempt_id: string; progress_event_id: string;
  retry?: Retry; can_continue: boolean;
}
export interface DeliveryFeed {
  project_id: string; sequence: number;
  root: { head: string; branch: string; dirty: boolean | null };
  items: Delivery[];
}

const labels = {
  running: "Running", paused: "Paused", blocked: "Blocked", cancelled: "Cancelled",
  failed: "Failed", completed: "Workflow completed", unconfirmed: "Awaiting evidence",
};

export function deliveryLabel(item: Delivery) {
  if (item.status === "running" && item.operation_status === "repair_requested") return "Correction requested";
  if (item.status === "running" && item.operation_status === "accepted") return "Accepted";
  if (item.status === "running" && item.stage === "retry_requested") return "Retry requested";
  if (item.status === "completed" && item.verified) {
    return item.preview.status === "available" ? "Ready to try" : "Verified version";
  }
  return labels[item.status] || labels.unconfirmed;
}

export function matchesDelivery(items: Delivery[], request?: unknown, task?: unknown, created?: unknown) {
  return items.find(item => request && item.request_id === request
    || !request && task && item.task_id === task && !(typeof created === "string" && Date.parse(created) > Date.parse(item.ts)));
}

export function useThreadDelivery(project: string, thread: string, events: RecentEvent[], checkout?: ChatWorktree) {
  const [feed, update] = useState<DeliveryFeed>();
  const [failed, setFailed] = useState("");
  const last = useRef<DeliveryFeed>();
  const inflight = useRef<AbortController>();
  const [seen, setSeen] = useState<Record<string, string>>({});
  const current = feed?.project_id === project ? feed : undefined;
  const items = useMemo(() => current?.items.filter(x => x.thread_id === thread) ?? [], [current, thread]);

  const refresh = useCallback(async () => {
    if (!project) return;
    inflight.current?.abort();
    const c = new AbortController();
    inflight.current = c;
    try {
      const data = await mbFetch<DeliveryFeed>(project, "/deliveries", {signal: c.signal});
      if (c.signal.aborted || data.project_id !== project || !Array.isArray(data.items)) return;
      if (last.current?.project_id === project && last.current.sequence > data.sequence) return;
      const ids = new Set<string>();
      data.items = data.items.filter(row => {
        if (!row.id || !row.thread_id || !row.run_id || ids.has(row.id)) return false;
        ids.add(row.id);
        return true;
      });
      last.current = data;
      update(data);
      setFailed("");
      return data;
    } catch (err) {
      if (c.signal.aborted) return;
      setFailed(project);
      if (err instanceof Error && "status" in err && (err.status === 401 || err.status === 403 || err.status === 404)) {
        last.current = undefined;
        update(undefined);
      }
    }
  }, [project]);

  const signal = events.find(ev => /^(run\.goal\.|workflow\.|candidate\.|owner\.|task\.|repair\.)/.test(ev.type || ""));
  const change = signal?.id || signal?.seq || signal?.ts;
  useEffect(() => {
    if (!change) return;
    const timer = window.setTimeout(refresh, 250);
    return () => window.clearTimeout(timer);
  }, [change, refresh]);
  useEffect(() => { void refresh(); }, [refresh, thread]);
  useEffect(() => {
    const visible = () => { if (!document.hidden) void refresh(); };
    window.addEventListener("online", visible);
    window.addEventListener("zf:dashboard-session-ready", visible);
    document.addEventListener("visibilitychange", visible);
    const timer = window.setInterval(visible, 15000);
    return () => {
      inflight.current?.abort();
      window.clearInterval(timer);
      window.removeEventListener("online", visible);
      window.removeEventListener("zf:dashboard-session-ready", visible);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [refresh]);

  const activeId = items[0]?.id;
  useEffect(() => {
    if (!activeId || document.hidden) return;
    setSeen(prev => ({...prev, [JSON.stringify([project, thread])]: activeId}));
  }, [project, thread, activeId]);
  function unread(item: Delivery) {
    return item.thread_id !== thread && item.status !== "running"
      && seen[JSON.stringify([project, item.thread_id])] !== item.id;
  }
  return { feed: current, items, refresh, unread, error: !!project && failed === project, checkout };
}

export const DeliveryContext = createContext<ReturnType<typeof useThreadDelivery> | null>(null);
export const useDeliveries = () => useContext(DeliveryContext);

// A late submit response must only change the draft of the originating conversation.
export function useThreadDraft(project: string, thread: string) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const key = JSON.stringify([project, thread]);
  const set = useCallback((next: SetStateAction<string>, target?: string) => {
    const id = target ? JSON.stringify([project, target]) : key;
    setDrafts(prev => ({ ...prev, [id]: typeof next === "function" ? next(prev[id] || "") : next }));
  }, [key, project]);
  return [drafts[key] || "", set] as const;
}
