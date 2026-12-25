import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Activity, ArrowUpRight, Check, CircleAlert, Clock3, FileText, Flag, Focus, Maximize2, Minimize2,
  Network, Pause, Play, Radar, ScanSearch, SquareTerminal, StepBack, StepForward, Undo2, Waypoints } from "lucide-react";
import type { LoopViewProjection } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { durationLabel } from "./loopTimelineModel";
import { replayEdges, replayIndex, replayPoints } from "./loopReplayModel";
import "./loopPlayback.css";

const phases = {
  plan: [FileText, "规划", "Plan"], task_map: [Network, "任务编排", "Task map"],
  impl: [SquareTerminal, "实现", "Implement"], verify: [ScanSearch, "验证", "Verify"],
  discovery: [Radar, "发现", "Discovery"], final: [Flag, "终审", "Final"],
  judge: [ScanSearch, "裁决", "Judge"], ship: [Flag, "发布", "Ship"],
} as const;

function phase(id: string, zh: boolean) {
  const short = id.split("-").pop() || id;
  const key = short === "implementation" ? "impl" : short === "verification" ? "verify" : short;
  const entry = Object.hasOwn(phases, key) ? phases[key as keyof typeof phases] : null;
  return { Icon: entry?.[0] ?? Activity, label: entry?.[zh ? 1 : 2] ?? id };
}

// All filaments in a link share the same endpoints. Only the central line
// carries a direction marker, and the return paths have their own track.
function StageLinks({ stages, edges, latched, current }: {
  stages: LoopViewProjection["stages"];
  edges: ReturnType<typeof replayEdges>;
  latched: boolean;
  current?: string;
}) {
  const ribbon = useId();
  const x = (i: number) => 100 + 200 * i;
  return <svg className="lp-wire" data-testid="loop-rail" aria-hidden="true"
    viewBox={`0 ${-edges.length * 34 - 60} ${(stages.length + 1) * 200} ${edges.length * 34 + 120}`}
    preserveAspectRatio="none">
    <defs>
      <g id={ribbon}>
        {Array.from({ length: 17 }, (_, i) => {
          const t = (i - 8) / 8;
          return <path key={i} d={`M0 0 C42 0 59 ${-16 + 44*t} 100 ${7*t}
            S158 ${16 - 32*t} 200 0`} opacity={.31 - .17 * Math.abs(t)} />;
        })}
      </g>
    </defs>
    {stages.map((s, i) => {
      const end = i === stages.length - 1;
      const adjacent = current && (current === s.id || current === stages[i+1]?.id);
      return <g key={s.id} transform={`translate(${x(i)} 0)`}
        className={end && !latched ? "waiting" : end ? "finish" : adjacent ? "near" : ""}>
        {(!end || latched) && <use href={`#${ribbon}`} transform={`scale(1 ${adjacent ? 1.25 : .8})`} />}
        <path className="lp-axis" d="M0 0H200" />
        <path className="lp-tip" d="M97 -3L101 0L97 3" />
        {adjacent && (!end || latched) && <path className="lp-spark" pathLength="100" d="M0 0H200" />}
      </g>;
    })}
    {edges.map(({ from, to, kind }, i) => {
      const y = -60 - i * 34;
      const mid = from === to ? x(from) + 82 : (x(from) + x(to)) / 2;
      return <path key={i} className={`lp-return ${kind}`}
        d={`M${x(from)} 0 C${x(from)} ${y} ${mid} ${y} ${mid} ${y} S${x(to)} ${y} ${x(to)} 0`} />;
    })}
  </svg>;
}

type Props = {
  view: LoopViewProjection;
  jump: (taskId: string, key?: string) => void;
  conditions: () => void;
};

