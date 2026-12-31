import { useEffect, useMemo, useRef, useState } from "react";
import { getEventsPage, getLoopView, getTraceEventRaw, getTraceSpans } from "../../api/client";
import type { EventRecord, TraceLifecycleSpan } from "../../api/types";
import { activeStatus, type StudioGraph } from "./sdlcGraphModel";
import {
  attemptEnd, extraAdmission, loopAttempts, planHistory, record, studioTaskId, text, unique, type AttemptRef, type PlanHistory,
} from "./studioModel";

async function eventsOfType(project: string, type: string, first: number, signal: AbortSignal) {
  const rows: EventRecord[] = [];
  let cursor = Math.max(0, first - 1);
  for (let i = 0; i < 12 && !signal.aborted; i++) {
    const query = new URLSearchParams({ type, limit: "200" });
    query.set("cursor", String(cursor));
    const page = await getEventsPage(query, project);
    rows.push(...page.items);
    if (!page.next_cursor || page.next_cursor === cursor || page.items.length < 200 || page.next_cursor >= page.current_seq)
      break;
    cursor = page.next_cursor;
  }
  return rows;
}

async function readSpans(project: string, run: string, signal: AbortSignal) {
  const spans = new Map<string, TraceLifecycleSpan>();
  let cursor: string | undefined;
  for (let i = 0; i < 20 && !signal.aborted; i++) {
    const page = await getTraceSpans(run, project, { cursor });
    if (page.trace_id !== run) throw Error("Trace identity mismatch");
    for (const item of page.items) spans.set(item.span_id, item);
    if (!page.has_more) return [...spans.values()];
    if (!page.next_cursor || page.next_cursor === cursor) break;
    cursor = page.next_cursor;
  }
  throw Error("Incomplete trace");
}

const empty: { spans: AttemptRef[]; endings: EventRecord[]; loading: boolean; limited: boolean } = {
  spans: [],
  endings: [],
  loading: true,
  limited: false,
};

// Some PRD requests have no task until the kernel accepts the invocation.
// The verified timeline supplies display context only. Review attempts must
// still match their live operation in this run.
function invocationRoot(graph: StudioGraph) {
  const roots = new Set<string>();
  for (const e of graph.timeline) {
    if (e.type !== "workflow.invoke.accepted" || e.origin !== "kernel" || !e.task_id || !e.id
      || !Number.isSafeInteger(e.seq) || e.seq <= 0 || e.seq > graph.scope.source_seq
      || (e.workflow_run_id && e.workflow_run_id !== graph.scope.run_id)) continue;
    roots.add(e.task_id);
  }
  return roots.size === 1 ? [...roots][0] : "";
}

