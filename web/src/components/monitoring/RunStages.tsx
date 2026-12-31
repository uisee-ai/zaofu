import { PagedRows } from "./PagedRows";
import { useEffect, useRef } from "react";
import { ChevronDown, ChevronRight, GitBranch, RotateCcw, Flag } from "lucide-react";
import type { LoopViewProjection, LoopEvidence } from "../../api/types";
import { replayBookmark, replayEdges, replayIdentity, replayPoints, type ReplayPoint } from "../delivery-trace/loopReplayModel";
import { ms, time, useLabels, type Interval } from "./model";
import { EvidenceLink, AttemptLine } from "./LoopReview";

export type Frame = Interval & { point?: ReplayPoint };

export function playback(view: LoopViewProjection, items: Interval[]): Frame[] {
  const markers = replayPoints(view)
    .filter((p) => p.kind !== "attempt")
    .map((p) => ({
      id: replayIdentity(p),
      point: p,
      start: p.time,
      end: p.time,
      task: "",
      role: "",
      seq: p.seq,
      status: p.status,
      failed: p.warning,
    }));
  return [...items, ...markers]
    .filter((a) => Number.isFinite(a.end) || Number.isFinite(a.start))
    .sort(
      (a, b) =>
        (Number.isFinite(a.end) ? a.end : a.start) - (Number.isFinite(b.end) ? b.end : b.start) ||
        (a.seq ?? 0) - (b.seq ?? 0),
    );
}

// The old attempt key used the task-level stage, even if the attempt had a more specific stage.
export function restoreFrame(frames: Frame[], raw: string, task: string | null) {
  const bookmark = replayBookmark(raw);
  const hits = frames.filter((f) => {
    if (f.point) return bookmark === f.id;
    if (task && f.task !== task) return false;
    if (f.seq && raw === "attempt-seq:" + f.seq) return true;
    return raw === attemptBookmark(f);
  });
  return hits.length === 1 ? hits[0] : undefined;
}
export const attemptBookmark = (a: Interval) => JSON.stringify(["attempt", a.task, a.taskStage, a.attempt?.attempt_id]);

type Props = {
  view: LoopViewProjection;
  frames: Frame[];
  current?: Frame;
  select: (f: Frame) => void;
  open: boolean;
  toggle: () => void;
  conditions: () => void;
};
export function StageRail({ view, frames, current, select, open, toggle, conditions }: Props) {
  const l = useLabels(),
    rail = useRef<HTMLDivElement>(null);
  const stages = view.stages;
  const active = current?.point?.stage || current?.attempt?.stage_id || current?.taskStage;
  const edges = replayEdges(view);
  useEffect(() => {
    const row = rail.current;
    const btn = row?.querySelector<HTMLElement>("[aria-pressed=true]");
    if (row && btn) row.scrollLeft = btn.offsetLeft - (row.clientWidth - btn.clientWidth) / 2;
  }, [active, open]);
  const byStage = new Map(frames.filter((f) => f.point?.stage).map((f) => [f.point!.stage, f]));
  if (!stages.length) return null;
  return (
    <section className="mo-stages">
      <div className="mo-stage-head">
        <button aria-expanded={open} onClick={toggle}>
          {open ? <ChevronDown /> : <ChevronRight />}
          <GitBranch />
          {l("运行阶段", "Stages")} · {stages.length}
        </button>
        <small>{open ? l("按首次观测排序", "First observed order") : active}</small>
        <button onClick={conditions}>
          <Flag />
          {view.run.latched ? l("已闭环", "Closed") : l("未闭环", "Open")} · {view.run.promise.satisfied}/
          {view.run.promise.chain.length}
        </button>
      </div>
      {open ? (
        <>
          <div className="mo-rail" ref={rail}>
            {stages.map((stage, i) => {
              const frame = byStage.get(stage.id);
              return (
                <button
                  key={stage.id}
                  data-testid="loop-stage"
                  title={stage.id}
                  disabled={!frame}
                  onClick={() => frame && select(frame)}
                  aria-pressed={active === stage.id}
                  className={stage.warn ? "bad" : ""}
                >
                  <small>{stage.warn ? "!" : String(i + 1).padStart(2, "0")}</small>
                  <strong>{stage.id}</strong>
                  <small>
                    {stage.rounds} {l("轮", "rounds")} · {time(ms(stage.last_ts), false, true)}
                  </small>
                </button>
              );
            })}
          </div>
          {edges.length ? (
            <div className="mo-edges">
              {edges.map((e, n) => {
                const target = byStage.get(e.to_stage);
                return (
                  <button key={n} data-testid="loop-backflow" onClick={() => target && select(target)} disabled={!target}>
                    <RotateCcw />
                    {e.from_stage} → {e.to_stage} · {e.kind} ×{e.count}
                  </button>
                );
              })}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

export function markerEvent(point: ReplayPoint, view: LoopViewProjection, evidence: LoopEvidence) {
  return point.kind === "stage"
    ? view.stages.find((s) => s.id === point.stage)?.observation
    : point.seq
      ? evidence.refs[point.seq]
      : undefined;
}
export function MarkerDetails({
  view,
  evidence,
  items,
  point,
  params,
  select,
  conditions,
}: {
  view: LoopViewProjection;
  evidence: LoopEvidence;
  items: Interval[];
  point: ReplayPoint;
  params: URLSearchParams;
  select: (i: Interval) => void;
  conditions: () => void;
}) {
  const l = useLabels();
  const stage = view.stages.find((s) => s.id === point.stage);
  const related = stage ? items.filter((i) => (i.attempt?.stage_id || i.taskStage) === stage.id) : [];
  return (
    <div className="mo-inside">
      <h3>{stage?.id || point.status}</h3>
      <p>
        {l("最后观测", "Last observed")} · {time(point.time, true)}
      </p>
      {stage ? (
        <p>
          {stage.rounds} {l("轮", "rounds")} · {stage.last_status || l("状态未知", "Status unknown")}
        </p>
      ) : null}
      <EvidenceLink params={params} item={markerEvent(point, view, evidence)} />
      {stage ? (
        <>
          <h5>
            {l("明确关联的尝试", "Confirmed attempts")} · {related.length}
          </h5>
          {!related.length ? (
            <p>
              {l(
                "未记录明确的阶段归属，时间游标仅表示最后观测时刻。",
                "No explicit assignment. The cursor marks only the last observation.",
              )}
            </p>
          ) : null}
          <PagedRows items={related} render={(a) => <AttemptLine key={a.id} item={a} choose={select} />} />
        </>
      ) : (
        <button className="mo-link" onClick={conditions}>
          {l("查看完成条件", "View conditions")}
          <ChevronRight />
        </button>
      )}
    </div>
  );
}