export function LoopPlayback({ view, jump, conditions }: Props) {
  const zh = useUiPreferences().language === "zh-CN";
  const { stages, run, project_id: project } = view;
  const points = useMemo(() => replayPoints(view), [view]);
  const edges = useMemo(() => replayEdges(view), [view]);
  const [position, setPosition] = useState<number | null>(null);
  const [playing, play] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [expanded, expand] = useState(false);
  const [selected, select] = useState("");
  const modal = useRef<HTMLDialogElement>(null);
  const last = points.length - 1;
  const index = Math.min(position ?? last, last);
  const point = points[index];
  const current = selected || point?.stage;
  const recovery = view.scope.kind === "project_recovery";
  const tasks = view.timeline?.tasks ?? view.tasks;
  const failed = points.filter(p => p.warning && p.task);
  const failure = failed[failed.length - 1];
  const attempts = failure ? points.filter(p => p.taskKey === failure.taskKey) : [];
  const elapsed = Date.parse(run.last_ts) - Date.parse(run.first_ts);
  const nav = (page: string, task?: string) => "?" + new URLSearchParams({
    project, page, ...(task ? { obs_q: task } : {}),
  });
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
  useEffect(() => {
    if (expanded) modal.current?.showModal();
  }, [expanded]);

  const viewport = useRef<HTMLDivElement>(null);
  const activeNode = useRef<HTMLButtonElement>(null);
  const count = stages.length + 1;
  const center = (i: number) => (i + .5) * 100 / count;
  const stage = stages.find(s => s.id === current);
  const timestamp = selected ? Date.parse(stage?.last_ts ?? "") : point?.time;
  const selectedStage = stage && (selected || point?.kind === "stage") ? stage.id : "";
  const heading = selectedStage ? phase(selectedStage, zh).label : point?.task || (zh ? "完成条件" : "Condition");
  const title = recovery ? zh ? "项目恢复" : "Project recovery" : zh ? "执行循环" : "Execution loop";
  const clock = Number.isFinite(timestamp) ? new Date(timestamp!).toISOString() : "";
  const status = selected ? stage?.last_status : point?.status;
  const frame = String(index + 1).padStart(String(points.length).length, "0");
  useEffect(() => {
    const el = viewport.current;
    const active = activeNode.current;
    if (!el || !active) return;
    // Only pan the diagram. Scrolling the page would also move the playback controls.
    const reveal = () => {
      const offset = active.getBoundingClientRect().left - el.getBoundingClientRect().left;
      if (offset < 0 || offset + active.offsetWidth > el.clientWidth) {
        el.scrollLeft += offset + (active.offsetWidth - el.clientWidth) / 2;
      }
    };
    const observer = new ResizeObserver(reveal);
    observer.observe(el);
    return () => observer.disconnect();
  }, [current, expanded, count]);

  const panel = <section className="lp-canvas" data-playing={playing}>
    <header>
      <strong><Waypoints size={17} />{zh ? "运行拓扑" : "Run topology"}</strong>
      <span className="lp-legend">{stages.length}{zh ? " 个阶段" : stages.length === 1 ? " stage" : " stages"}</span>
      {edges.length > 0 && <span className="lp-legend return"><Undo2 size={13} />{zh ? "回流" : "Returns"}</span>}
      {expanded && elapsed >= 0 && <span className="lp-total"><Clock3 size={14} />{durationLabel(elapsed)}</span>}
      <button className="lp-expand" aria-label={expanded ? zh ? "退出大图" : "Exit expanded view" : zh ? "展开大图" : "Expand topology"}
        onClick={() => expand(!expanded)}>{expanded ? <Minimize2 size={16}/> : <Maximize2 size={16}/>}</button>
    </header>
    {stages.length > 0 && <div ref={viewport} className="lp-viewport" tabIndex={0}>
      <div className="lp-map" style={{ "--columns": count, "--returns": `${edges.length * 34}px` } as React.CSSProperties}>
        <StageLinks stages={stages} edges={edges} latched={run.latched} current={current} />
        {stages.map((s, i) => {
          const { Icon, label } = phase(s.id, zh);
          const active = s.id === current;
          return <button key={s.id} ref={active ? activeNode : null} className={`lp-node${s.warn ? " warn" : ""}`} data-testid="loop-stage"
            aria-pressed={active} title={[s.id, s.last_status, s.last_ts].filter(Boolean).join(" · ")}
            style={{ left: `${center(i)}%`, width: `${99/count}%` }}
            onClick={() => focus(s.id)}>
            <span><Icon/>{s.warn ? <CircleAlert className="lp-mark" /> :
              /\.(passed|approved|succeeded|completed)$/.test(s.last_status) ? <Check className="lp-mark" /> : null}</span>
            <strong>{label}</strong>
            <small>{s.rounds}{zh ? " 轮" : "×"}{s.last_status && " · " + s.last_status.split(".").pop()}</small>
          </button>;
        })}
        <button type="button" data-testid="loop-close-node" style={{left: `${center(count-1)}%`, width: `${99/count}%`}}
          onClick={() => {expand(false);conditions();}} className={`lp-node ${run.latched ? "closed" : "waiting"}`}>
          <span>{run.latched ? <Check /> : <Flag />}</span>
          <strong>{zh ? "闭环" : "Close"}</strong><small>{run.promise.satisfied} / {run.promise.chain.length}</small>
        </button>
        {edges.map((edge, i) => <button key={i} data-testid="loop-backflow" className="lp-back"
          title={`${edge.from_stage} → ${edge.to_stage} · ${edge.kind}`}
          style={{ left: `${(center(edge.from) + center(edge.to))/2}%`, top: `calc(var(--rail) - ${60 + i*34}px)` }}
          onClick={() => focus(edge.to_stage)}>
          <Undo2 size={13}/>{zh && edge.kind === "rework" ? "返工" : zh && edge.kind === "replan" ? "重排" : edge.kind} × {edge.count}
        </button>)}
      </div>
    </div>}
    <footer>
      <div className="lp-point">
        {point || selected ? <>
          <div className="lp-record">
            {point?.task && !selected
              ? <button onClick={() => { expand(false); jump(point.task!, point.taskKey); }}><Focus size={14}/>{heading}</button>
              : <b>{heading}</b>}
            {selectedStage && selectedStage !== heading && <code>{selectedStage}</code>}
            {status && <code>{status}</code>}
            {!selected && point?.seq != null && <code>#{point.seq}</code>}
            {point?.role && !selected && <span>{point.role}</span>}
          </div>
          {clock && <time dateTime={clock}>{clock.slice(0,10)} <b>{clock.slice(11,19)}</b> UTC</time>}
        </> : <span>{zh ? "暂无带时间戳的记录" : "No timestamped observations"}</span>}
        <a href={nav("traces", selected ? undefined : point?.task)}>{zh ? "查看追踪" : "View traces"} <ArrowUpRight size={13}/></a>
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
    </footer>
  </section>;

  return <div className="lp">
    <div className="lp-header">
      <div><h2>{title}<small className={run.latched ? "closed" : ""}>
        {recovery ? zh ? "空闲" : "Idle" : run.latched ? zh ? "已闭环" : "Closed" : zh ? "未闭环" : "Open"}</small></h2>
        <div className="lp-meta">
          {run.run_id && <code title={run.run_id}>{run.run_id}</code>}
          <span>{run.event_count} {zh ? "个事件" : "events"}</span>
          {elapsed >= 0 && <span>{durationLabel(elapsed)}</span>}
        </div>
      </div>
      <a className="lp-link" href={nav(recovery ? "issues" : "delivery")}>
        {recovery ? zh ? "工作项" : "Work items" : zh ? "全部交付" : "All deliveries"} <ArrowUpRight size={14}/>
      </a>
    </div>
    {recovery || (!stages.length && !points.length) ?
      <div className="lp-rest" data-testid={recovery ? "loop-project-recovery-scope" : "loop-empty"}>
        <Activity size={27}/>
        <strong>{recovery ? zh ? "当前没有业务运行" : "No active delivery run" : zh ? "暂无可回放的记录" : "No observations to replay"}</strong>
        <p>{recovery ? zh ? "下方保留项目恢复与操作记录。" : "Recovery and operator activity remain available below." : view.scope.reason}</p>
        <a className="lp-link" href={nav("traces")}>{zh ? "查看追踪" : "View traces"} <ArrowUpRight size={14}/></a>
      </div> : expanded ?
      <dialog ref={modal} aria-label={title} onClose={() => expand(false)}>{panel}</dialog> : panel}
    {!recovery && <div className="lp-verdict">
      <div>{failure && <button onClick={() => jump(failure.task!, failure.taskKey)}><Focus size={15}/>{failure.task}</button>}
        <b>{failure ? zh ? "最近一次失败" : "Latest failure" : zh ? "最新概况" : "Latest summary"}</b>
        <span>{failure ? failure.status : zh ? "已观测到交付活动" : "Delivery activity observed"}</span>
      </div>
      <div>
        <span>{zh ? "任务" : "Tasks"} <b>{tasks.length}</b></span>
        {view.timeline && <span>{zh ? "失败尝试" : "Failed attempts"} <b>{view.timeline.failed_attempt_count} / {view.timeline.attempt_count}</b></span>}
        <button onClick={conditions}>{zh ? "完成条件" : "Conditions"} {run.promise.satisfied}/{run.promise.chain.length}</button>
        {failure && <a href={nav("traces", failure.task)}>{zh ? "相关追踪" : "Related traces"} <ArrowUpRight size={13}/></a>}
      </div>
      {attempts.length > 1 && <div className="lp-history">
        {attempts.slice(-4).map((p,i) => <button key={i} className={p.warning ? "warn" : ""}
          onClick={() => seek(points.indexOf(p))}>{p.status} · {new Date(p.time).toISOString().slice(11,19)}</button>)}
      </div>}
    </div>}
  </div>;
}