// Never infer attempt identity from timestamps or task order. Incomplete
// snapshots and older servers still use the independent Loop/trace readers.
function pairedAttempts(
  events: StudioGraph["timeline"], graph: StudioGraph, parent: string, hasChildren: boolean, inferredRoot: boolean,
): typeof empty | undefined {
  const run = graph.scope.run_id;
  const latestByTask = new Map<string, string>();
  const starts = new Map<string, (typeof events)[number] | null>();
  const expiries = new Map<string, (typeof events)[number]>();
  const spans: AttemptRef[] = [], endings: EventRecord[] = [];
  let limited = false;
  for (const e of events) {
    if (e.attempt_conflict) {
      limited = true;
      continue;
    }
    if (!run || e.workflow_run_id !== run || !e.task_id || !e.attempt_id || !e.id ||
        (e.origin !== "" && e.origin !== "kernel")) return;
    latestByTask.set(e.task_id, e.id);
    const key = e.attempt_id;
    if (e.type === "task.attempt.started") {
      if (starts.has(key)) return;
      starts.set(key, e);
    } else {
      const first = starts.get(key);
      if (!first || first.task_id !== e.task_id || first.seq >= e.seq) return;
      // A proven shadow expiry stays in the timeline. Only its named receipt closes the interval.
      const expiry = expiries.get(key);
      if (e.attempt_reconciled_by !== undefined) {
        if (expiry || e.type !== "task.attempt.failed" || !e.attempt_reconciled_by || e.attempt_start_id ||
            first.origin !== "kernel" || e.origin !== "kernel") {
          limited = true;
          starts.set(key, null);
        } else expiries.set(key, e);
        continue;
      }
      if (expiry) {
        expiries.delete(key);
        if (e.id !== expiry.attempt_reconciled_by || e.seq <= expiry.seq || first.id !== e.attempt_start_id ||
            e.origin !== "kernel" || !e.causation_id ||
            (e.type !== "task.attempt.succeeded" && e.type !== "task.attempt.failed")) {
          limited = true;
          starts.set(key, null);
          continue;
        }
      }
      if (first.id !== e.attempt_start_id || e.causation_id === undefined) return;
      starts.set(key, null);
      endings.push(e);
      spans.push({
        trace_id: run, task_id: e.task_id, kind: "task.attempt", span_id: "", loopId: e.attempt_id,
        source_event_ids: [first.id, e.id], ended_at: e.ts, status: e.type.split(".").at(-1)!,
      });
    }
  }
  const statuses = new Map(graph.nodes.filter(n => n.kind === "task").map(n =>
    [studioTaskId(n), text(record(n.data.actual).status) || n.status],
  ));
  // The root may stay in todo during planning and parallel reviews. Each open
  // attempt needs its own kernel-bound, still-running operation in this run.
  const reviews = new Set(graph.nodes.filter(n => n.kind === "operation" && n.status === "running"
    && n.data.workflow_run_id === run && n.data.task_id === parent).map(n => text(n.data.started_event_id)));
  const open = [...starts.values()].filter(e => e !== null);
  const parallel = open.filter(e => e.task_id === parent).length > 1;
  limited ||= expiries.size > 0 || open.some(e => {
    if (!e.task_id) return true;
    const status = statuses.get(e.task_id);
    if (status === undefined && (!hasChildren || e.task_id !== parent)) return true;
    if (e.task_id === parent && (inferredRoot || parallel || e.running_operation_start_id)) {
      return !e.running_operation_start_id || (status !== undefined && status !== "todo" && !activeStatus(status))
        || !reviews.delete(e.running_operation_start_id);
    }
    if (latestByTask.get(e.task_id) !== e.id) return true;
    return status !== undefined && !activeStatus(status);
  });
  return { spans, endings, loading: false, limited };
}

