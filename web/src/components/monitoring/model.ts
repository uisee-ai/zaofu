import type { LoopViewAttempt, LoopViewProjection, LoopEventRef, TraceLifecycleSpan } from "../../api/types";
import { getUiPreferences } from "../../lib/uiPreferences";
import { loopClock } from "../delivery-trace/loopClock";
import { useUiPreferences } from "../../app/UiPreferences";

export function useLabels() {
  const zh = useUiPreferences().language === "zh-CN";
  return (cn: string, en: string) => (zh ? cn : en);
}
export type Timeline = NonNullable<LoopViewProjection["timeline"]>;
export interface Interval {
  id: string;
  task: string;
  role: string;
  start: number;
  end: number;
  seq?: number;
  status: string;
  failed: boolean;
  attempt?: LoopViewAttempt;
  taskStage?: string;
}
export const ms = (s?: string | null) => (s ? Date.parse(s) : NaN);
let clock: ReturnType<typeof loopClock> | undefined;
let preferences: ReturnType<typeof getUiPreferences> | undefined;
export function time(n: number, day: boolean | "full" = false, short = false) {
  if (!Number.isFinite(n)) return "—";
  if (!clock || preferences !== getUiPreferences()) {
    preferences = getUiPreferences();
    clock = loopClock(preferences);
  }
  return (day ? clock.day(n).slice(day === "full" ? 0 : 5) + " " : "") + (short ? clock.short(n) : clock.full(n));
}
export function duration(n: number) {
  if (!Number.isFinite(n) || n < 0) return "—";
  const s = Math.floor(n / 1000),
    m = Math.floor(s / 60),
    h = Math.floor(m / 60);
  return h ? `${h}h ${m % 60}m` : m ? `${m}m ${s % 60}s` : n < 1000 ? `${n}ms` : `${s}s`;
}
export function attempts(timeline: Timeline): Interval[] {
  return timeline.tasks
    .flatMap((task) =>
      task.attempts.map((a) => {
        const status = a.terminal?.type.split(".").pop() || "open";
        return {
          task: task.id,
          taskStage: task.stage_id,
          id: JSON.stringify([task.id, a.attempt_id]),
          role: a.role,
          start: ms(a.started_ts),
          end: ms(a.terminal?.ts),
          seq: a.terminal?.seq,
          status,
          failed: ["failed", "deadlettered"].includes(status),
          attempt: a,
        };
      }),
    )
    .sort((a, b) => a.start - b.start);
}
export function intervals(spans: TraceLifecycleSpan[]): Interval[] {
  return spans
    .map((s) => ({
      id: s.span_id,
      task: s.task_id || s.kind,
      role: s.role || s.actor || s.name,
      start: ms(s.started_at),
      end: ms(s.ended_at),
      seq: s.last_seq,
      status: s.status,
      failed: ["failed", "error", "deadlettered", "blocked"].includes(s.status),
    }))
    .sort((a, b) => a.start - b.start);
}
export function groups(items: Interval[]) {
  const rows = new Map<string, Interval[]>();
  for (const item of items) {
    if (!rows.has(item.task)) rows.set(item.task, []);
    rows.get(item.task)!.push(item);
  }
  return [...rows];
}
export function traceUrl(params: URLSearchParams, ref?: LoopEventRef, task?: string) {
  const to = new URLSearchParams({ project: params.get("project") || "", page: "traces" });
  for (const [key, value] of params)
    if (
      key.startsWith("loop_") ||
      ["expected_run", "request", "task", "replay", "workflow_node", "workflow_section", "workflow_graph"].includes(key)
    )
      to.set("from_" + key, value);
  if (ref?.trace_id) {
    to.set("trace_id", ref.trace_id);
    if (task) {
      to.set("from_attempt_event", ref.id);
      to.set("from_task", task);
    } else to.set("focus_event", ref.id);
  } else if (task) to.set("obs_task", task);
  return "?" + to;
}
export function tone(item: Interval) {
  if (item.failed) return "bad";
  if (item.status === "open") return "open";
  if (/test|verify|review|qa|check/i.test(item.role)) return "good";
  if (/dev|impl|cod/i.test(item.role)) return "dev";
  return "misc";
}
export function statusText(s: string, l: ReturnType<typeof useLabels>) {
  return (
    (
      {
        failed: l("失败", "Failed"),
        succeeded: l("成功", "Succeeded"),
        deadlettered: l("已进入死信", "Dead-lettered"),
        superseded: l("已被替代", "Superseded"),
        open: l("进行中", "In progress"),
      } as Record<string, string>
    )[s] || s
  );
}
