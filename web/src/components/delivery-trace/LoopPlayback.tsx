import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Activity, ArrowUpRight, Check, Clock3, Focus, Maximize2, Minimize2, Pause, Play, StepBack, StepForward, Undo2 } from "lucide-react";
import { LoopStageLayers, phase } from "./LoopStageLayers";
import type { LoopViewProjection } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { durationLabel } from "./loopTimelineModel";
import { loopClock } from "./loopClock";
import { traceFromLoop } from "../../lib/monitoringLinks";
import { replayEdges, replayIdentity, replayIndex, replayPoints, savedFrameIndex } from "./loopReplayModel";
import "./loopPlayback.css";

type Props = {
  view: LoopViewProjection;
  jump: (taskId: string, key?: string) => void;
  conditions: () => void;
  onCursor: (time?: number) => void;
};

export function LoopPlayback({ view, jump, conditions, onCursor }: Props) {
  const { language, preferences } = useUiPreferences();
  const zh = language === "zh-CN";
  const local = useMemo(() => loopClock(preferences), [preferences]);
  const { stages, run, project_id: project } = view;
  const points = useMemo(() => replayPoints(view), [view]);
  const edges = useMemo(() => replayEdges(view), [view]);
  const origin = new URLSearchParams(typeof window === "undefined" ? "" : window.location.search);
  const [position, setPosition] = useState<number | null>(() => {
    const saved = origin.get("replay");
    if (!saved || !run.run_id || origin.get("expected_run") !== run.run_id) return null;
    if (saved.startsWith("attempt-seq:")) {
      const index = points.findIndex(p => p.kind === "attempt" && p.task === origin.get("task") && p.seq === Number(saved.slice(12)));
      return index >= 0 ? index : null;
    }
    return savedFrameIndex(points, saved);
  });
  const [playing, play] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [reservedHeight, setReservedHeight] = useState(0);
  const expanded = reservedHeight > 0;
  const slot = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const close = () => setReservedHeight(0);
  const [selected, select] = useState("");
  const modal = useRef<HTMLDialogElement>(null);
  const last = points.length - 1;
  const index = Math.min(position ?? last, last);
  const point = points[index];
  const current = selected || point?.stage;
  const recovery = view.scope.kind === "project_recovery";
  const failed = points.filter(p => p.warning && p.task);
  const failure = failed[failed.length - 1];
  const attempts = failure ? points.filter(p => p.taskKey === failure.taskKey) : [];
  const elapsed = Date.parse(run.last_ts) - Date.parse(run.first_ts);
  const taskFilter = selected ? undefined : point?.task;
  const traceLabel = taskFilter ? zh ? "任务追踪" : "Task traces" : zh ? "项目追踪" : "Project traces";
  const traces = (task?: string, frame = point) =>
    traceFromLoop(project, run.run_id, origin, task, selected && frame === point ? "" : replayIdentity(frame));
  const seek = (n: number) => {
    play(false);
    select("");
    setPosition(n === last ? null : n);
  };
  const focus = (id: string) => {
    const n = replayIndex(points, id);
    if (n >= 0) seek(n);
    else { play(false); select(id); }
  };
  useEffect(() => {
    if (!playing) return;
    if (index >= last) { play(false); setPosition(null); return; }
    const timer = window.setTimeout(() => setPosition(index + 1), 1700 / speed);
    return () => window.clearTimeout(timer);
  }, [index, last, playing, speed]);
  useLayoutEffect(() => {
    if (!expanded) return;
    modal.current?.showModal();
    toggle.current?.focus({ preventScroll: true });
    return () => {
      // The compact trigger is remounted when the dialog closes.
      requestAnimationFrame(() => toggle.current?.focus({ preventScroll: true }));
    };
  }, [expanded]);

  const stage = stages.find(s => s.id === current);
  const timestamp = selected ? Date.parse(stage?.last_ts ?? "") : point?.time;
  const selectedStage = stage && (selected || point?.kind === "stage") ? stage.id : "";
  const heading = selectedStage ? phase(selectedStage, zh).label : point?.task || (zh ? "完成条件" : "Condition");
  const title = recovery ? zh ? "项目恢复" : "Project recovery" : zh ? "执行循环" : "Execution loop";
  const clock = Number.isFinite(timestamp) ? new Date(timestamp!).toISOString() : "";
  useEffect(() => {
    onCursor(Number.isFinite(timestamp) ? timestamp : undefined);
  }, [timestamp, onCursor]);
  const status = selected ? stage?.last_status : point?.status;
  const frame = String(index + 1).padStart(String(points.length).length, "0");
  const closure = (inDialog: boolean) => <button type="button" data-testid={inDialog === expanded ? "loop-close-node" : undefined}
    className={`lp-closure${run.latched ? " closed" : ""}`}
    title={zh ? "查看完成条件" : "View completion conditions"}
    onClick={() => { close(); conditions(); }}>
    {run.latched && <Check size={13}/>}
    {run.latched ? zh ? "已闭环" : "Closed" : zh ? "未闭环" : "Open"} {run.promise.satisfied}/{run.promise.chain.length}
  </button>;
  const panel = <section className="lp-canvas" aria-label={zh ? "运行拓扑" : "Run topology"}>
    {expanded && <header>
      <strong>{zh ? "运行拓扑" : "Run topology"}</strong>
      <span>{stages.length}{zh ? " 个阶段" : stages.length === 1 ? " stage" : " stages"}</span>
      {closure(true)}
      {elapsed >= 0 && <span className="lp-total"><Clock3 size={14} />{durationLabel(elapsed)}</span>}
    </header>}
    <div className={`lp-body${!stages.length ? " no-stages" : ""}`}>
      {stages.length > 0 && <LoopStageLayers stages={stages} current={current} expanded={expanded} zh={zh} focus={focus} formatTime={local.reading} />}
      <div className="lp-point">
        {point || selected ? <>
          <div className="lp-record" title={[heading, selectedStage, status, !selected && point?.role, !selected && point?.seq].filter(Boolean).join(" · ")}>
            {point?.task && !selected
              ? <button onClick={() => { close(); jump(point.task!, point.taskKey); }}><Focus size={14}/><span>{heading}</span></button>
              : <b>{heading}</b>}
            {selectedStage && selectedStage !== heading && <code>{selectedStage}</code>}
            {status && <code className={selectedStage || point?.task ? "lp-extra" : undefined}>{status}</code>}
            {!selected && point?.seq != null && <code className="lp-seq">#{point.seq}</code>}
            {point?.role && !selected && <span className="lp-extra">{point.role}</span>}
          </div>
          {clock && <time dateTime={clock} title={clock}><span>{local.day(timestamp!)} </span>{local.full(timestamp!)} <span>{local.zone}</span></time>}
        </> : <span>{zh ? "暂无带时间戳的记录" : "No timestamped observations"}</span>}
        <a href={traces(taskFilter)} aria-label={traceLabel} title={traceLabel}>
          <span>{traceLabel}</span><ArrowUpRight size={15}/></a>
        <button ref={toggle} className="lp-expand" aria-expanded={expanded}
          aria-label={expanded ? zh ? "退出大图" : "Exit expanded view" : zh ? "展开大图" : "Expand topology"}
          onClick={() => expanded ? close() : setReservedHeight(slot.current!.getBoundingClientRect().height)}>
          {expanded ? <Minimize2 size={15}/> : <Maximize2 size={15}/>}
          <span>{expanded ? zh ? "收起" : "Collapse" : zh ? "展开" : "Expand"}</span>
        </button>
      </div>
      {last >= 1 && <div className="lp-controls">
        <button disabled={index <= 0} aria-label={zh ? "上一步" : "Previous step"} onClick={() => seek(index-1)}><StepBack size={16}/></button>
        <button className="lp-play" aria-label={playing ? zh ? "暂停回放" : "Pause replay" : zh ? "回放运行" : "Play replay"}
          onClick={() => { if (index === last) seek(0); select(""); play(!playing); }}>
          {playing ? <Pause size={15} fill="currentColor"/> : <Play size={15} fill="currentColor"/>}
        </button>
        <button disabled={index >= last} aria-label={zh ? "下一步" : "Next step"} onClick={() => seek(index+1)}><StepForward size={16}/></button>
        <div className="lp-range" style={{"--played": `${index*100/last}%`} as React.CSSProperties}>
          <input type="range" min={0} max={last} value={index} aria-label={zh ? "观测记录" : "Observation"}
            aria-valuetext={`${index+1} / ${points.length}`} onChange={e => seek(Number(e.target.value))}/>
          {last <= 48 && <div className="lp-ticks" aria-hidden="true">
            {points.map((p,i) => <i key={i} className={p.warning ? "warn" : i <= index ? "played" : ""}
              style={{ left: `${i*100/last}%` }} />)}
          </div>}
        </div>
        <span><b>{frame}</b> / {points.length}</span>
        <button aria-label={zh ? "切换回放速度" : "Change replay speed"} onClick={() => setSpeed(speed === 2 ? .5 : speed*2)}>{speed}×</button>
      </div>}
    </div>
    {edges.length > 0 && <div className="lp-returns">
      {edges.map(edge => <button key={JSON.stringify([edge.from, edge.to, edge.kind])} data-testid="loop-backflow"
        title={`${edge.from_stage} → ${edge.to_stage} · ${edge.kind}`} onClick={() => focus(edge.to_stage)}>
        <Undo2 size={13}/>{phase(edge.from_stage, zh).label} → {phase(edge.to_stage, zh).label}
        <b>{zh && edge.kind === "rework" ? "返工" : zh && edge.kind === "replan" ? "重排" : edge.kind} × {edge.count}</b>
      </button>)}
    </div>}
  </section>;

  return <div className="lp">
    <div className="lp-header">
      <div><h2>{title}{recovery ? <small>{zh ? "空闲" : "Idle"}</small> : closure(false)}</h2>
        <div className="lp-meta">
          {run.run_id && <code title={run.run_id}>{run.run_id}</code>}
          <span>{run.event_count} {zh ? "个事件" : "events"}</span>
          {elapsed >= 0 && <span>{durationLabel(elapsed)}</span>}
          {!recovery && view.timeline && <span>
            {zh ? "失败尝试" : "Failed attempts"} {view.timeline.failed_attempt_count} / {view.timeline.attempt_count}
          </span>}
        </div>
      </div>
      <a className="lp-link" href={"?" + new URLSearchParams({ project, page: recovery ? "issues" : "workflows" })}>
        {recovery ? zh ? "工作项" : "Work items" : zh ? "全部工作流" : "Workflows"} <ArrowUpRight size={14}/>
      </a>
    </div>
    {recovery || (!stages.length && !points.length) ?
      <div className="lp-rest" data-testid={recovery ? "loop-project-recovery-scope" : "loop-empty"}>
        <Activity size={27}/>
        <strong>{recovery ? zh ? "当前没有业务运行" : "No active delivery run" : zh ? "暂无可回放的记录" : "No observations to replay"}</strong>
        <p>{recovery ? zh ? "下方保留项目恢复与操作记录。" : "Recovery and operator activity remain available below." : view.scope.reason}</p>
        <a className="lp-link" href={traces()}>{zh ? "查看追踪" : "View traces"} <ArrowUpRight size={14}/></a>
      </div> : <div className="lp-slot" ref={slot} style={{ height: reservedHeight || undefined }}>
        {expanded ? <dialog ref={modal} aria-label={title} onClose={close}
          onClick={e => { if (e.target === e.currentTarget) close(); }}>{panel}</dialog> : panel}
      </div>}
    {!recovery && failure && <div className="lp-verdict">
      <div>
        <button aria-label={zh ? `定位失败任务 ${failure.task}` : `Locate failed task ${failure.task}`}
          onClick={() => jump(failure.task!, failure.taskKey)}><Focus size={15}/>{failure.task}</button>
        <button className="lp-failed-point" title={failure.status} onClick={() => seek(points.indexOf(failure))}>
          <b>{zh ? "最近一次失败" : "Latest failure"}</b>
          <time>{local.full(failure.time)}</time>
        </button>
      </div>
      {attempts.length > 1 && <button className="lp-show-history" aria-expanded={showHistory}
        onClick={() => setShowHistory(!showHistory)}>
        {showHistory ? zh ? "收起记录" : "Hide history" : zh ? "最近尝试" : "Recent attempts"}
      </button>}
      <a href={traces(failure.task, failure)}>{zh ? "相关追踪" : "Related traces"} <ArrowUpRight size={13}/></a>
      {showHistory && attempts.length > 1 && <div className="lp-history">
        {attempts.slice(-4).map((p,i) => <button key={i} className={p.warning ? "warn" : ""}
          onClick={() => seek(points.indexOf(p))}>{p.status} · {local.full(p.time)}</button>)}
      </div>}
    </div>}
  </div>;
}
