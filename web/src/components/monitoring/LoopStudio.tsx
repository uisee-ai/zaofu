import { useEffect, useMemo, useState } from "react";
import {
  Activity,
  ArrowLeft,
  ArrowUpRight,
  ChartNoAxesGantt,
  ChevronRight,
  CirclePause,
  CirclePlay,
  CornerDownRight,
  Filter,
  GitBranch,
  GitCompareArrows,
  Link2,
  Maximize2,
  Minimize2,
  PanelRight,
  Repeat2,
  Search,
  SkipBack,
  SkipForward,
  SquareCheckBig,
  X,
} from "lucide-react";
import type { LoopEvidence, LoopViewProjection } from "../../api/types";
import { workflowReturn } from "../../lib/monitoringLinks";
import { attempts, duration, groups, ms, time, tone, traceUrl, useLabels, type Interval, type Timeline } from "./model";
import { statusText } from "./model";
import { TimeGrid, Zoom } from "./TimeGrid";
import { AttemptLine, EvidenceLink, Review } from "./LoopReview";
import { StageRail, MarkerDetails, attemptBookmark, markerEvent, playback, restoreFrame, type Frame } from "./RunStages";
import { SignalList, SignalTask } from "./SignalList";
import { PagedRows } from "./PagedRows";
import "./monitor.css";

