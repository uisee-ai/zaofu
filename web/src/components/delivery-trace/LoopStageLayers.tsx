import { useId, useLayoutEffect, useRef } from "react";
import { Activity, Check, CircleAlert, FileText, Flag, Network, Radar, ScanSearch, SquareTerminal } from "lucide-react";
import type { LoopViewProjection } from "../../api/types";
import { layerWindow } from "./loopReplayModel";

const phases = {
  plan: [FileText, "规划", "Plan"], task_map: [Network, "任务编排", "Task map"],
  impl: [SquareTerminal, "实现", "Implement"], verify: [ScanSearch, "验证", "Verify"],
  discovery: [Radar, "发现", "Discovery"], final: [Flag, "终审", "Final"],
  judge: [ScanSearch, "裁决", "Judge"], ship: [Flag, "发布", "Ship"],
} as const;

export function phase(id: string, zh: boolean) {
  const short = id.split("-").pop() || id;
  const key = short === "implementation" ? "impl" : short === "verification" ? "verify" : short;
  const entry = Object.hasOwn(phases, key) ? phases[key as keyof typeof phases] : null;
  return { Icon: entry?.[0] ?? Activity, label: entry?.[zh ? 1 : 2] ?? id };
}

type Stages = LoopViewProjection["stages"];

function Plate({ stage, active, icon }: { stage: Stages[number]; active: boolean; icon: boolean }) {
  const id = useId();
  const { Icon } = phase(stage.id, false);
  return <span className="lp-plate" data-active={active} data-testid="loop-layer" aria-hidden="true">
    <svg viewBox="0 0 200 56" preserveAspectRatio="none">
      <defs>
        <linearGradient id={id + "face"} x2="1" y2=".65">
          <stop stopColor="var(--plate-light)" />
          <stop offset=".6" stopColor="var(--plate-base)" />
          <stop offset="1" stopColor="var(--plate-light)" />
        </linearGradient>
        <linearGradient id={id + "edge"}>
          <stop stopColor="var(--plate-side)" />
          <stop offset=".48" stopColor="var(--plate-light)" />
          <stop offset=".505" stopColor="var(--plate-side)" />
          <stop offset="1" stopColor="var(--plate-light)" />
        </linearGradient>
        <pattern id={id + "grid"} patternUnits="userSpaceOnUse" width="24" height="6">
          <path d="M0 0 24 6 M0 6 24 0" fill="none" stroke="currentColor" strokeWidth=".55" opacity=".19" />
        </pattern>
        <path id={id + "tile"} d="M5 23.5 95 1Q100 0 105 1L195 23.5Q203 25.5 195 27.5L105 50Q100 51 95 50L5 27.5Q-3 25.5 5 23.5Z"/>
      </defs>
      <path d="M1 25.5 100 47 199 25.5V30Q199 31.5 195 32.5L105 55Q100 56 95 55L5 32.5Q1 31.5 1 30Z"
        fill={`url(#${id}edge)`} stroke="var(--plate-line)" strokeWidth=".8"/>
      <use href={"#" + id + "tile"} fill={`url(#${id}face)`} stroke="var(--plate-line)" strokeWidth=".9"/>
      <use href={"#" + id + "tile"} fill={`url(#${id}grid)`} />
      <path d="M24 32v4m6-2.5v4m6-2.5v4m6-2.5v4m6-2.5v4" stroke="currentColor" opacity=".6" />
    </svg>
    {icon && <Icon size={17} />}
  </span>;
}

function Thumbnail({ stages, current }: { stages: Stages; current?: string }) {
  const { start, visible } = layerWindow(stages, current);
  const clipped = stages.length > visible.length;
  return <div className="lp-thumbnail" aria-hidden="true">
    <div className="lp-stack" style={{ "--layers": visible.length } as React.CSSProperties}>
      {visible.map((s, i) => <span key={s.id} style={{ zIndex: visible.length - i }}>
        <Plate stage={s} active={s.id === current} icon={i === 0} />
      </span>)}
    </div>
    {clipped && <small>{start + 1}–{start + visible.length} / {stages.length}</small>}
  </div>;
}

export function LoopStageLayers({ stages, current, expanded, zh, focus }: {
  stages: Stages;
  current?: string;
  expanded: boolean;
  zh: boolean;
  focus: (id: string) => void;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const activeNode = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const el = viewport.current, active = activeNode.current;
    if (!el || !active) return;
    // Pan only the phase list, never the surrounding dashboard or its dialog.
    const reveal = () => {
      const item = active.getBoundingClientRect(), box = el.getBoundingClientRect();
      if (item.left < box.left || item.right > box.right) el.scrollLeft += item.left - box.left + (item.width - el.clientWidth) / 2;
      if (item.top < box.top || item.bottom > box.bottom) el.scrollTop += item.top - box.top + (item.height - el.clientHeight) / 2;
    };
    const observer = new ResizeObserver(reveal);
    observer.observe(el);
    observer.observe(active);
    return () => observer.disconnect();
  }, [current, expanded, stages.length]);

  return <>
    {!expanded && <Thumbnail stages={stages} current={current}/>}
    <div className="lp-viewport" ref={viewport} data-testid="loop-rail" role="group"
      aria-label={zh ? "运行阶段" : "Run stages"}>
      {stages.map((s, i) => {
        const active = s.id === current;
        const { label } = phase(s.id, zh);
        const date = new Date(s.last_ts);
        const clock = Number.isFinite(date.getTime()) ? date.toISOString().slice(11, 19) : "—";
        const rounds = s.rounds + (zh ? " 轮" : "×");
        return <button key={s.id} ref={active ? activeNode : null} className={`lp-node${s.warn ? " warn" : ""}`}
          data-testid="loop-stage" aria-pressed={active} onClick={() => focus(s.id)}
          title={[s.id, rounds, s.last_status, s.last_ts].filter(Boolean).join(" · ")}>
          {expanded && <span className="lp-guide" style={{ zIndex: stages.length - i }}><Plate stage={s} active={active} icon /></span>}
          <span className="lp-label">
            {expanded && <span className="lp-index">{String(i + 1).padStart(2, "0")}</span>}
            {s.warn ? <CircleAlert size={14}/> : /\.(passed|approved|succeeded|completed)$/.test(s.last_status)
              ? <Check size={14}/> : !expanded && <i/>}
            <strong>{label}</strong>
            {expanded && <>
              <span className="lp-rounds">{rounds}</span>
              {s.last_status && <span className="lp-status">{s.last_status}</span>}
              <span className="lp-stage-time">{clock}</span>
            </>}
          </span>
        </button>;
      })}
    </div>
  </>;
}
