import type { EventRecord, LoopViewProjection, TraceLifecycleSpan } from "../../api/types";
import type { StudioGraph, SdlcNode } from "./sdlcGraphModel";
import { COLUMN_STEP, ROW_STEP } from "./studioLayout.js";

type Observations = { operationTokens: Record<string, unknown> };

export type Row = Record<string, unknown>;
export const record = (v: unknown): Row => (v && typeof v === "object" && !Array.isArray(v) ? (v as Row) : {});
export const strings = (v: unknown) => (Array.isArray(v) ? v.filter((s): s is string => typeof s === "string" && !!s) : []);
export const text = (v: unknown) => (typeof v === "string" ? v : "");
export const studioTaskId = (n: SdlcNode) => text(n.data.task_id) || n.id.replace(/^task:/, "");
export const attemptEnd = (type: string) =>
  /^task\.attempt\.(failed|cancelled|succeeded|completed|superseded|deadlettered)$/.test(type);
export const stamp = (v: unknown) => Date.parse(text(v)) || 0;
export const short = (id: string) => id.replace(/^TASK-(?=[a-zA-Z])/, "");
export const bad = (s: string) => ["failed", "blocked", "rejected", "error", "deadlettered"].includes(s);
export const done = (s: string) => ["passed", "completed", "done", "succeeded", "settled", "closed", "approved"].includes(s);
export const unique = <T>(values: T[]) => Array.from(new Set(values));
export type Translator = (zh: string, en: string) => string;
export type StudioEvent = Pick<StudioGraph["timeline"][number], "id" | "seq" | "ts" | "type" | "task_id">;
export function stageName(stage: string, t: Translator) {
  const labels: Record<string, string> = {
    impl: t("实施", "Implementation"),
    verify: t("验证", "Verification"),
    integration: t("集成", "Integration"),
    "prd-post-verify-discovery": t("缺口发现", "Discovery"),
    "prd-plan": t("规划", "Planning"),
    "prd-lanes-final": t("终审", "Final review"),
    "prd-lanes-verify": t("并行验证", "Parallel checks"),
  };
  return labels[stage] || stage || t("未分组", "Other");
}

function operation(n: SdlcNode, observations: Observations) {
  const d = n.data,
    agent = record(d.agent_binding),
    id = text(d.operation_id) || n.id;
  const value = observations.operationTokens[id];
  return {
    id,
    task: text(d.task_id),
    stage: text(d.task_pipeline_stage) || text(d.parent_stage_id) || text(d.compiled_stage_id),
    role: text(d.role_instance),
    start: stamp(d.started_at),
    end: stamp(d.finished_at),
    status: text(d.semantic_verdict) || n.status,
    backend: text(agent.backend),
    model: text(agent.model),
    first: text(d.started_event_id),
    last: text(d.last_event_id),
    reason: text(d.reason),
    tokens: typeof value === "number" && value >= 0 ? value : null,
  };
}
export type Operation = ReturnType<typeof operation>;
// Loop may cover a different delivery. Accept its attempt identity only
// when both lifecycle boundaries are unambiguous in this graph.
export type AttemptRef = Pick<
  TraceLifecycleSpan,
  "trace_id" | "span_id" | "task_id" | "kind" | "source_event_ids" | "status" | "ended_at"