// The parent is keyed by project, request, run and revision. Keep immutable
// event reads across refreshes, never across a change of run.
export function useStudioEvidence(project: string, boundRoot: string, graph: StudioGraph) {
  const root = useMemo(() => boundRoot || invocationRoot(graph), [boundRoot, graph]);
  const [trace, setTrace] = useState(empty);
  const [history, setHistory] = useState<PlanHistory>();
  const [pending, setPending] = useState(true);
  const [retry, reload] = useState(0);
  const cache = useRef(new Map<string, EventRecord>());
  const timeline = graph.timeline;
  const run = graph.scope.run_id;
  const first = timeline[0]?.seq || 0;
  const { latest, childStarts, terminalTypes, paired, requireTrace, conflicts, expiries } = useMemo(() => {
    const attempts = timeline.filter(e => e.type === "task.attempt.started" || attemptEnd(e.type));
    const hasChildren = attempts.some(e => e.task_id !== root);
    return {
      paired: pairedAttempts(attempts, graph, root, hasChildren, !boundRoot),
      // Older Studio headers carried attempt IDs but no binding proof. A
      // timestamp-only Loop entry cannot independently verify their leases.
      requireTrace: attempts.some(e => e.attempt_id || e.attempt_conflict),
      // Legacy traces can still close the span at an expiry the kernel has since reconciled.
      expiries: new Set(attempts.filter(e => e.attempt_reconciled_by !== undefined).map(e => e.id)),
      conflicts: new Set(attempts.filter(e => e.attempt_conflict || (e.workflow_run_id && e.workflow_run_id !== run))
        .map(e => e.id)),
      latest: attempts.at(-1)?.id,
      childStarts: attempts.filter(e => (!hasChildren || e.task_id !== root) && e.type === "task.attempt.started"),
      terminalTypes: unique(attempts.filter(e => e.type !== "task.attempt.started").map(e => e.type)).sort().join(","),
    };
  }, [graph, boundRoot, root, run, timeline]);
  const fallback = !paired;
  useEffect(() => {
    if (!fallback) return;
    const controller = new AbortController(),
      signal = controller.signal;
    setTrace((prev) => ({ ...prev, loading: true }));
    const ends = terminalTypes ? terminalTypes.split(",").map((type) => eventsOfType(project, type, first, signal)) : [];
    async function attempts() {
      if (requireTrace) return readSpans(project, run, signal);
      // A global Loop rebuild can take seconds while the project is busy.
      // Bound this optional read independently of the trace fallback.
      const budget = AbortSignal.any([signal, AbortSignal.timeout(1000)]);
      const loop = await getLoopView(project, { signal: budget }).catch(() => null);
      if (signal.aborted) return [];
      const pairs = loop ? loopAttempts(graph, loop) : [];
      const matched = new Set(pairs.map((s) => s.source_event_ids[0]));

      if (pairs.length && childStarts.length && childStarts.every((e) => matched.has(e.id))) return pairs;
      try {
        return [...(await readSpans(project, run, signal)), ...pairs];
      } catch (error) {
        if (!pairs.length) throw error;
        return pairs;
      }
    }
    void Promise.allSettled([attempts(), Promise.all(ends)] as const).then(([a, b]) => {
      if (signal.aborted) return;
      const spans = a.status === "fulfilled"
        ? a.value.filter(s => !s.source_event_ids.some(id => conflicts.has(id) || expiries.has(id))) : [];
      const refs = new Set(
        spans.filter((s) => s.trace_id === run && s.kind === "task.attempt").flatMap((s) => s.source_event_ids),
      );
      setTrace({
        spans,
        endings: b.status === "fulfilled" ? b.value.flat() : [],
        loading: false,
        limited: !!conflicts.size || a.status === "rejected" || b.status === "rejected" || childStarts.some((e) => !refs.has(e.id)),
      });
    });
    return () => controller.abort();
  }, [project, run, root, latest, terminalTypes, retry, first, fallback, requireTrace, conflicts, expiries]);

  // Prefer the scoped graph's plan fields. Raw event reads remain available
  // for older headers, independent admissions and on-demand evidence.
  const candidates = useMemo(() => {
    const seen = new Set<string>();
    return timeline.filter((e) => {
      if (e.type === "task_map.admitted") return true;
      if (!e.task_id || e.task_id === root) return false;
      if (e.type === "task.contract.update") {
        const repeated = seen.has(e.task_id);
        seen.add(e.task_id);
        return repeated;
      }
      return ["task.created", "task.updated", "task.superseded"].includes(e.type);
    });
  }, [timeline, root]);
  const key = JSON.stringify([candidates.map((e) => e.id), graph.versions.map((v) => [v.event_id, v.admitted, v.digest])]);
  useEffect(() => {
    const controller = new AbortController(),
      signal = controller.signal;
    setPending(true);
    async function read() {
      let partial = false;
      const admitted = graph.versions.filter((v) => v.admitted);
      const ids = new Set(candidates.map((e) => e.id));
      for (const e of candidates) {
        if (e.plan) cache.current.set(e.id, { ...e, payload: e.plan });
      }
      if (admitted.some((v) => !ids.has(v.event_id))) {
        try {
          const rows = await eventsOfType(project, "task_map.admitted", first, signal);
          for (const row of rows) if (row.id && extraAdmission(row, graph, root)) ids.add(row.id);
        } catch {
          partial = true;
        }
      }
      const queue = [...ids].filter((id) => !cache.current.has(id));
      async function worker() {
        while (queue.length && !signal.aborted) {
          const id = queue.shift()!;
          try {
            const { event } = await getTraceEventRaw(id, project);
            if (event.id === id && !signal.aborted) cache.current.set(id, event);
            else partial = true;
          } catch {
            partial = true;
          }
        }
      }
      await Promise.all(Array.from({ length: 4 }, worker));
      if (signal.aborted) return;
      const result = planHistory(
        graph,
        root,
        [...ids].flatMap((id) => cache.current.get(id) || []),
      );
      result.incomplete ||=
        partial ||
        admitted.some((v) => !result.versions.some((r) => r.id === v.event_id || (r.digest && r.digest === v.digest)));
      setHistory(result);
      setPending(false);
    }
    void read();
    return () => controller.abort();
  }, [project, root, run, key, retry]);
  return { trace: paired ?? trace, history, pending, retry: () => reload((n) => n + 1) };
}
