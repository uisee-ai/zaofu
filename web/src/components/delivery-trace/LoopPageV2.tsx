import { RetryRead, WorkspaceState } from "../workspace/WorkspaceState";
// Loop page v2 — timeline + business-loop cards over loop-view.v1.
// Design lineage: doc130 (stage-loop contract), doc131 §3.3/§8 (promise,
// spine), 2026-07 five-run dry-run (mock v12 + gen3 reference prototypes).
// Canonical Loop product view. Legacy BehaviorLoopPage was retired by design 150.
import { formatDateTime } from "../../lib/uiPreferences";
import { workflowReturn } from "../../lib/monitoringLinks";
import { useEffect, useRef, useState } from "react";

import type { LoopViewLoop, RecentEvent } from "../../api/types";
import type { LiveState } from "../../app/sharedTypes";
import "../../styles/20-loop-v2.css";
import { ArrowLeft, ChartNoAxesColumn, GitFork, Radio, SquareCheckBig } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { LoopStudio } from "../monitoring/LoopStudio";
import { LoopPlayback } from "./LoopPlayback";
import { LoopTimeline } from "./LoopTimeline";
import { timelineTaskKey } from "./loopTimelineModel";
import { useLoopViewResource } from "./useLoopViewResource";

const TONE = {
  ok: "var(--ok)",
  warn: "var(--warn)",
  err: "var(--err)",
  muted: "var(--muted-foreground, #667)",
  faint: "var(--text-tertiary, #889)",
  line: "var(--line)",
  accent: "var(--brand, #4477dd)",
};

interface Props {
  liveEvents?: RecentEvent[];
  liveState?: LiveState;
  projectId?: string;
  onOpenTrace?: (traceId: string) => void;
}


// ---------- loop card chain SVG ----------

function LoopChainSvg({ loop }: { loop: LoopViewLoop }) {
  const NW = 104, NH = 38, GAP = 52, M = 12;
  const n = loop.shape.length;
  const w = M * 2 + n * NW + (n - 1) * GAP;
  const arcTone = loop.arc.state === "flow" ? TONE.ok : loop.arc.state === "active" ? TONE.warn : TONE.faint;
  const fromIdx = loop.shape.indexOf(loop.closure_edge[0]);
  const toIdx = loop.shape.indexOf(loop.closure_edge[1]);
  const xs = loop.shape.map((_, i) => M + i * (NW + GAP));
  const nodeStats = loop.node_stats ?? {};
  const subFor = (node: string) => {
    const stats = Object.entries(nodeStats[node] ?? {});
    return stats.length ? `${stats[0][0]} ${stats[0][1]}` : "";
  };
  return (
    <svg viewBox={`0 0 ${w} 132`} style={{ width: "100%", maxWidth: w, display: "block" }} aria-hidden="true">
      {loop.shape.map((node, i) => (
        <g key={node}>
          <rect x={xs[i]} y={22} width={NW} height={NH} rx={9}
            fill="var(--panel-2, var(--surface))" stroke={TONE.line} />
          <text x={xs[i] + NW / 2} y={40} textAnchor="middle" fill="var(--text)"
            fontSize={11.5} fontWeight={600}>{node}</text>
          {subFor(node) ? (
            <text x={xs[i] + NW / 2} y={53} textAnchor="middle" fill={TONE.muted}
              fontSize={9} fontFamily="var(--font-mono, monospace)">
              {subFor(node)}
            </text>
          ) : null}
          {i < n - 1 ? (
            <line x1={xs[i] + NW + 2} y1={22 + NH / 2} x2={xs[i + 1] - 3} y2={22 + NH / 2}
              stroke={TONE.faint} strokeWidth={1.4} />
          ) : null}
        </g>
      ))}
      {fromIdx >= 0 && toIdx >= 0 ? (
        <>
          <path
            d={`M ${xs[fromIdx] + NW / 2} ${22 + NH + 2} Q ${(xs[fromIdx] + xs[toIdx] + NW) / 2} 120 ${xs[toIdx] + NW / 2} ${22 + NH + 4}`}
            fill="none" stroke={arcTone} strokeWidth={1.8}
            strokeDasharray={loop.arc.state === "broken" ? "5 5" : undefined} />
          <text x={(xs[fromIdx] + xs[toIdx] + NW) / 2} y={112} textAnchor="middle"
            fill={arcTone} fontSize={10} fontFamily="var(--font-mono, monospace)">
            {loop.arc.label}
          </text>
        </>
      ) : null}
    </svg>
  );
}