> & { loopId?: string };
export function loopAttempts(graph: StudioGraph, loop: LoopViewProjection): AttemptRef[] {
  if (loop?.project_id !== graph.scope.project_id || loop.run?.run_id !== graph.scope.run_id) return [];
  const rows: AttemptRef[] = [];
  const starts = new Map<string, StudioEvent[]>(),
    bySeq = new Map<number, StudioEvent>();
  for (const e of graph.timeline) {
    bySeq.set(e.seq, e);
    if (e.type !== "task.attempt.started") continue;
    const key = JSON.stringify([e.task_id, e.ts]);
    starts.set(key, [...(starts.get(key) || []), e]);
  }
  for (const task of loop.timeline?.tasks || [])
    for (const a of task.attempts) {
      const first = starts.get(JSON.stringify([task.id, a.started_ts]));
      const end = a.terminal,
        last = end?.seq && bySeq.get(end.seq);
      if (
        !a.attempt_id ||
        a.orphan ||
        a.record_kind === "signal" ||
        !first ||
        first.length !== 1 ||
        !end ||
        !last ||
        last.task_id !== task.id ||
        end.ts !== last.ts ||
        last.type !== end.type ||
        last.seq <= first[0].seq ||
        !attemptEnd(last.type)
      )
        continue;
      rows.push({
        trace_id: graph.scope.run_id,
        task_id: task.id,
        kind: "task.attempt",
        span_id: "",
        loopId: a.attempt_id,
        source_event_ids: [first[0].id, last.id],
        ended_at: end.ts,
        status: last.type.split(".").at(-1)!,
      });
    }
  return rows;
}
export interface Attempt {
  span?: string;
  id: string;
  task: string;
  status: string;
  start: number;
  end: number;
  first: StudioEvent;
  last?: StudioEvent;
  operation?: Operation;
}
export interface StudioTask {
  id: string;
  name: string;
  status: string;
  up: string[];
  ops: Operation[];
  tries: Attempt[];
  events: StudioEvent[];
  start: number;
  end: number;
  supersedes: string[];
}
export function buildStudio(
  graph: StudioGraph,
  root: string,
  observations: Observations,
  spans: AttemptRef[],
  endings: EventRecord[],
) {
  const { run_id: run } = graph.scope;
  const events = graph.timeline || [];
  const byId = new Map<string, StudioEvent>(events.map((e) => [e.id, e]));
  const ops = graph.nodes
    .filter((n) => n.kind === "operation" && (!n.data.workflow_run_id || n.data.workflow_run_id === run))
    .map((n) => operation(n, observations))
    .sort((a, b) => a.start - b.start);
  const causes = new Map<string, string>();
  for (const e of endings) {
    const bound = e.id && byId.get(e.id);
    if (bound && bound.seq === e.seq && bound.type === e.type && e.task_id === bound.task_id && e.causation_id) {
      causes.set(bound.id, e.causation_id);
    }
  }
  const tasks = new Map<string, StudioTask>();
  const nodes = graph.nodes.filter((n) => n.kind === "task");
  const ids = new Map(nodes.map((n) => [n.id, studioTaskId(n)]));
  const inputs = new Map<string, string[]>();
  const operations = new Map<string, Operation[]>();
  function append<T>(index: Map<string, T[]>, key: string, value: T) {
    const group = index.get(key);
    if (group) group.push(value);
    else index.set(key, [value]);
  }
  // Preserve operation order and explicit empty dependency lists. Only
  // tasks without a declared list use the incoming graph edges.
  for (const op of ops) append(operations, op.task, op);
  if (nodes.some(n => !Array.isArray(n.data.blocked_by))) {
    for (const edge of graph.edges) {
      if (edge.relation !== "depends_on") continue;
      const source = ids.get(edge.source);
      if (source) append(inputs, edge.target, source);
    }
  }
  for (const n of nodes) {
    const id = ids.get(n.id)!;
    if (!id || (id === root && nodes.length > 1)) continue;
    const actual = record(n.data.actual);
    const up = Array.isArray(n.data.blocked_by) ? strings(n.data.blocked_by) : inputs.get(n.id) || [];
    const plan = record(n.data.planned);
    // Revisions are declared by the plan, never inferred from a task suffix.
    const supersedes = unique([
      ...strings(plan.supersedes_task_ids),
      ...strings(record(plan.payload).supersedes_task_ids),
    ]).filter((other) => other !== id);
    tasks.set(id, {
      id,
      name: text(actual.title) || n.label || id,
      status: text(actual.status) || n.status,
      up: unique(up),
      ops: operations.get(id) || [],
      tries: [],
      events: [],
      start: stamp(actual.started_at),
      end: stamp(actual.completed_at),
      supersedes,
    });
  }
  for (const e of events) if (e.task_id) tasks.get(e.task_id)?.events.push(e);
  for (const s of spans) {
    const task = tasks.get(s.task_id || "");
    if (!task || s.trace_id !== run || s.kind !== "task.attempt") continue;
    const refs = s.source_event_ids.map((id) => byId.get(id)).filter((e): e is StudioEvent => !!e && e.task_id === task.id);
    const first = refs.find((e) => e.type === "task.attempt.started");
    const last = refs.find((e) => attemptEnd(e.type));
    if (!first || (s.ended_at && !last) || (last && first.seq > last.seq)) continue;
    // An interval may enclose integration as well as verification. Only the
    // terminal event's cause can attribute the operation to this attempt.
    const cause = last && causes.get(last.id);
    const matches = cause
      ? task.ops.filter(
          (o) =>
            o.last === cause &&
            (byId.get(o.first)?.seq ?? -1) >= first.seq &&
            (byId.get(o.last)?.seq ?? Infinity) <= last!.seq,
        )
      : [];
    if (task.tries.some((a) => a.first.id === first.id)) continue;
    task.tries.push({
      id: first.id,
      span: s.span_id || undefined,
      task: task.id,
      status: s.status,
      first,
      last,
      start: stamp(first.ts),
      end: stamp(last?.ts),
      operation: matches.length === 1 ? matches[0] : undefined,
    });
  }
  for (const task of tasks.values()) task.tries.sort((a, b) => a.first.seq - b.first.seq);
  const list = [...tasks.values()].sort((a, b) => a.id.localeCompare(b.id, "en", { numeric: true }));
  return { tasks, list, ops, byId, events, run, stages: unique(list.flatMap((t) => t.ops.map((o) => o.stage))) };
}
export type Studio = ReturnType<typeof buildStudio>;
export function initialTask(studio: Studio) {
  const live = studio.list.find((t) => ["in_progress", "running", "blocked", "failed"].includes(t.status));
  const revised = studio.list.find((t) =>
    t.supersedes.some((id) => ["cancelled", "superseded", "failed"].includes(studio.tasks.get(id)?.status || "")),
  );
  return live || revised || studio.list.find((t) => t.tries.some((a) => bad(a.status))) || studio.list[0];
}
export interface Contract {
  version: number;
  scope: string[];
  behavior: string;
  verification: string;
}
export interface PlanTask {
  created: number;
  up: string[];
  seq: number;
  contract?: Contract;
  retired?: boolean;
  reopened?: boolean;
}
export type PlanVersion = {
  seq: number;
  id: string;
  ts: string;
  tasks: Map<string, PlanTask>;
  independent: boolean;
  digest: string;
  ids: string[];
};
export type PlanHistory = {
  versions: PlanVersion[];
  created: Map<string, PlanTask>;
  events: Map<string, EventRecord>;
  incomplete: boolean;
};
export function contractOf(value: unknown, version: number): Contract | undefined {
  const c = record(value);
  return Object.keys(c).length
    ? { version, behavior: text(c.behavior), scope: strings(c.scope), verification: text(c.verification) }
    : undefined;
}
export function extraAdmission(e: EventRecord, graph: StudioGraph, root: string) {
  const p = e.payload;
  return (
    !!root &&
    e.type === "task_map.admitted" &&
    !!e.seq &&
    e.seq <= graph.scope.source_seq &&
    (p?.pdd_id === root || p?.feature_id === root) &&
    !!p.task_map_ref &&
    graph.versions.some((v) => v.admitted && v.ref === p.task_map_ref && !!v.digest && v.seq >= e.seq!)
  );
}
export function planHistory(graph: StudioGraph, root: string, records: EventRecord[]): PlanHistory {
  const created = new Map<string, PlanTask>(),
    tasks = new Map<string, PlanTask>();
  const versions: PlanVersion[] = [],
    events = new Map<string, EventRecord>();
  const sources = new Map(graph.timeline.map((e) => [e.id, e]));
  const allowed = new Set(
    graph.nodes.filter((n) => n.kind === "task").map(studioTaskId),
  );
  const pending = new Map<string, PlanTask>();
  let incomplete = false;
  for (const e of records.slice().sort((a, b) => Number(a.seq) - Number(b.seq))) {
    if (!e.id || !e.seq || !e.ts || e.seq > graph.scope.source_seq || events.has(e.id)) continue;
    const source = sources.get(e.id),
      p = e.payload || {};
    if (!source) {
      if (
        !extraAdmission(e, graph, root) ||
        !graph.versions.some(
          (v) => v.admitted && v.ref === p.task_map_ref && v.seq >= e.seq! && v.digest && v.digest === p.task_map_digest,
        )
      )
        continue;
    } else if (e.seq !== source.seq || e.type !== source.type || (e.task_id || "") !== (source.task_id || "")) continue;
    const id = e.task_id || "";
    if (e.type === "task_map.admitted") {
      const ids = strings(p.task_ids).filter((k) => allowed.has(k));
      const version = graph.versions.find((v) => v.event_id === e.id);
      if (!ids.length || (version && (!version.admitted || (version.digest && version.digest !== p.task_map_digest)))) {
        incomplete = true;
        continue;
      }
      for (const k of ids) {
        const entry = pending.get(k);
        if (entry) {
          tasks.set(k, entry);
          pending.delete(k);
        } else if (!tasks.has(k)) incomplete = true;
      }
      versions.push({
        seq: e.seq,
        id: e.id,
        ts: e.ts,
        tasks: new Map(tasks),
        independent: !source,
        digest: text(p.task_map_digest),
        ids,
      });
    } else if (allowed.has(id)) {
      const prev = pending.get(id) || tasks.get(id);
      if (e.type === "task.created" && !prev) {
        const task = record(p.task);
        if (!Object.keys(task).length) {
          incomplete = true;
          continue;
        }
        const entry = { created: e.seq, seq: e.seq, up: strings(task.blocked_by), contract: contractOf(task.contract, 1) };
        pending.set(id, entry);
        created.set(id, entry);
      } else if (prev) {
        const updates = record(p.updates);
        if (e.type === "task.updated" && Array.isArray(updates.blocked_by)) {
          (pending.has(id) ? pending : tasks).set(id, { ...prev, seq: e.seq, up: strings(updates.blocked_by) });
        } else if (e.type === "task.superseded") {
          tasks.set(id, { ...prev, seq: e.seq, retired: true });
        } else if (
          e.type === "task.contract.update" &&
          (p.reopened_from_terminal || Number(p.contract_authority_sequence) > 1)
        ) {
          pending.set(id, {
            ...prev,
            seq: e.seq,
            reopened: p.reopened_from_terminal === true,
            contract: contractOf(p.contract, Number(p.contract_authority_sequence) || 0),
          });
        }
      }
    }
    events.set(e.id, e);
  }
  return { versions, created, events, incomplete };
}
export function difference(a?: PlanTask, b?: PlanTask) {
  if (!b) return "absent";
  if (!a) return "new";
  if (b.retired && !a.retired) return "retired";
  if (b.contract?.version !== a.contract?.version) return b.reopened ? "reopen" : "contract";
  if (a.up.length !== b.up.length || a.up.some((id) => !b.up.includes(id))) return "edge";
  return "same";
}
export function versionLabel(versions: PlanVersion[], index: number, t: Translator) {
  const version = versions[index];
  if (!version) return "—";
  if (version.independent) return t("语义重规划", "Separate replan");
  if (!index) return t("初始计划", "Initial plan");
  if ([...version.tasks.values()].some((task) => task.reopened && task.seq > versions[index - 1].seq))
    return t("契约修订", "Contract revision");
  return t("计划修订 ", "Revision ") + index;
}

