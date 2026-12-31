import { workflowWaitLabel } from "./mainBotWorkflowModel";
import { changesReview } from "../../app/pageChanges";
import { useChatAccess } from "../../app/navigationReads";
import type { AgentTeam } from "./useAgentTeam";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { takeFirstDraft } from "./firstDraft";
import { beginDeliveryRead } from "./deliveryReads";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import type { RecentEvent, WorkflowWait } from "../../api/types";
import type { ComposerChip } from "./types";
import { quoteChip } from "./turnProjection";
import type { Retry } from "./mainBotRecovery";

export interface Delivery {
  id: string; thread_id: string; run_id: string; request_id: string; task_id: string; event_id: string;
  ts: string; status: "running" | "paused" | "blocked" | "cancelled" | "failed" | "completed" | "unconfirmed";
  detail_deferred?: boolean;
  plan_reviews?: Array<{plan_id: string; status: "pending" | "approved" | "rejected"; created_event_id: string;
    resolved_event_id?: string; resolved_ts?: string}>;
  verified: boolean; stage: string; summary: string; reason: string; next_action: string;
  commit: string; files: string[]; evidence_refs: string[]; verification_summary: string; unverified: string[];
  preview: { status: string; digest: string; entry: string; reason: string };
  candidate_event_id: string; parent_run_id: string; continuation_run_id: string;
  repair_round?: number; repair_cap?: number;
  role: string; operation_status: string; operation_id: string; attempt_id: string; progress_event_id: string;
  task_counts?: {terminal: number; total: number};
  claim_counts?: {closed: number; mandatory: number; open_gaps: number};
  objective?: string; operation_task_id?: string; operation_verdict?: string;
  history?: Array<{operation_id: string; event_id: string; ts: string; state: string; reason: string; task_id: string; attempt_id: string}>;
  steps?: Array<{ attempt_id?: string; generation?: number; reason?: string; operation_id: string; event_id: string; stage: string; role: string; task_id: string; status: string }>;
  activity?: {phase: string; owner_waits?: WorkflowWait[]};
  workspace_waits?: Array<{ event_id: string; task_id: string; stage: string; created_at: string; reason: "waiting_for_worker_exit" }>;
  blockers?: Array<{operation_id: string; task_id: string; reason: string}>;
  steps_total?: number; active_roles?: string[];
  retry?: Retry; can_continue: boolean;
}
export interface DeliveryFeed {
  project_id: string; sequence: number;
  root: { head: string; branch: string; dirty: boolean | null; plan_files?: number; has_other_changes?: boolean };
  items: Delivery[];
}

const labels = {
  running: "Running", paused: "Paused", blocked: "Blocked", cancelled: "Cancelled",
  failed: "Failed", completed: "Workflow completed", unconfirmed: "Awaiting evidence",
};

