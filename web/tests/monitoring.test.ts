import type { LoopViewProjection, TraceSummary } from "../src/api/types.js";
import { loopClock } from "../src/components/delivery-trace/loopClock.js";
import { normalizePreferences } from "../src/lib/uiPreferences.js";
import { traceFromLoop, loopReturn, workflowReturn } from "../src/lib/monitoringLinks.js";
import { layerWindow, replayIdentity, savedFrameIndex, replayEdges, replayIndex, replayPoints } from "../src/components/delivery-trace/loopReplayModel.js";
import { defaultTraceFilters, traceIndex } from "../src/components/traces/traceModel.js";

function check(value: unknown, reason: string) {
  if (!value) throw new Error(reason);
}
const start = "2026-12-24T10:00:00Z", end = "2026-12-24T10:03:00Z";
const attempt = {
  attempt_id: "a1", role: "tester", counted: true, open: false, started_ts: start,
  terminal: { type: "task.attempt.failed", ts: end, seq: 30 },
};
const view = {
  scope: { kind: "business_delivery" },
  run: { promise: { chain: [
    { event: "plan.approved", satisfied: true, ts: start, seq: 1 },
    { event: "judge.passed", satisfied: false, ts: end },
  ] } },
  stages: [
    { id: "build", rounds: 2, last_ts: end, last_status: "build.ready", warn: false },
    { id: "review", rounds: 1, last_ts: "bad", last_status: "", warn: false },
  ],
  backflows: [
    { from_stage: "review", to_stage: "build", count: 2, kind: "rework" },
    { from_stage: "missing", to_stage: "review", count: 4, kind: "replan" },
  ],
  timeline: { tasks: [{ id: "T1", source: "events", attempts: [
    attempt, { ...attempt, attempt_id: "orphan", orphan: true },
    { ...attempt, record_kind: "signal" }, { ...attempt, attempt_id: "" },
    { ...attempt, started_ts: "invalid" }, { ...attempt, started_ts: "2030-01-01" },
  ] }] },
} as LoopViewProjection;
const frames = replayPoints(view);
check(frames.length === 3 && frames[0].seq === 1 && frames[2].seq === 30, "Order real observations and exclude unbound records");
check(frames[2].warning && frames[2].task === "T1" && !frames[2].stage, "Never assign a missing stage by order");
check(replayIndex(frames, "build") === 1 && replayIndex(frames, "review") === -1, "Missing dates are not replayable");
const edges = replayEdges(view);
check(edges.length === 1 && edges[0].from === 1 && edges[0].to === 0 && edges[0].count === 2, "Preserve paired direction and multiplicity");
check(!replayPoints({ ...view, scope: { ...view.scope, kind: "project_recovery" } }).length, "Recovery must not replay business data");
check(replayPoints({ ...view, timeline: undefined }).length === 2, "Legacy tasks cannot imply attributed attempts");

const stages = Array.from({ length: 12 }, (_, i) => ({ ...view.stages[0], id: String(i) }));
check(!layerWindow([]).visible.length, "Missing stages must not create a thumbnail");
check(layerWindow(view.stages, "review").visible[1] === view.stages[1], "Undated stages retain projection order");
check(layerWindow(stages, "unknown").start === 0, "Unattributed observations keep the initial window");
for (const stage of stages) {
  const window = layerWindow(stages, stage.id);
  check(window.visible.length === 7 && window.visible.includes(stage), "The current layer must remain visible");
  check(window.visible.every((s,i) => s === stages[i + window.start]), "Do not reorder or substitute stages");
}
check(layerWindow(stages, "6").start === 3 && layerWindow(stages, "11").start === 5, "Center and clamp the thumbnail");

const trace = { trace_id: "A", first_ts: start, last_ts: end, first_seq: 1, duration_seconds: 180, status: "completed",
  actors: ["reviewer", "dev"], backends: ["local", "remote"], task_ids: ["T1", "T2"], last_type: "task.done",
} as TraceSummary;
const rows = [trace, { ...trace, trace_id: "B", status: "failed", first_ts: end, duration_seconds: 0 },
  { ...trace, trace_id: "C", duration_seconds: null, first_ts: "", last_ts: "", actors: [] }];