function LoopChain({ loop }: { loop: LoopViewLoop }) {
  const NW = 104, GAP = 52, M = 12;
  const n = loop.shape.length;
  const w = M * 2 + n * NW + (n - 1) * GAP;
  const nodeStats = loop.node_stats ?? {};
  return (
    <div style={{ position: "relative", maxWidth: w }}>
      <LoopChainSvg loop={loop} />
      {loop.shape.map((node, i) => {
        const stats = Object.entries(nodeStats[node] ?? {});
        return (
          <span key={node} className="loopv2-node" data-testid={`loop-node-${node}`} style={{
            position: "absolute", left: `${((M + i * (NW + GAP)) / w) * 100}%`,
            width: `${(NW / w) * 100}%`, top: 0, height: 62, cursor: "default",
          }}>
            {stats.length ? (
              <span className="loopv2-nodecard" data-testid={`loop-node-hover-${node}`} style={{
                display: "none", position: "absolute", top: 64, left: "50%",
                transform: "translateX(-50%)", minWidth: 150, zIndex: 30,
                background: "var(--panel)", border: `1px solid ${TONE.line}`, borderRadius: 8,
                padding: "8px 10px", boxShadow: "0 10px 24px rgba(0,0,0,.16)",
                fontSize: 11.5, textAlign: "left", whiteSpace: "nowrap",
              }}>
                <b>{node}</b>
                {stats.map(([k, v]) => (
                  <span key={k} style={{ display: "flex", justifyContent: "space-between", gap: 12, color: TONE.muted, marginTop: 2 }}>
                    <span>{k}</span>
                    <span style={{ color: "var(--text)", fontFamily: "var(--font-mono, monospace)" }}>{v}</span>
                  </span>
                ))}
                <span style={{ display: "block", color: TONE.faint, fontSize: 10, marginTop: 4 }}>loop-view projection</span>
              </span>
            ) : null}
          </span>
        );
      })}
      <style>{`.loopv2-node:hover .loopv2-nodecard{display:block !important}`}</style>
    </div>
  );
}

// ---------- page ----------

const HEALTH_TONE: Record<string, string> = {
  closed: TONE.ok, converging: TONE.ok, diverging: TONE.warn, broken: TONE.err,
  idle: TONE.muted,
};

function LoopPending({ zh, project }: { zh: boolean; project?: string }) {
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    const start = Date.now();
    const id = window.setInterval(() => setElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [project]);
  return (
    <WorkspaceState busy motif="timeline" title={zh ? "正在读取循环时间线" : "Loading loop timeline"}>
      <p>{zh ? "正在汇总任务和事件证据，完成后自动显示。" : "Gathering task and event evidence. The timeline will appear automatically."}</p>
      <div className="loop-wait" aria-hidden="true">
        <span className="loop-wait-track" />
        <span>{elapsed}{zh ? " 秒" : " s"}</span>
      </div>
      {project && <p className="state-reference">{project}</p>}
    </WorkspaceState>
  );
}