export function deliveryLabel(item: Delivery) {
  if (item.detail_deferred) return "Workflow update";
  const waiting = workflowWaitLabel(item.activity?.phase, !!item.workspace_waits?.length);
  if (waiting) return waiting;
  if (item.status === "running" && item.operation_status === "repair_requested") return "Correction requested";
  if (item.activity?.phase === "running" && item.blockers?.length) return "Running with blockers";
  if (item.stage !== "retry_requested" && item.activity?.phase === "recovering") return "Recovering";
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
  const access = useChatAccess();
  type Read = { access: typeof access; feed: DeliveryFeed };
  const [result, update] = useState<Read>();
  const [failed, setFailed] = useState<typeof access>();
  const last = useRef<Read>();
  const inflight = useRef<AbortController>();
  const current = access.allows("deliveries") && result?.access === access && result.feed.project_id === project ? result.feed : undefined;
  const items = useMemo(() => current?.items.filter(x => x.thread_id === thread && !x.detail_deferred) ?? [], [current, thread]);

  const refresh = useCallback(async (trigger: "refresh" | "poll" = "refresh") => {
    if (!project || !access.allows("deliveries")) return;
    const c = beginDeliveryRead(inflight, trigger, () => setFailed(access));
    if (!c) return;
    try {
      const query = new URLSearchParams({ detail_thread_id: thread });
      const data = await mbFetch<DeliveryFeed>(project, `/deliveries?${query}`, {signal: c.signal});
      if (c.signal.aborted || data.project_id !== project || !Array.isArray(data.items)) return;
      if (last.current?.access === access && last.current.feed.sequence > data.sequence) return;
      const ids = new Set<string>();
      data.items = data.items.filter(row => {
        if (!row.id || !row.thread_id || !row.run_id || ids.has(row.id)) return false;
        ids.add(row.id);
        return true;
      });
      last.current = { access, feed: data };
      update(last.current);
      setFailed(undefined);
      return data;
    } catch (err) {
      if (c.signal.aborted) return;
      access.reject("deliveries", err);
      setFailed(access);
      if (err instanceof Error && "status" in err && (err.status === 401 || err.status === 403 || err.status === 404)) {
        last.current = undefined;
        update(undefined);
      }
    } finally {
      c.finish();
    }
  }, [project, thread, access]);

  const signal = events.find(ev => changesReview(ev.type || "") ||
    /^(run\.goal\.|workflow\.|candidate\.|owner\.|task\.|repair\.)/.test(ev.type || ""));
  const change = signal?.id || signal?.seq || signal?.ts;
  useEffect(() => {
    if (!change || !access.allows("deliveries")) return;
    const timer = window.setTimeout(() => void refresh("poll"), 250);
    return () => window.clearTimeout(timer);
  }, [change, refresh, access]);
  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (!project || !access.allows("deliveries")) return;
    const visible = () => { if (!document.hidden) void refresh(); };
    window.addEventListener("online", visible);
    window.addEventListener("zf:dashboard-session-ready", visible);
    document.addEventListener("visibilitychange", visible);
    const timer = window.setInterval(() => { if (!document.hidden) void refresh("poll"); }, 15000);
    return () => {
      inflight.current?.abort();
      window.clearInterval(timer);
      window.removeEventListener("online", visible);
      window.removeEventListener("zf:dashboard-session-ready", visible);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [refresh, access, project]);

  return { feed: current, items, refresh, error: !!project && failed === access, checkout };
}

export const DeliveryContext = createContext<(ReturnType<typeof useThreadDelivery> & {team?: AgentTeam; browserEnabled?: boolean; openBrowser?: () => void}) | null>(null);
export const useDeliveries = () => useContext(DeliveryContext);

// Keep unsent text in the tab that owns it. Neither credentials nor attachment data are serialized here.
function readDraft(key: string) {
  try { return sessionStorage.getItem("zf.agent.draft.v1:" + key) ?? ""; }
  catch { return ""; }
}

// A late submit response must only change the draft of the originating conversation.
export function useThreadDraft(project: string, thread: string) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const current = useRef(drafts);
  const key = JSON.stringify([project, thread]);
  const set = useCallback((next: SetStateAction<string>, target?: string) => {
    const id = target ? JSON.stringify([project, target]) : key;
    const text = typeof next === "function" ? next(current.current[id] ?? readDraft(id)) : next;
    current.current = { ...current.current, [id]: text };
    setDrafts(current.current);
    try {
      if (text) sessionStorage.setItem("zf.agent.draft.v1:" + id, text);
      else sessionStorage.removeItem("zf.agent.draft.v1:" + id);
    } catch { /* Storage may be disabled. In-memory drafts still work. */ }
  }, [key, project]);
  useEffect(() => {
    const first = takeFirstDraft(project, thread);
    if (first && !current.current[key] && !readDraft(key)) set(first);
  }, [key, project, thread, set]);
  return [drafts[key] ?? readDraft(key), set] as const;
}

// Wait for thread restoration so a quote cannot land in the temporary default composer.
export function useWorkItemQuote(scope: string, consume: (() => string) | undefined, label: string,
  setChips: Dispatch<SetStateAction<ComposerChip[]>>) {
  useEffect(() => {
    if (!scope) return;
    const value = consume?.();
    if (value) setChips(prev => [...prev, quoteChip("work-item", scope, label, value)]);
  }, [scope, consume, label, setChips]);
}