const defaults = defaultTraceFilters();
const byTime = traceIndex(rows, defaults, "time");
const byDuration = traceIndex(rows, defaults, "duration");
check(byTime.visible.map(r => r.trace_id).join() === "B,A,C" && rows[0] === trace, "Time sort must not mutate the index");
check(byDuration.visible.map(r => r.trace_id).join() === "A,B,C" && byDuration.maxDuration === 180, "Zero is a measurement and unknown sorts last");
const failed = traceIndex(rows, { ...defaults, query: "T2", role: "dev", backend: "remote", status: "failed" }, "time");
check(failed.visible.length === 1 && failed.counts.completed === 1 && failed.counts.all === 2, "Facets keep all filters except status");
check(traceIndex(rows, { ...defaults, query: "missing" }, "time").counts.all === 0, "Empty filters show zero results");

const prefix = { ...trace, trace_id: "T1", task_ids: ["T10"] };
check(traceIndex([prefix], { ...defaults, query: "T1" }, "time").visible.length === 1, "Keep fuzzy search");
check(traceIndex([prefix, trace], { ...defaults, task: "T1" }, "time").visible.map(r => r.trace_id).join() === "A",
  "Linked task matches only an exact task reference, not prefixes or trace IDs");
check(traceIndex(rows, defaults, "duration", true).visible.map(r => r.trace_id).join() === "B,A,C",
  "Ascending keeps unknown durations last");
const from = new URLSearchParams({ expected_run: "run-1", request: "req&2", workflow_node: "operation:42", workflow_graph: "modules",
  task: "origin", return_url: "https://invalid.example" });
const stage = frames[1], refreshed = { ...stage, time: stage.time + 1, status: "verified" };
const legacyStage = JSON.stringify(["stage", "build", null, stage.time, stage.status]);
for (const bookmark of [replayIdentity(stage), legacyStage]) {
  check(savedFrameIndex([frames[0], refreshed], bookmark) === 1, "Restore the unique stage as its latest observation advances");
  check(savedFrameIndex([stage, refreshed], bookmark) === null, "Never pick one of two stages with the same identity");
  check(savedFrameIndex([{ ...stage, stage: "other" }], bookmark) === null, "Do not substitute another stage");
}
for (const invalid of [
  ["stage", "build", 1, stage.time, stage.status], ["stage", "build", null, "invalid", stage.status],
  ["stage", "build", null, stage.time], ["stage", "build", null, stage.time, null],
  ["condition", "build", null, stage.time, stage.status],
]) check(savedFrameIndex([refreshed], JSON.stringify(invalid)) === null, "Malformed or unrelated markers must not select a stage");
check(savedFrameIndex([{ ...frames[0], time: frames[0].time + 1 }], replayIdentity(frames[0])) === null,
  "Condition bookmarks remain bound to an exact observation");
const replay = replayIdentity(frames[2]);
check(replay !== replayIdentity({ ...frames[2], attemptId: "a2" }), "Attempt identity distinguishes retries");
check(!replay.includes("events") && savedFrameIndex(frames, replay) === 2, "Restore a unique attempt without source paths");
check(savedFrameIndex([...frames, frames[2]], replay) === null && savedFrameIndex([], replay) === null,
  "Never guess between ambiguous or missing attempts");
const traced = new URLSearchParams(traceFromLoop("demo", "run-1", from, "T1", replay));
check(traced.get("obs_task") === "T1" && !traced.has("trace_id"), "Task search cannot invent a trace binding");
const returned = new URLSearchParams(loopReturn("demo", traced));
check(returned.get("replay") === replay && returned.get("expected_run") === "run-1", "Recover the same run and frame");
check(!loopReturn("other", traced) && !returned.has("return_url"), "Do not cross projects or accept redirects");
const request = new URLSearchParams(workflowReturn("demo", returned));
check(request.get("graph") === "modules" && request.get("node") === "operation:42" && request.get("task") === "origin"
  && request.get("expected_run") === "run-1" && request.get("request") === "req&2", "Restore the original workflow, task and graph");
const unrelated = new URLSearchParams(traceFromLoop("demo", "other", from));
check(!unrelated.has("from_request") && !unrelated.has("obs_task"), "Project traces cannot inherit another run");
const clock = loopClock(normalizePreferences({ timeZone: "Asia/Tokyo", language: "zh-CN", hourCycle: "h23" }));
check(clock.reading(start) === "19:00:00" && clock.day(Date.parse("2026-08-20T16:00:00Z")) === "2026-08-21"
  && !clock.reading("invalid"), "Use the workspace zone across midnight without inventing times");