export function LoopStudio({
  view,
  timeline,
  evidence,
  run,
}: {
  view: LoopViewProjection;
  timeline: Timeline;
  evidence: LoopEvidence;
  run: string;
}) {
  const l = useLabels(),
    project = view.project_id;
  const tabs = [
    ["time", l("时间线", "Timeline"), ChartNoAxesGantt],
    ["recovery", l("问题复盘", "Recovery"), GitBranch],
    ["plan", l("计划对比", "Plans"), GitCompareArrows],
    ["conditions", l("完成条件", "Conditions"), SquareCheckBig],
    ["cycles", l("业务循环", "Business loops"), Repeat2],
    ["links", l("事件关联", "Event links"), Link2],
  ] as const;
  const initial = useMemo(() => new URLSearchParams(location.search), []);
  const all = useMemo(() => attempts(timeline), [timeline]);
  const frames = useMemo(() => playback(view, all), [view, all]);
  const linked = initial.get("task");
  const replay = initial.get("replay");
  const fallback = frames.filter((i) => !i.point && i.failed).at(-1) || frames.at(-1);
  const unbound = replay && initial.get("expected_run") !== run;
  const start = useMemo(() => {
    if (!replay) return linked ? all.filter((a) => a.task === linked).at(-1) : fallback;
    const restored = restoreFrame(frames, replay, linked);
    // A stage name identifies a summary only within its original run.
    return unbound && restored?.point?.kind === "stage" ? undefined : restored;
  }, [replay, linked, frames, all, fallback, unbound]);
  const [compressed, compress] = useState(initial.get("loop_gaps") === "1");
  const [rail, openRail] = useState(initial.get("loop_stages") !== "0");
  const [actual, showActual] = useState(initial.get("loop_plan_mode") === "actual");
  const [id, setId] = useState(start?.id || "");
  const [tab, setTab] = useState(tabs.find(([key]) => key === initial.get("loop_view"))?.[0] ?? "time");
  const [query, setQuery] = useState(initial.get("loop_filter") || "");
  const [failed, setFailed] = useState(initial.get("loop_failed") === "1");
  const [zoom, setZoom] = useState(
    [2, 4, 8, 16].includes(Number(initial.get("loop_zoom"))) ? Number(initial.get("loop_zoom")) : 1,
  );
  const [expanded, fold] = useState(
    initial.has("loop_fold") ? initial.get("loop_fold")!.split(",").filter(Boolean) : start?.task ? [start.task] : [],
  );
  const [side, setSide] = useState(initial.get("loop_side") || "detail");
  const [plan, setPlan] = useState(initial.get("loop_plan") || "0," + Math.max(0, evidence.plans.length - 1));
  const [hidden, hide] = useState(false),
    [drawer, show] = useState(false);
  const [playing, play] = useState(false),
    [speed, rate] = useState(1);
  const [focus, enlarge] = useState(initial.get("loop_focus") === "1");
  const current = frames.find((a) => a.id === id) ?? (!id && !linked && !replay ? fallback : undefined);
  const point = current?.point;
  const chosen = point ? undefined : current;
  const ref = point ? markerEvent(point, view, evidence) : chosen?.seq ? evidence.refs[chosen.seq] : undefined;
  const taskSignals = timeline.tasks.find((t) => t.id === chosen?.task)?.signals || [];
  const match = (s: Interval) =>
    [s.task, s.role, s.status, String(s.seq)].join(" ").toLowerCase().includes(query.trim().toLowerCase()) &&
    (!failed || s.failed);
  const visible = all.filter(match),
    steps = frames.filter((f) => (f.point ? !query && !failed : match(f)));
  // Cap the seek bar at one marker per half percent. Keyboard navigation still visits every record.
  const failurePositions = new Set<number>();
  steps.forEach((s, n) => {
    if (s.failed) failurePositions.add(Math.round((200 * n) / Math.max(1, steps.length - 1)) / 2);
  });
  const pos = steps.findIndex((i) => i.id === current?.id);
  const siblings = all.filter((s) => s.task === chosen?.task);
  const [cycle, showCycle] = useState(initial.get("loop_cycle") || "");
  const [compare, pickCompare] = useState(initial.get("loop_compare") || "");
  const other =
    siblings.find((i) => i.id !== id && i.id === compare) ||
    siblings.find((a) => a.id !== id && a.failed) ||
    siblings.find((a) => a.id !== id);
  const revision = evidence.plans.find((p) => chosen && p.replaces[chosen.task]);
  const signals = timeline.tasks.filter((t) => !t.attempts.length && t.signals?.length);
  const params = new URLSearchParams({
    project,
    page: "behavior-loop",
    expected_run: run,
    loop_view: tab,
    loop_fold: expanded.join(","),
    loop_side: side,
    loop_plan: plan,
  });
  for (const key of ["request", "workflow_node", "workflow_section", "workflow_graph"]) {
    const value = initial.get(key);
    if (value) params.set(key, value);
  }
  if (compressed) params.set("loop_gaps", "1");
  if (!rail) params.set("loop_stages", "0");
  if (actual) params.set("loop_plan_mode", "actual");
  if (compare) params.set("loop_compare", compare);
  if (cycle) params.set("loop_cycle", cycle);
  if (zoom > 1) params.set("loop_zoom", String(zoom));
  if (query) params.set("loop_filter", query);
  if (failed) params.set("loop_failed", "1");
  if (focus) params.set("loop_focus", "1");
  if (point) params.set("replay", current!.id);
  else if (chosen) {
    params.set("task", chosen.task);
    params.set("replay", chosen.seq ? "attempt-seq:" + chosen.seq : attemptBookmark(chosen));
  } else {
    if (linked) params.set("task", linked);
    if (replay) params.set("replay", replay);
    // Do not silently bind an unresolved bookmark to this run on reload.
    if (unbound) params.delete("expected_run");
  }
  const url = "?" + params;
  useEffect(() => {
    window.history.replaceState(window.history.state, "", url);
  }, [url]);
  function choose(a: Frame, inspect = true) {
    play(false);
    setId(a.id);
    if (a.point) openRail(true);
    pickCompare("");
    if (!match(a)) {
      setFailed(false);
      setQuery("");
    }
    if (inspect) {
      hide(false);
      show(true);
    }
  }
  function move(delta: number) {
    const next = steps[pos + delta];
    if (next) choose(next, false);
  }
  useEffect(() => {
    if (!playing) return;
    const tick = window.setTimeout(() => {
      const next = steps[pos + 1];
      if (!next) {
        play(false);
        return;
      }
      setId(next.id);
      if (next.failed || pos + 2 === steps.length) play(false);
    }, 1100 / speed);
    return () => clearTimeout(tick);
  }, [playing, pos, speed, query, failed, steps.length]);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (
        e.metaKey ||
        e.ctrlKey ||
        e.altKey ||
        (e.target as HTMLElement).closest("input,select,textarea,[contenteditable=true]")
      )
        return;
      if (e.key === "Escape") {
        show(false);
        enlarge(false);
        play(false);
      }
      if (tab !== "time") return;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        move(e.key === "ArrowLeft" ? -1 : 1);
      }
      if (e.key === "f") enlarge(!focus);
    }
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  });
  const goal = evidence.goal;
  const span = duration(ms(goal.end?.ts) - ms(goal.start?.ts));
  const jump = current ? (
    <a className="mo-primary" href={traceUrl(params, ref, chosen?.task)}>
      <Activity />
      {ref?.trace_id ? l("查看对应追踪", "Open trace") : l("相关追踪", "Related traces")}
      <ArrowUpRight />
    </a>
  ) : null;
  const context = {
    view,
    evidence,
    params,
    items: all,
    chosen,
    select: choose,
    tab,
    plan,
    setPlan,
    cycle,
    showCycle,
    actual,
    showActual,
  };
  const selected = (a: Interval) => <AttemptLine key={a.id} item={a} selected={chosen} choose={choose} />;
  return (
    <div className={"mo mo-page" + (focus ? " mo-full" : "")} data-testid="loop-studio">
      <div className="mo-head">
        {initial.get("request") ? (
          <a href={workflowReturn(project, initial)} title="Workflows">
            <ArrowLeft />
          </a>
        ) : null}
        <b>
          <Repeat2 />
          Loop
        </b>
        <ChevronRight />
        <span title={run}>{run}</span>
        {goal.end ? (
          <em className="good">
            {l("目标已完成", "Goal complete")} · {span}
          </em>
        ) : null}
        <div className="mo-actions">
          <a href={traceUrl(params)}>
            <Activity />
            Traces
          </a>
          <button title={l("全屏", "Fullscreen") + " (F)"} onClick={() => enlarge(!focus)}>
            {focus ? <Minimize2 /> : <Maximize2 />}
          </button>
          <button
            title={l("检查器", "Inspector")}
            onClick={(e) => {
              const narrow = e.currentTarget.closest(".mo-page")!.clientWidth <= 855;
              hide(narrow ? false : !hidden);
              show(narrow && !drawer);
            }}
          >
            <PanelRight />
          </button>
        </div>
      </div>
      <nav className="mo-tabs">
        {tabs.map(([key, name, Icon]) => (
          <button
            key={key}
            aria-pressed={tab === key}
            onClick={() => {
              setTab(key);
              play(false);
              show(false);
            }}
          >
            <Icon />
            {name}
            {key === "recovery" && timeline.failed_attempt_count ? (
              <small className="bad">{timeline.failed_attempt_count}</small>
            ) : null}
          </button>
        ))}
      </nav>
      <div className="mo-space">
        <div className="mo-main">
          {tab === "time" ? (
            <>
              <StageRail
                view={view}
                frames={frames}
                current={current}
                select={choose}
                open={rail}
                toggle={() => openRail(!rail)}
                conditions={() => {
                  setTab("conditions");
                  play(false);
                }}
              />
              {replay && !current ? (
                <p className="mo-alert" role="alert">
                  {l(
                    "回放记录无法唯一匹配，请重新选择。",
                    "Replay record not found or ambiguous. Select another record.",
                  )}
                </p>
              ) : null}
              <div className="mo-tool">
                <div className="mo-legend">
                  {[
                    ["dev", l("开发", "Dev")],
                    ["good", l("验证", "Verify")],
                    ["misc", l("其他", "Other")],
                    ["bad", l("失败", "Failed")],
                  ].map(([cls, text]) => (
                    <span key={cls}>
                      <i className={"mo-dot " + cls} />
                      {text}
                    </span>
                  ))}
                </div>
                <label>
                  <Search />
                  <input
                    type="search"
                    placeholder={l("搜索任务或角色", "Task or role")}
                    value={query}
                    onChange={(e) => {
                      setQuery(e.target.value);
                      play(false);
                    }}
                  />
                </label>
                <button
                  aria-pressed={failed}
                  onClick={() => {
                    setFailed(!failed);
                    play(false);
                  }}
                >
                  <Filter />
                  {l("仅失败", "Failures")}
                </button>
                <button
                  aria-pressed={compressed}
                  onClick={() => compress(!compressed)}
                  title={l("压缩超过 30 分钟的空闲间隔", "Compress gaps over 30 minutes")}
                >
                  {compressed ? l("间隔已压缩", "Compressed") : l("压缩间隔", "Compress gaps")}
                </button>
                <Zoom zoom={zoom} change={setZoom} />
              </div>
              <TimeGrid
                compressed={compressed}
                cursor={point?.time}
                items={visible}
                selected={chosen}
                choose={choose}
                expanded={expanded}
                expand={(id) => fold(expanded.includes(id) ? expanded.filter((k) => k !== id) : [...expanded, id])}
                zoom={zoom}
              >
                {!failed && signals.length ? (
                  <details className="mo-signals">
                    <summary>
                      {l("仅有辅助信号", "Signals only")} · {signals.length}
                    </summary>
                    {signals
                      .filter((t) => t.id.toLowerCase().includes(query.toLowerCase()))
                      .map((t) => (
                        <SignalTask key={t.id} task={t} params={params} />
                      ))}
                  </details>
                ) : null}
              </TimeGrid>
              <div className="mo-player">
                <button title={l("上一次", "Previous")} disabled={pos <= 0} onClick={() => move(-1)}>
                  <SkipBack />
                </button>
                <button
                  className="mo-play"
                  title={l("播放，遇失败暂停", "Play, pause at failure")}
                  disabled={!steps.length}
                  onClick={() => {
                    if (pos >= steps.length - 1) {
                      setId(steps[0].id);
                      play(!steps[0].failed);
                    } else play(!playing);
                  }}
                >
                  {playing ? <CirclePause /> : <CirclePlay />}
                </button>
                <button title={l("下一次", "Next")} disabled={pos + 1 >= steps.length} onClick={() => move(1)}>
                  <SkipForward />
                </button>
                <small>
                  {pos + 1} / {steps.length}
                </small>
                <div className="mo-track">
                  {[...failurePositions].map((x) => (
                    <i key={x} style={{ left: x + "%" }} />
                  ))}
                  <input
                    type="range"
                    aria-label={l("运行回放", "Run replay")}
                    min={0}
                    max={Math.max(0, steps.length - 1)}
                    disabled={!steps.length}
                    value={Math.max(0, pos)}
                    onChange={(e) => choose(steps[+e.target.value], false)}
                  />
                </div>
                <button onClick={() => rate(speed === 4 ? 1 : speed * 2)}>{speed}×</button>
                <button
                  className="mo-fail"
                  title={l("下一处失败", "Next failure")}
                  disabled={!steps.some((a) => a.failed)}
                  onClick={() =>
                    choose(steps.slice(pos + 1).find((a) => a.failed) || steps.find((a) => a.failed)!, false)
                  }
                >
                  {l("下个失败", "Next failure")}
                </button>
              </div>
              <div className="mo-foot">
                {groups(visible).length} {l("个任务", "tasks")}　·　{visible.length} {l("次尝试", "attempts")}　·　
                {timeline.signal_count.toLocaleString()} {l("条辅助信号", "auxiliary signals")}{" "}
                <span>
                  {l("观测窗口", "Observed")} {duration(ms(view.run.last_ts) - ms(view.run.first_ts))}
                </span>
              </div>
            </>
          ) : (
            <Review {...context} />
          )}
          <div className="mo-mobile">
            <button
              onClick={() => {
                hide(false);
                show(true);
              }}
            >
              {point?.stage || point?.status || chosen?.task || l("检查器", "Inspector")}{" "}
              {chosen?.seq ? "#" + chosen.seq : ""}
            </button>
            {jump}
          </div>
        </div>
        {!hidden ? (
          <>
            <button
              aria-label={l("关闭侧栏", "Dismiss")}
              className={"mo-shade" + (drawer ? " shown" : "")}
              onClick={() => show(false)}
            />
            <aside className={"mo-inspector" + (drawer ? " shown" : "")}>
              <div className="mo-aside-title">
                <strong>{point ? l("运行检查器", "Run inspector") : l("尝试检查器", "Attempt inspector")}</strong>
                <button
                  title={l("关闭", "Close")}
                  onClick={() => {
                    hide(true);
                    show(false);
                  }}
                >
                  <X />
                </button>
              </div>
              {point ? (
                <>
                  <MarkerDetails
                    point={point}
                    view={view}
                    items={all}
                    evidence={evidence}
                    params={params}
                    select={choose}
                    conditions={() => {
                      setTab("conditions");
                      show(false);
                      play(false);
                    }}
                  />
                  <div className="mo-jump">{jump}</div>
                </>
              ) : chosen ? (
                <>
                  <div className="mo-title">
                    <h3>{chosen.task}</h3>
                    <div>
                      <i className={"mo-dot " + tone(chosen)} />
                      {statusText(chosen.status, l)}　·　{chosen.role}　·　{duration(chosen.end - chosen.start)}
                    </div>
                  </div>
                  <nav className="mo-tabs">
                    {[
                      ["detail", l("详情", "Details")],
                      ["signals", l("事件", "Events") + " " + taskSignals.length],
                      ["proof", l("证据", "Evidence")],
                      ["compare", l("比较", "Compare")],
                    ].map(([k, t]) => (
                      <button key={k} aria-pressed={k === side} onClick={() => setSide(k)}>
                        {t}
                      </button>
                    ))}
                  </nav>
                  <div className="mo-inside">
                    {side === "signals" ? (
                      <SignalList key={chosen.task} rows={taskSignals} params={params} />
                    ) : side === "compare" ? (
                      <>
                        <h5>{l("与同任务的另一次尝试比较", "Compare within this task")}</h5>
                        {other ? (
                          <>
                            <select value={other.id} onChange={(e) => pickCompare(e.target.value)}>
                              {siblings
                                .filter((i) => i.id !== id)
                                .map((i) => (
                                  <option key={i.id} value={i.id}>
                                    #{i.seq ?? "—"} · {i.role}
                                  </option>
                                ))}
                            </select>
                            {[other, chosen].map((a) => (
                              <article key={a.id}>
                                {selected(a)}
                                <p>
                                  {statusText(a.status, l)} · {time(a.start)} — {time(a.end)}
                                </p>
                                <EvidenceLink
                                  params={params}
                                  item={evidence.refs[a.seq!]?.cause ?? evidence.refs[a.seq!]}
                                />
                              </article>
                            ))}
                            {chosen.end >= chosen.start && other.end >= other.start ? (
                              <p>
                                {l("时长差", "Time delta")}　
                                {chosen.end - chosen.start >= other.end - other.start ? "+" : "−"}
                                {duration(Math.abs(chosen.end - chosen.start - other.end + other.start))}
                              </p>
                            ) : null}
                          </>
                        ) : (
                          <p>{l("没有其他尝试", "No other attempts")}</p>
                        )}
                      </>
                    ) : (
                      <>
                        <div className="mo-kv">
                          {l("开始", "Started")}
                          <b>{time(chosen.start, true)}</b>
                        </div>
                        <div className="mo-kv">
                          {l("结束", "Ended")}
                          <b>{time(chosen.end, true)}</b>
                        </div>
                        {side === "proof" ? (
                          <>
                            <h5>Attempt ID</h5>
                            <code>{chosen.attempt?.attempt_id}</code>
                            <h5>Event ID</h5>
                            <code>{ref?.id || "—"}</code>
                            <h5>Trace ID</h5>
                            <code>{ref?.trace_id || "—"}</code>
                          </>
                        ) : null}
                        <h5>{l("结束事件", "Terminal event")}</h5>
                        <EvidenceLink item={ref} params={params} />
                        {ref?.cause ? (
                          <>
                            <h5>{l("来源事件", "Source event")}</h5>
                            <EvidenceLink item={ref.cause} params={params} />
                          </>
                        ) : null}
                        {ref?.failure_class ? <p className="bad">{ref.failure_class}</p> : null}
                        {chosen.attempt?.terminal?.reason ? <p>{chosen.attempt.terminal.reason}</p> : null}
                        {revision ? (
                          <>
                            <h5>
                              <CornerDownRight />
                              {l("替代计划", "Replacement plan")} #{revision.seq}
                            </h5>
                            {revision.tasks.map((id) => {
                              const next = all.find((s) => s.task === id && s.seq! > revision.seq);
                              return (
                                <button
                                  className="mo-link"
                                  key={id}
                                  disabled={!next}
                                  onClick={() => next && choose(next)}
                                >
                                  {id}
                                  <ChevronRight />
                                </button>
                              );
                            })}
                          </>
                        ) : null}
                        {side === "detail" ? (
                          <>
                            <h5>
                              {l("任务尝试", "Attempts")} · {siblings.length}
                            </h5>
                            <PagedRows items={siblings} target={chosen.id} render={selected} />
                            {siblings.some((a) => a.failed) ? (
                              <button
                                className="mo-link"
                                onClick={() => {
                                  setTab("recovery");
                                  show(false);
                                  play(false);
                                }}
                              >
                                <GitBranch />
                                {l("完整复盘", "Review recovery")}
                              </button>
                            ) : null}
                          </>
                        ) : null}
                      </>
                    )}
                  </div>
                  <div className="mo-jump">{jump}</div>
                </>
              ) : (
                <p className="mo-empty">
                  {l(
                    "当前运行中没有匹配的尝试，请重新选择。",
                    "No matching attempt in this run. Select another interval.",
                  )}
                </p>
              )}
            </aside>
          </>
        ) : null}
      </div>
    </div>
  );
}
