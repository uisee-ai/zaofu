import type { LoopViewProjection } from "../../api/types";
import { attemptState, timelineTaskKey } from "./loopTimelineModel.js";

export type ReplayPoint = {
  time: number;
  stage?: string;
  task?: string;
  taskKey?: string;
  attemptId?: string;
  status: string;
  role?: string;
  seq?: number;
  warning: boolean;
  kind: "stage" | "attempt" | "condition";
};

// The API reports stage summaries and paired backflows without transition times.
// Never assign a task to a stage by its position or invent intervening transitions.
export function replayPoints(view: LoopViewProjection): ReplayPoint[] {
  if (view.scope.kind === "project_recovery") return [];
  const points: ReplayPoint[] = [];
  for (const stage of view.stages) {
    points.push({ kind: "stage", stage: stage.id, time: Date.parse(stage.last_ts),
      status: stage.last_status, warning: stage.warn });
  }
  for (const condition of view.run.promise.chain) {
    if (condition.satisfied && condition.ts) {
      points.push({ kind: "condition", time: Date.parse(condition.ts), seq: condition.seq,
        status: condition.event, warning: false });
    }
  }
  for (const task of view.timeline?.tasks ?? []) {
    for (const attempt of task.attempts) {
      if (attempt.orphan || attempt.record_kind === "signal" || !attempt.attempt_id) continue;
      const terminal = attempt.terminal;
      const time = Date.parse(terminal?.ts ?? attempt.started_ts);
      if (!Number.isFinite(Date.parse(attempt.started_ts)) || time < Date.parse(attempt.started_ts)) continue;
      points.push({ kind: "attempt", time, attemptId: attempt.attempt_id, task: task.id, taskKey: timelineTaskKey(task),
        role: attempt.role, stage: task.stage_id, status: terminal?.type ?? "task.started",
        seq: terminal?.seq, warning: attemptState(attempt) === "fail" });
    }
  }
  return points.filter(p => Number.isFinite(p.time))
    .sort((a, b) => a.time - b.time || (a.seq ?? 0) - (b.seq ?? 0));
}

// A frame number can change on refresh. Restore only a proven record in the same run.
export function replayIdentity(point?: ReplayPoint) {
  if (!point) return "";
  // A stage summarizes its latest observation. Time and status change as the run advances.
  if (point.kind === "stage") return JSON.stringify([point.kind, point.stage]);
  if (point.kind === "attempt") return JSON.stringify([point.kind, point.task, point.stage, point.attemptId]);
  return JSON.stringify([point.kind, point.stage, point.seq, point.time, point.status]);
}

// Earlier stage links stored [kind, stage, null, last_ts_ms, last_status].
// Normalize only that exact shape. Attempt and condition links still pin their own records.
export function replayBookmark(saved: string) {
  if (!saved.startsWith('["stage",')) return saved;
  try {
    const parts: unknown = JSON.parse(saved);
    if (Array.isArray(parts) && parts.length === 5 && typeof parts[1] === "string" && parts[1]
        && parts[2] === null && Number.isSafeInteger(parts[3]) && typeof parts[4] === "string") {
      return JSON.stringify(["stage", parts[1]]);
    }
  } catch {
    // Leave malformed input unmatched.
  }
  return saved;
}

export function savedFrameIndex(points: ReplayPoint[], saved: string) {
  const bookmark = replayBookmark(saved);
  let match: number | null = null;
  for (let i = 0; i < points.length; i++) {
    if (replayIdentity(points[i]) !== bookmark) continue;
    if (match !== null) return null;
    match = i;
  }
  return match;
}

export function replayEdges(view: LoopViewProjection) {
  const nodes = view.stages.map(stage => stage.id);
  return (view.backflows ?? []).flatMap(edge => {
    const from = nodes.indexOf(edge.from_stage), to = nodes.indexOf(edge.to_stage);
    return from < 0 || to < 0 || edge.count <= 0 ? [] : [{ ...edge, from, to }];
  });
}

export function replayIndex(points: ReplayPoint[], stage: string) {
  for (let i = points.length - 1; i >= 0; i--) {
    if (points[i].kind === "stage" && points[i].stage === stage) return i;
  }
  return -1;
}

// The thumbnail has space for seven distinct plates. Keep the current stage in
// view without assigning an unrelated observation to the nearest stage.
export function layerWindow(stages: LoopViewProjection["stages"], current?: string) {
  const active = stages.findIndex(stage => stage.id === current);
  const start = Math.max(0, Math.min(active - 3, stages.length - 7));
  return { start, visible: stages.slice(start, start + 7) };
}