export function dependencies(model: Studio, history: PlanHistory | undefined, early: boolean) {
  const up = new Map<string, string[]>(),
    down = new Map<string, string[]>(),
    revisions = new Map<string, string[]>();
  function append(index: Map<string, string[]>, id: string, value: string) {
    index.set(id, [...(index.get(id) || []), value]);
  }
  for (const task of model.list) {
    const inputs = early ? history?.created.get(task.id)?.up || [] : task.up;
    const ids = inputs.filter((id) => model.tasks.has(id) && id !== task.id);
    up.set(task.id, ids);
    for (const id of ids) append(down, id, task.id);
    for (const prior of task.supersedes)
      if (model.tasks.has(prior)) {
        append(revisions, prior, task.id);
        append(revisions, task.id, prior);
      }
  }
  return { up, down, revisions };
}
export type Dependencies = ReturnType<typeof dependencies>;

export function placeTasks(tasks: StudioTask[], links: Dependencies, selected: string, focus: boolean) {
  const { up, down, revisions } = links;
  const near = new Set([
    selected,
    ...(up.get(selected) || []),
    ...(down.get(selected) || []),
    ...(revisions.get(selected) || []),
  ]);
  const list = focus ? tasks.filter((x) => near.has(x.id)) : tasks;
  const scope = new Set(list.map((x) => x.id));
  const pending = new Map(list.map((x) => [x.id, up.get(x.id)?.filter((id) => scope.has(id)).length || 0]));
  const queue = list.map((t) => t.id).filter((id) => !pending.get(id));
  const depth = new Map<string, number>();
  // Use a bounded topological walk. Cyclic or incomplete inputs remain inspectable.
  for (let i = 0; i < queue.length; i++) {
    const id = queue[i];
    for (const child of down.get(id) || [])
      if (scope.has(child)) {
        depth.set(child, Math.max(depth.get(child) || 0, (depth.get(id) || 0) + 1));
        const n = pending.get(child)! - 1;
        pending.set(child, n);
        if (!n) queue.push(child);
      }
  }
  const columns = new Map<number, StudioTask[]>();
  for (const t of list) {
    const x = depth.get(t.id) || 0;
    if (!columns.has(x)) columns.set(x, []);
    columns.get(x)!.push(t);
  }
  const rows = new Map<string, number>();
  return [...columns.entries()].sort(([a], [b]) => a - b).flatMap(([x, column]) => {
    // Order parallel lanes by their immediate parents. A common ancestor
    // several columns away should not pull separate branches together.
    const center = Math.floor(column.length / 2);
    const order = new Map<string, { rank: number; index: number }>();
    for (const [i, task] of column.entries()) {
      const parents = (up.get(task.id) || []).filter(id => rows.has(id) && (depth.get(id) ?? 0) === x - 1);
      const rank = parents.length ? parents.reduce((n, id) => n + rows.get(id)!, 0) / parents.length : i - center;
      order.set(task.id, { rank, index: i });
    }
    // Revisions at the same depth reuse the predecessor's sort key.
    for (const task of column) {
      const prior = task.supersedes.find(id => order.has(id));
      if (prior) order.set(task.id, order.get(prior)!);
    }
    column.sort((a, b) => {
      const left = order.get(a.id)!, right = order.get(b.id)!;
      return left.rank - right.rank || left.index - right.index;
    });
    return column.map((task, i) => {
      const row = column.length === 1 ? Math.round(order.get(task.id)!.rank) : i - center;
      rows.set(task.id, row);
      return { task, position: { x: x * COLUMN_STEP, y: row * ROW_STEP } };
    });
  });
}

export function statusText(status: string, t: Translator) {
  const zh: Record<string, string> = {
    backlog: "待办",
    queued: "已排队",
    dispatched: "已派发",
    review: "评审中",
    testing: "测试中",
    succeeded: "成功",
    error: "错误",
    approved: "已批准",
    closed: "已关闭",
    archived: "已归档",
    passed: "通过",
    failed: "失败",
    cancelled: "已取消",
    done: "已完成",
    completed: "已完成",
    pending: "待处理",
    blocked: "受阻",
    in_progress: "执行中",
    running: "执行中",
    paused: "已暂停",
    rejected: "驳回",
    settled: "已结束",
    superseded: "已替代",
    deadlettered: "已转入死信队列",
    ready: "就绪",
  };
  return t(zh[status] || status, status.replaceAll("_", " "));
}
