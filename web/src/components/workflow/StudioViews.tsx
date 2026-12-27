import { useEffect, useRef, useState } from "react";
import { ArrowRight, ArrowUpRight, ChevronRight, Focus, Rows3, Scan } from "lucide-react";
import { formatDateTime } from "../../lib/uiPreferences";
import { Mark } from "./StudioCanvas";
import { duration } from "./workflowIndexModel";
import {
  bad,
  difference,
  short,
  stageName,
  versionLabel,
  type Attempt,
  type PlanVersion,
  type PlanTask,
  type StudioTask,
  type Studio,
  type Translator,
} from "./studioModel";

export const clock = (ms: number, full = false) => (ms ? formatDateTime(new Date(ms).toISOString(), undefined, !full) : "—");
export const elapsed = (ms: number) => (ms > 0 ? duration(Math.round(ms / 1000)) : "—");
export type Selection = { task: string; stage?: string; attempt?: string };
interface Common {
  loading: boolean;
  limited: boolean;
  model: Studio;
  current: StudioTask;
  choose: (s: Selection, log?: boolean) => void;
  selection: Selection;
  t: Translator;
}
export function TaskLabel({ task }: { task: StudioTask }) {
  return (
    <span className="ws-task" title={task.id + " · " + task.name}>
      <Mark status={task.status} />
      <code>{short(task.id)}</code>
      <span>{task.name}</span>
    </span>
  );
}
export function Matrix({
  model,
  current,
  selection,
  choose,
  t,
  loading,
  limited,
  allOperations,
}: Common & { allOperations: () => void }) {
  const selected = current.tries.find((x) => x.id === selection.attempt)?.operation?.stage ?? selection.stage;
  const stages = model.stages;
  const ops = model.list.flatMap((x) => x.ops);
  return (
    <div className="ws-table-view">
      <div className="ws-line">
        <h3>{t("阶段分布", "Stage breakdown")}</h3>
        <span>
          {model.list.length} {t("任务", "tasks")} · {ops.length} {t("操作", "operations")}
        </span>
        <button className="ws-right" onClick={allOperations}>
          {t("全部操作", "All operations")} {model.ops.length}
          <ArrowUpRight />
        </button>
      </div>
      <table className="ws-table" data-testid="studio-matrix">
        <thead>
          <tr>
            <th>{t("任务", "Task")}</th>
            {stages.map((stage) => (
              <th key={stage}>
                {stageName(stage, t)} <small>{ops.filter((o) => o.stage === stage).length}</small>
              </th>
            ))}
            <th>{t("尝试", "Attempts")}</th>
          </tr>
        </thead>
        <tbody>
          {model.list.map((task) => (
            <tr key={task.id} data-selected={task.id === current.id}>
              <td>
                <button onClick={() => choose({ task: task.id })}>
                  <TaskLabel task={task} />
                </button>
              </td>
              {stages.map((stage, i) => {
                const list = task.ops.filter((o) => o.stage === stage);
                return (
                  <td key={stage}>
                    {!list.length ? (
                      "·"
                    ) : (
                      <button
                        className="ws-segments"
                        data-stage={stage}
                        data-task={task.id}
                        title={
                          stageName(stage, t) +
                          " · " +
                          elapsed(list.reduce((s, o) => s + (o.start && o.end ? o.end - o.start : 0), 0))
                        }
                        aria-pressed={task.id === current.id && selected === stage}
                        onClick={() => choose({ task: task.id, stage }, true)}
                      >
                        <span>
                          {list.map((o) => (
                            <i
                              key={o.id}
                              style={{
                                background: bad(o.status)
                                  ? "var(--ws-fail)"
                                  : ["var(--ws-link)", "#389ba6", "#7094d9", "#c99655"][i % 4],
                              }}
                            />
                          ))}
                        </span>
                        {list.length}
                      </button>
                    )}
                  </td>
                );
              })}
              <td>
                <button onClick={() => choose({ task: task.id }, true)}>
                  {task.tries.length || (loading ? "…" : limited ? "—" : 0)}
                  <ChevronRight />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="ws-hint">
        {t(
          "红色表示驳回、阻止或失败。选择色条查看对应操作。",
          "Red marks rejected, blocked or failed operations. Select a bar to inspect it.",
        )}
      </p>
    </div>
  );
}

export type Range = [number, number];
function Brush({
  all,
  start,
  end,
  change,
  t,
}: {
  all: Attempt[];
  start: number;
  end: number;
  change: (r: Range) => void;
  t: Translator;
}) {
  const ref = useRef<{ x: number; initial: Range; edge: string }>();
  const min = all[0].start,
    max = Math.max(...all.map((x) => x.end)),
    width = max - min;
  const bins = Array.from(
    { length: 88 },
    (_, i) => all.filter((x) => x.start < min + ((i + 1) * width) / 88 && x.end > min + (i * width) / 88).length,
  );
  const peak = Math.max(...bins, 1);
  const at = (e: React.PointerEvent<HTMLDivElement>) => {
    const b = e.currentTarget.getBoundingClientRect();
    return Math.min(max, Math.max(min, min + (width * (e.clientX - b.left)) / b.width));
  };
  return (
    <>
      <div
        className="ws-brush"
        data-testid="studio-brush"
        aria-label={t("拖动选择时间区间", "Drag to select a time window")}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          const edge = (e.target as HTMLElement).dataset.edge || "";
          ref.current = {
            x: at(e),
            initial: [start, end],
            edge: edge === "move" && start === min && end === max ? "" : edge,
          };
        }}
        onLostPointerCapture={() => {
          ref.current = undefined;
        }}
        onPointerMove={(e) => {
          if (!ref.current) return;
          const {
              x,
              initial: [a, b],
              edge,
            } = ref.current,
            v = at(e),
            span = Math.min(60000, width / 40);
          if (edge === "start") change([Math.min(v, b - span), b]);
          else if (edge === "end") change([a, Math.max(v, a + span)]);
          else if (edge === "move") {
            const left = Math.max(min, Math.min(max - b + a, a + v - x));
            change([left, left + b - a]);
          } else if (Math.abs(v - x) > span) change([Math.min(x, v), Math.max(x, v)]);
        }}
      >
        {bins.map((n, i) => (
          <i key={i} style={{ height: 5 + (90 * n) / peak + "%" }} />
        ))}
        <div data-edge="move" style={{ left: (100 * (start - min)) / width + "%", right: (100 * (max - end)) / width + "%" }}>
          <span data-edge="start" />
          <span data-edge="end" />
        </div>
      </div>
      <div className="ws-times">
        <span>{clock(min)}</span>
        <b>
          {clock(start)} – {clock(end)} · {elapsed(end - start)}
        </b>
        <span>{clock(max)}</span>
      </div>
    </>
  );
}
export function Timeline({
  model,
  current,
  choose,
  selection,
  t,
  loading,
  limited,
  range,
  change,
}: Common & { range?: Range; change: (r?: Range) => void }) {
  const [emptyRows, showEmpty] = useState(false);
  const all = model.list
    .flatMap((x) => x.tries)
    .filter((a) => a.start && a.end > a.start)
    .sort((a, b) => a.start - b.start);
  if (!all.length && loading)
    return <p className="ws-message">{t("正在核对尝试起止事件…", "Checking attempt boundaries…")}</p>;
  if (!all.length && limited)
    return <p className="ws-message">{t("暂时无法加载尝试记录，请重试。", "Attempts unavailable. Please retry.")}</p>;
  if (!all.length)
    return (
      <p className="ws-message">
        {t("还没有已配对的尝试。可从阶段视图查看操作。", "No paired attempts yet. Inspect operations in Stages.")}
      </p>
    );
  const min = all[0].start,
    max = Math.max(...all.map((a) => a.end));
  const [start, end] =
    range && range[0] < max && range[1] > min ? [Math.max(min, range[0]), Math.min(max, range[1])] : [min, max];
  const zoomed = start > min || end < max,
    visible = all.filter((a) => a.start < end && a.end > start);
  const list = model.list
    .filter((task) => emptyRows || !zoomed || task === current || visible.some((a) => a.task === task.id))
    .sort((a, b) => (a.tries[0]?.start || Infinity) - (b.tries[0]?.start || Infinity));
  const select = (a: Attempt) => choose({ task: a.task, attempt: a.id }, true);
  const focus = () => {
    const attempts = all.filter((a) => a.task === current.id);
    if (!attempts.length) return;
    const a = attempts[0].start,
      b = attempts[attempts.length - 1].end,
      pad = Math.max(1000, (b - a) * 0.16);
    change([Math.max(min, a - pad), Math.min(max, b + pad)]);
  };
  const pos = (n: number) => Math.max(0, Math.min(100, (100 * (n - start)) / (end - start)));
  return (
    <div className="ws-table-view">
      <div className="ws-line">
        <h3>{t("执行时间线", "Execution timeline")}</h3>
        {visible.length} / {all.length} {t("次尝试", "attempts")}
        <span className="ws-right" />
        {zoomed && (
          <button onClick={() => showEmpty(!emptyRows)}>
            <Rows3 />
            {emptyRows ? t("隐藏空行", "Hide empty") : t("显示空行", "Show empty")}
          </button>
        )}
        <button onClick={focus} disabled={!all.some((a) => a.task === current.id)}>
          <Focus />
          {t("聚焦所选", "Focus task")}
        </button>
        <button onClick={() => change()}>
          <Scan />
          {t("全程", "Reset")}
        </button>
      </div>
      <Brush all={all} start={start} end={end} change={change} t={t} />
      <div className="ws-gantt" data-testid="studio-timeline">
        <div className="ws-track">
          <span>{t("任务", "Task")}</span>
          <div className="ws-times">
            {Array.from({ length: 6 }, (_, i) => (
              <span key={i}>{clock(start + (i * (end - start)) / 5)}</span>
            ))}
          </div>
        </div>
        {list.map((task) => (
          <div key={task.id} className="ws-track" data-selected={task === current}>
            <button onClick={() => choose({ task: task.id })}>
              <TaskLabel task={task} />
            </button>
            <div className="ws-bars">
              {visible
                .filter((a) => a.task === task.id)
                .map((a) => (
                  <button
                    key={a.id}
                    data-failed={bad(a.status)}
                    aria-pressed={
                      selection.attempt === a.id ||
                      (!!selection.stage && selection.stage === a.operation?.stage && task === current)
                    }
                    onClick={() => select(a)}
                    title={[task.id, a.operation?.role, clock(a.start, true), elapsed(a.end - a.start)]
                      .filter(Boolean)
                      .join(" · ")}
                    style={{ left: pos(a.start) + "%", width: pos(a.end) - pos(a.start) + "%" }}
                  >
                    {pos(a.end) - pos(a.start) > 17 ? a.operation?.role : ""}
                  </button>
                ))}
              {task === current && zoomed && !visible.some((a) => a.task === task.id) && (
                <button className="ws-reset" onClick={() => change()}>
                  {t("查看全程", "Show full range")}
                </button>
              )}
            </div>
          </div>
        ))}
      </div>
      <p className="ws-hint">
        {t(
          "拖动上方选区缩放。红色表示失败，点击条形查看单次尝试。",
          "Drag above to zoom. Red marks failures. Select a bar to inspect the attempt.",
        )}
      </p>
      {zoomed && (
        <>
          <div className="ws-line">
            <h3>{t("区间内的尝试", "Attempts in window")}</h3>
            {t("按开始时间排序，显示完整用时", "Ordered by start time, full duration")}
          </div>
          {visible.map((a) => (
            <button className="ws-chrono" key={a.id} data-selected={a.id === selection.attempt} onClick={() => select(a)}>
              <code>{clock(a.start)}</code>
              <span>
                <Mark status={a.status} />
                {short(a.task)}
              </span>
              <span>{stageName(a.operation?.stage || "", t)}</span>
              <span>{a.operation?.role}</span>
              <span>{elapsed(a.end - a.start)}</span>
              <code>#{a.last?.seq}</code>
            </button>
          ))}
        </>
      )}
    </div>
  );
}

export type Pair = { a: number; b: number };
export function pairFor(versions: PlanVersion[], pair?: Pair) {
  const last = versions.length - 1;
  const a = versions.findIndex((v) => v.seq === pair?.a),
    b = versions.findIndex((v) => v.seq === pair?.b);
  return a >= 0 && b > a ? { a, b } : { a: 0, b: last };
}
type Kind = ReturnType<typeof difference>;
export function kindLabel(k: Kind, t: Translator) {
  return {
    new: t("新增", "Added"),
    same: t("未变", "Unchanged"),
    edge: t("换上游", "Rewired"),
    retired: t("被替代", "Replaced"),
    reopen: t("重开", "Reopened"),
    contract: t("契约变更", "Contract"),
    absent: t("尚未接纳", "Not admitted"),
  }[k];
}
export function describe(p: PlanTask | undefined, k: Kind, t: Translator, compact = false) {
  if (!p) return t("尚未接纳", "Not admitted");
  if (p.retired) return t("已被替代", "Replaced");
  if ((k === "contract" || k === "reopen") && p.contract)
    return (
      t("契约", "Contract") +
      " v" +
      (p.contract.version || "?") +
      " · " +
      p.contract.scope.length +
      t(" 个范围项", " scope entries")
    );
  if (compact && p.up.length > 1) return p.up.length + t(" 个上游任务", " upstream tasks");
  return p.up.length ? t("依赖 ", "Requires ") + p.up.map(short).join(", ") : t("无上游依赖", "No dependencies");
}
export function PlanDiff({
  model,
  current,
  choose,
  t,
  versions,
  pair,
  change,
  evidence,
}: Common & {
  versions: PlanVersion[];
  pair?: Pair;
  change: (p: Pair) => void;
  evidence: (id: string) => void;
}) {
  const [all, showAll] = useState(false);
  const { a, b } = pairFor(versions, pair);
  const left = versions[a],
    right = versions[b];
  const rows = model.list.map((task) => {
    const before = left?.tasks.get(task.id),
      after = right?.tasks.get(task.id);
    return { task, before, after, kind: difference(before, after) } as const;
  });
  const keys: Kind[] = ["new", "reopen", "contract", "edge", "retired"];
  const changed = rows.filter((x) => keys.includes(x.kind)).sort((x, y) => keys.indexOf(x.kind) - keys.indexOf(y.kind));
  const shown = all ? rows.filter((x) => x.after) : changed;
  const pin = rows.find((x) => x.task === current && !shown.includes(x));
  const select = (i: number, j: number) => change({ a: versions[i].seq, b: versions[j].seq });
  const row = ({ task, before, after, kind }: (typeof rows)[number]) => (
    <button
      key={task.id}
      className="ws-diff"
      data-selected={task === current}
      data-task={task.id}
      onClick={() => choose({ task: task.id })}
    >
      <TaskLabel task={task} />
      <span data-kind={kind}>{kindLabel(kind, t)}</span>
      <span>{describe(before, kind, t, true)}</span>
      <span>
        <ArrowRight />
        {describe(after, kind, t, true)}
      </span>
      <ChevronRight />
    </button>
  );
  return (
    <div className="ws-compare" data-testid="studio-compare">
      <div className="ws-line">
        <h3>{t("计划演进", "Plan history")}</h3>
        {versions.length} {t("次接纳", "admissions")}
      </div>
      <div className="ws-versions">
        {versions.map((v, i) => (
          <button
            key={v.id}
            data-on={i === a || i === b}
            data-between={i >= a && i < b}
            onClick={() => (versions.length > 1 ? select(i ? i - 1 : 0, i || versions.length - 1) : evidence(v.id))}
            title={clock(Date.parse(v.ts), true) + " · " + v.digest}
          >
            <code>
              {clock(Date.parse(v.ts))}　#{v.seq}
            </code>
            <i />
            <b>{versionLabel(versions, i, t)}</b>
            <span>
              {v.ids.length} {t("项接纳", "admitted")}
            </span>
          </button>
        ))}
      </div>
      {versions.length < 2 ? (
        <p className="ws-hint">{t("需要至少两次已接纳的计划才能对比。", "Comparison requires two admitted plans.")}</p>
      ) : (
        <>
          <div className="ws-line ws-chooser">
            {(["A", "B"] as const).map((side, i) => (
              <label key={side}>
                {!!i && <ArrowRight />}
                {side}
                <select
                  aria-label={side}
                  value={i ? b : a}
                  onChange={(e) => (i ? select(a, +e.target.value) : select(+e.target.value, b))}
                >
                  {versions.map((v, j) => (
                    <option key={v.id} value={j} disabled={i ? j <= a : j >= b}>
                      {versionLabel(versions, j, t)} · #{v.seq}
                    </option>
                  ))}
                </select>
              </label>
            ))}
            <div className="ws-seg ws-right">
              <button aria-pressed={!all} onClick={() => showAll(false)}>
                {t("变更", "Changed")} {changed.length}
              </button>
              <button aria-pressed={all} onClick={() => showAll(true)}>
                {t("全部", "All")} {right.tasks.size}
              </button>
            </div>
          </div>
          <div className="ws-line ws-stat">
            {keys.map(
              (k) =>
                changed.some((x) => x.kind === k) && (
                  <span key={k} data-kind={k}>
                    {kindLabel(k, t)} {changed.filter((x) => x.kind === k).length}
                  </span>
                ),
            )}
            <button className="ws-right" onClick={() => evidence(left.id)}>
              A #{left.seq}
              <ArrowUpRight />
            </button>
            <button onClick={() => evidence(right.id)}>
              B #{right.seq}
              <ArrowUpRight />
            </button>
          </div>
          <section className="ws-change-list">
            <div className="ws-diff">
              <span>{t("任务", "Task")}</span>
              <span>{t("变化", "Change")}</span>
              <span>A　{versionLabel(versions, a, t)}</span>
              <span>B　{versionLabel(versions, b, t)}</span>
            </div>
            {shown.map(row)}
          </section>
          {pin && (
            <>
              <p className="ws-hint">{t("当前选中 · 不在筛选结果内", "Selection outside this filter")}</p>
              {row(pin)}
            </>
          )}
          <p className="ws-hint">
            {t(
              "按接纳事件累计还原，保留被替代任务。名称与状态取自当前任务图。",
              "Reconstructed from admissions, including replaced tasks. Names and statuses reflect the current graph.",
            )}
          </p>
        </>
      )}
    </div>
  );
}

export function useRevealSelection(id: string, view: string) {
  const parent = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = parent.current?.querySelector<HTMLElement>('[data-selected="true"]');
    if (el && parent.current) {
      const r = el.getBoundingClientRect(),
        box = parent.current.getBoundingClientRect();
      if (r.bottom > box.bottom || r.top < box.top) parent.current.scrollTop += r.top - box.top - box.height * 0.6;
    }
  }, [id, view]);
  return parent;
}