export function LoopPageV2({ liveEvents = [], liveState = "live", projectId }: Props) {
  const { failed, retry, view } = useLoopViewResource({ liveEvents, liveState, projectId });
  const zh = useUiPreferences().language === "zh-CN";
  const [section, setSection] = useState("timeline");
  const [openLoop, setOpenLoop] = useState<string>("");
  const [openTask, setOpenTask] = useState<string | null>(null);
  const focusedLink = useRef("");
  const params = new URLSearchParams(window.location.search);
  const expectedRun = params.get("expected_run") || "";
  const linkedRequest = params.get("request") || "";
  const linkedTask = params.get("task") || "";
  const [cursor, setCursor] = useState<number | undefined>();
  const wrongRun = Boolean(expectedRun && view && view.run.run_id !== expectedRun);

  const jumpToTask = (taskId: string, identity?: string) => {
    const tasks = view?.timeline?.tasks ?? view?.tasks ?? [];
    const index = tasks.findIndex((task) => task.id === taskId && (!identity || timelineTaskKey(task) === identity));
    if (index < 0) return;
    const key = timelineTaskKey(tasks[index]);
    setSection("timeline");
    setOpenTask(key);
    requestAnimationFrame(() => document.getElementById(`loop-row-${encodeURIComponent(key)}`)?.scrollIntoView({ block: "center", inline: "start", behavior: "instant" }));
  };
  useEffect(() => {
    setSection("timeline");
    setOpenTask(null);
    setOpenLoop("");
    focusedLink.current = "";
  }, [projectId, view?.run.run_id, view?.run.first_ts]);
  useEffect(() => {
    if (!view || wrongRun || !linkedTask) return;
    const scope = `${projectId}:${view.run.run_id}:${linkedTask}`;
    if (focusedLink.current === scope) return;
    const matches = (view.timeline?.tasks ?? view.tasks).filter(item => item.id === linkedTask);
    const task = matches.length === 1 ? matches[0] : undefined;
    if (task) { setSection("timeline"); focusedLink.current = scope; setOpenTask(timelineTaskKey(task)); }
  }, [view, wrongRun, linkedTask, projectId]);

  useEffect(() => {
    // archived run defaults to post-mortem: all cards expanded is too loud;
    // open the worst loop instead
    if (!view) return;
    const worst = Object.values(view.loops)
      .sort((a, b) => (a.arc.state === "broken" ? -1 : 1) - (b.arc.state === "broken" ? -1 : 1))[0];
    if (view.run.latched && worst) setOpenLoop(worst.id);
  }, [view]);

  const current = view && (!projectId || view.project_id === projectId);
  const warning = failed && (
    <WorkspaceState motif="unavailable" inset={!!current}
      title={current
        ? zh ? "刷新失败，当前显示上次读取的循环。" : "Refresh failed. Showing the last available loop view."
        : zh ? "暂时无法读取循环。" : "Loop data is temporarily unavailable."}
      action={<RetryRead label={zh ? "重试" : "Retry"} onClick={retry} />} />
  );
  if (!view || !current) {
    return <div className="loop-v2-page loop-v2-state">{warning || <LoopPending zh={zh} project={projectId} />}</div>;
  }

  if (!wrongRun && view.timeline?.evidence && view.run.run_id) {
    return <>{warning}<LoopStudio key={view.project_id + ":" + view.run.run_id} view={view} timeline={view.timeline}
      evidence={view.timeline.evidence} run={view.run.run_id} /></>;
  }
  const { run, loops, faults, companions } = view;
  const sections = [
    ["timeline", zh ? "任务时间线" : "Timeline", (view.timeline?.tasks ?? view.tasks).length, ChartNoAxesColumn],
    ["conditions", zh ? "完成条件" : "Conditions", `${run.promise.satisfied}/${run.promise.chain.length}`, SquareCheckBig],
    ["families", zh ? "业务循环" : "Business loops", Object.keys(loops).length, GitFork],
    ["subscribers", zh ? "订阅链" : "Subscribers", view.subscriber_chains?.length ?? 0, Radio],
  ] as const;

  const card: React.CSSProperties = {
    background: "var(--panel)", border: `1px solid ${TONE.line}`, borderRadius: 10,
    padding: "14px 16px", marginBottom: 16,
  };
  const h3: React.CSSProperties = {
    margin: 0, fontSize: "var(--text-13-5)", fontWeight: 600, letterSpacing: 0,
    color: "var(--text)",
  };
  const chip: React.CSSProperties = {
    display: "inline-flex", gap: 6, alignItems: "center", padding: "3px 10px",
    borderRadius: 999, border: `1px solid ${TONE.line}`, fontSize: 12,
    background: "var(--panel)", color: "var(--text)", cursor: "default",
  };

  return (
    <div
      className="loop-v2-page"
      data-live-event-count={liveEvents.length}
      data-live-event-type={liveEvents[0]?.type ?? ""}
      data-testid="loop-page-v2"
    >
      {warning}
      {(linkedRequest || wrongRun) && <div className="loop-context" role={wrongRun ? "alert" : undefined}>
        {linkedRequest && <a href={workflowReturn(projectId || view.project_id, params)}>
          <ArrowLeft size={14}/>{zh ? "返回工作流" : "Back to workflow"}
        </a>}
        <span>{wrongRun
          ? zh ? `运行不一致。请求的运行 ${expectedRun} 已不在当前循环中。` : `Run mismatch. The requested run ${expectedRun} is not the current loop.`
          : [linkedRequest, linkedTask].filter(Boolean).join(" · ")}</span>
        {wrongRun && <a href={"?" + new URLSearchParams({ page: "behavior-loop", project: view.project_id })}>
          {zh ? "查看当前循环" : "Open current loop"} ↗
        </a>}
      </div>}
      {!wrongRun && <>
      <LoopPlayback key={JSON.stringify([projectId, run.run_id, run.first_ts])} view={view}
        jump={jumpToTask} onCursor={setCursor} conditions={() => setSection("conditions")} />
      <nav className="lp-tabs" aria-label={zh ? "循环详情" : "Loop details"}>
        {sections.map(([id, label, count, Icon]) => (
          <button type="button" key={id} aria-pressed={section === id} onClick={() => setSection(id)}>
            <Icon size={15}/>{label}<small>{count}</small>
          </button>
        ))}
      </nav>
      <div hidden={section !== "conditions"} className="lp-conditions" data-testid="loop-promise">
        <strong>{zh ? "完成条件" : "Completion promise"} · {run.promise.source}</strong>
        {run.promise.chain.map((item, i) => (
          <div key={i} className={item.satisfied ? "closed" : ""}>
            <b>{item.satisfied ? "✓" : "○"}</b>
            <code>{item.event}</code>
            <span>{item.seq !== undefined ? "#" + item.seq : item.satisfied ? (zh ? "满足" : "Met") : (zh ? "待满足" : "Pending")}</span>
            {item.ts && <time dateTime={item.ts} title={item.ts}>{formatDateTime(item.ts)}</time>}
          </div>
        ))}
      </div>
      <div hidden={section !== "families"}>
      <div style={card}>
        <div style={h3}>{zh ? "业务循环" : "Business loops"}
          <span style={{ textTransform: "none", letterSpacing: 0, color: TONE.faint }}>
            {" "}· {zh ? "选择循环查看详情" : "Select a loop for details"}
          </span>
        </div>
        {view.timeline && <p className="muted">{zh ? "业务循环包含 Fanout 成员，时间线只统计可识别的任务尝试，两者口径不同。" : "Business loops include fanout members. The timeline counts identifiable task attempts."}</p>}
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
          {Object.values(loops).map((loop) => (
            <span key={loop.id} className="loopv2-bchip" style={{ position: "relative" }}>
              <button type="button" data-testid={`loop-chip-${loop.id}`} aria-expanded={openLoop === loop.id}
                onClick={() => setOpenLoop(openLoop === loop.id ? "" : loop.id)}
                style={{
                  ...chip, cursor: "pointer",
                  borderColor: openLoop === loop.id ? TONE.accent
                    : loop.arc.state === "broken" ? "color-mix(in oklab, var(--err) 50%, transparent)"
                    : loop.health === "diverging" ? "color-mix(in oklab, var(--warn) 55%, transparent)"
                    : TONE.line,
                }}>
                {loop.label}
                <span style={{ fontSize: 10.5, fontFamily: "var(--font-mono, monospace)", color: HEALTH_TONE[loop.health] || TONE.muted }}>
                  {loop.arc.state === "broken" ? "broken" : loop.health}
                </span>
              </button>
              <span className="loopv2-bcard" data-testid={`loop-hover-${loop.id}`} style={{
                display: "none", position: "absolute", top: "calc(100% + 6px)", left: 0,
                width: 250, zIndex: 30, background: "var(--panel)",
                border: `1px solid ${TONE.line}`, borderRadius: 8, padding: "9px 11px",
                boxShadow: "0 10px 24px rgba(0,0,0,.16)", fontSize: 11.5, textAlign: "left",
              }}>
                <span style={{ display: "flex", justifyContent: "space-between" }}>
                  <b>{loop.label}</b>
                  <span style={{ color: HEALTH_TONE[loop.health] || TONE.muted, fontFamily: "var(--font-mono, monospace)", fontSize: 10.5 }}>
                    {loop.health}
                  </span>
                </span>
                <span style={{ display: "block", color: loop.arc.state === "broken" ? TONE.err : loop.arc.state === "active" ? TONE.warn : TONE.ok, fontFamily: "var(--font-mono, monospace)", fontSize: 10.5, marginTop: 3 }}>
                  arc {loop.arc.state} · {loop.arc.label}
                </span>
                {Object.entries(loop.counts).slice(0, 4).map(([k, v]) => (
                  <span key={k} style={{ display: "flex", justifyContent: "space-between", color: TONE.muted, marginTop: 2 }}>
                    <span>{k}</span><span style={{ color: "var(--text)", fontFamily: "var(--font-mono, monospace)" }}>{v}</span>
                  </span>
                ))}
                {loop.acct ? (
                  <span style={{ display: "flex", justifyContent: "space-between", color: TONE.muted, marginTop: 2 }}>
                    <span>open/recovered/exhausted</span>
                    <span style={{ color: "var(--text)", fontFamily: "var(--font-mono, monospace)" }}>
                      {loop.acct.open}/{loop.acct.recovered}/{loop.acct.exhausted}
                    </span>
                  </span>
                ) : null}
                <span style={{ display: "block", color: TONE.faint, fontSize: 10, marginTop: 5 }}>
                  summary of loop-view projection · click chip → full card
                </span>
              </span>
            </span>
          ))}
          <style>{`.loopv2-bchip:hover button[aria-expanded="false"] + .loopv2-bcard{display:block !important;pointer-events:none}`}</style>
          {faults.map((f) => (
            <button key={f.kind} type="button" data-testid="fault-chip"
              onClick={() => loops[f.owner_loop] && setOpenLoop(f.owner_loop)}
              title={`owner loop: ${f.owner_loop} — click to open its card`}
              style={{
                ...chip, cursor: loops[f.owner_loop] ? "pointer" : "default", borderStyle: "dashed",
                color: f.kind === "human.escalate" || f.kind === "runtime.watcher.lag_warning" ? TONE.warn : TONE.err,
              }}>
              {f.kind.split(".").slice(-1)[0]} {f.count}
            </button>
          ))}
        </div>
        {openLoop && loops[openLoop] ? (
          <div style={{ marginTop: 12, borderTop: `1px dashed ${TONE.line}`, paddingTop: 12 }}
            data-testid={`loop-card-${openLoop}`}>
            <LoopChain loop={loops[openLoop]} />
            <div style={{ display: "flex", gap: 18, flexWrap: "wrap", fontSize: 11.5, color: TONE.muted, marginTop: 4 }}>
              {Object.entries(loops[openLoop].counts).map(([k, v]) => (
                <span key={k}>{k}: <b style={{ color: "var(--text)" }}>{v}</b></span>
              ))}
              {(loops[openLoop].members ?? []).length ? (
                <span style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                  members:
                  {(loops[openLoop].members ?? []).map((m) => (
                    <button key={m.id} type="button" data-testid="loop-member"
                      onClick={() => jumpToTask(m.id)}
                      disabled={!(view.timeline?.tasks ?? view.tasks).some(task => task.id === m.id)}
                      title={(view.timeline?.tasks ?? view.tasks).some(task => task.id === m.id) ? "click → jump to its timeline row" : "时间线中未观测到此成员"}
                      style={{
                        font: "inherit", fontSize: 11, padding: "1px 8px", borderRadius: 999,
                        border: `1px solid ${TONE.line}`, background: "var(--panel)",
                        color: "var(--text)", cursor: "pointer",
                      }}>
                      {m.id} <span style={{ color: TONE.muted, fontFamily: "var(--font-mono, monospace)" }}>{m.note}</span>
                    </button>
                  ))}
                </span>
              ) : null}
              {loops[openLoop].acct ? (
                <span>open/recovered/exhausted:{" "}
                  <b style={{ color: "var(--text)" }}>
                    {loops[openLoop].acct!.open} / {loops[openLoop].acct!.recovered} / {loops[openLoop].acct!.exhausted}
                  </b>
                </span>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>

      </div>
      <div hidden={section !== "timeline"}>
        <LoopTimeline key={`${projectId}:${run.run_id ?? run.first_ts}`} view={view} cursor={cursor} openTask={openTask} onOpenTask={setOpenTask} />
      </div>
      <div hidden={section !== "subscribers"} className="lp-subs" data-testid="loop-subscriber">
        <strong>{zh ? "事件 → 订阅者 → 结果" : "Event → Subscriber → Result"}</strong>
        {!(view.subscriber_chains ?? []).length && <p>{zh ? "没有记录订阅关系。" : "No subscriptions recorded."}</p>}
        {(view.subscriber_chains ?? []).map((c, i) =>
          <div key={i}>
            <code>{c.topic} #{c.seq}</code><span>{c.subscriber}</span>
            {(view.timeline?.tasks ?? view.tasks).some(t => t.id === c.result)
              ? <button type="button" onClick={() => jumpToTask(c.result)}>{c.result} #{c.result_seq}</button>
              : <code>{c.result} #{c.result_seq}</code>}
          </div>
        )}
      </div>

      {/* companions (zero-state absent) */}
      {Object.keys(companions).length ? (
        <div style={{ ...card, display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <span style={h3}>{zh ? "伴随活动" : "Companions"}</span>
          {companions.learning ? (
            <span style={chip}>learning · reflect ×{companions.learning.reflections}</span>
          ) : null}
          {companions.repair ? (
            <span style={chip}>repair · post-verify {companions.repair.post_verified}✓{companions.repair.blocked ? ` · ${companions.repair.blocked} blocked` : ""}</span>
          ) : null}
          {companions.human ? (
            <span style={{
              ...chip,
              borderColor: companions.human.escalations ? "color-mix(in oklab, var(--warn) 55%, transparent)" : TONE.line,
            }}>human · {companions.human.signals} signals{companions.human.escalations ? ` · escalate ×${companions.human.escalations}` : ""}</span>
          ) : null}
          {companions.lease ? (
            <span style={chip}>lease/retry (E5) ×{companions.lease.retry_scheduled}</span>
          ) : null}
        </div>
      ) : null}
      </>}
    </div>
  );
}
