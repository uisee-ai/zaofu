import { useUiPreferences } from "../../app/UiPreferences";
import { loopReturn } from "../../lib/monitoringLinks";
import { useEffect, useRef, useState } from "react";
import { Nearby, TraceFocus } from "../monitoring/TraceFocus";
import { duration, ms, time, useLabels } from "../monitoring/model";
import { ArrowLeft } from "lucide-react";

import type {
  TraceDetail,
  TraceEventDetail,
  TraceSpanPage,
  TraceTimelineEvent,
} from "../../api/types";
import {
  TraceInspector,
  type TraceInspectorNode,
  type TraceInspectorTab,
} from "./TraceInspector";
import { TraceSpanSurface, type TraceSpanView } from "./TraceSpanViews";
import { formatDuration, traceStatus } from "./traceModel";
import type { ResolvedTraceViewerMode } from "./traceSpanModel";
import "../../styles/26-trace-viewer.css";

export interface TraceViewerSelection {
  eventId: string;
  spanId: string;
  stageId: string;
}

export interface TraceViewerResources {
  detail: { data: TraceDetail | null; error: string; loading: boolean };
  spans: { data: TraceSpanPage | null; error: string; loading: boolean };
  raw: { data: TraceEventDetail | null; error: string; loading: boolean };
}

export interface TraceViewerActions {
  close: () => void;
  loadEarlierEvents: () => void;
  loadEarlierSpans: () => void;
  selectEvent: (eventId: string) => void;
  focusEvent: (eventId: string) => void;
  selectInspectorTab: (tab: TraceInspectorTab) => void;
  selectMode: (mode: ResolvedTraceViewerMode) => void;
  selectSpan: (spanId: string) => void;
  selectSpanView: (view: TraceSpanView) => void;
  selectStage: (stageId: string) => void;
}

export function TraceViewer({
  projectId,
  actions,
  earlierError,
  earlierLoading,
  earlierSpansError,
  earlierSpansLoading,
  inspectorTab,
  mode,
  rawEventId,
  resources,
  selection,
  spanView,
  traceId,
}: {
  actions: TraceViewerActions;
  earlierError: string;
  earlierLoading: boolean;
  earlierSpansError: string;
  earlierSpansLoading: boolean;
  inspectorTab: TraceInspectorTab;
  mode: ResolvedTraceViewerMode;
  rawEventId: string;
  resources: TraceViewerResources;
  selection: TraceViewerSelection;
  spanView: TraceSpanView;
  traceId: string;
  projectId: string;
}) {
  const { t: uiText, language } = useUiPreferences();
  const zh = language === "zh-CN";
  const params = new URLSearchParams(location.search);
  const back = loopReturn(projectId, params);
  const span = resources.spans.data?.items.find(s=>s.span_id===selection.spanId);
  const target = new URLSearchParams({project:projectId,page:"behavior-loop",expected_run:traceId});
  if(span?.task_id && span.kind==="task.attempt" && span.last_seq){
    target.set("task",span.task_id);
    target.set("replay","attempt-seq:"+span.last_seq);
  }
  const detail = resources.detail.data;
  const route = detail?.execution_route;
  const displayStatus = route && !route.empty ? route.status : detail?.status ?? "observed";
  const status = traceStatus({ status: displayStatus, last_type: "" });
  const spanCount = resources.spans.data?.span_count ?? resources.spans.data?.items.length ?? 0;

  return (
    <section aria-label={`Trace ${traceId}`} className="trace-viewer">
      <header className="trace-viewer-heading">
        <button aria-label={uiText("Back to traces")} className="icon-button trace-viewer-back" type="button" onClick={actions.close}>
          <ArrowLeft aria-hidden="true" size={17} />
          <span>{uiText("Traces")}</span>
        </button>
        <div className="trace-viewer-title">
          <span className="trace-context">
            <a href={"?" + new URLSearchParams({ page: "issues", project: projectId })}>{uiText("Work items")}</a>
            <span aria-hidden="true">/</span>
            <a href={back || "?" + target}>{back?(zh?"返回循环":"Back to Loop"):uiText("Loop")}</a>
            {back && target.has("task") && params.get("from_replay")!==target.get("replay")?
              <a href={"?"+target}> · {zh?"定位本次尝试":"Locate this attempt"}</a>:null}
            <span aria-hidden="true">/</span>{uiText("Trace")}
          </span>
          <h3 className="mono">{traceId}</h3>
        </div>
        <div className="trace-viewer-summary" aria-label={uiText("Trace summary")}>
          <span className={`trace-status trace-status-${status}`}>{uiText(displayStatus)}</span>
          <span>{formatDuration(detail?.duration_seconds)}</span>
          <span>{detail ? `${detail.event_count} ${zh ? "个事件" : "events"}` : uiText("Loading events…")}</span>
          {detail?.tasks.length ? <span>{detail.tasks.length}{detail.tasks_truncated ? "+" : ""} {uiText("tasks")}</span> : null}
        </div>
      </header>

      <nav aria-label={uiText("Trace views")} className="trace-viewer-tabs" role="tablist">
        <ViewerTab active={mode === "spans"} label={`${zh ? "调用" : "Spans"}${resources.spans.loading ? " · …" : ` · ${spanCount}`}`} mode="spans" onSelect={actions.selectMode} />
        <ViewerTab active={mode === "execution"} label={`${zh ? "执行路径" : "Execution"}${route?.linear.length ? ` · ${route.linear.length}` : ""}`} mode="execution" onSelect={actions.selectMode} />
        <ViewerTab active={mode === "events"} label={`${zh ? "事件" : "Events"}${detail ? ` · ${detail.event_count}` : ""}`} mode="events" onSelect={actions.selectMode} />
      </nav>

      <div className="trace-viewer-body">
        {mode === "spans" ? (
          <SpanWorkspace project={projectId}
            actions={actions}
            earlierError={earlierSpansError}
            earlierLoading={earlierSpansLoading}
            inspectorTab={inspectorTab}
            rawEventId={rawEventId}
            resources={resources}
            selectedSpanId={selection.spanId}
            spanView={spanView}
          />
        ) : null}
        {mode === "execution" ? (
          <ExecutionWorkspace
            actions={actions}
            inspectorTab={inspectorTab}
            rawEventId={rawEventId}
            resources={resources}
            selectedStageId={selection.stageId}
          />
        ) : null}
        {mode === "events" ? (
          <EventsWorkspace
            actions={actions}
            earlierError={earlierError}
            earlierLoading={earlierLoading}
            inspectorTab={inspectorTab}
            rawEventId={rawEventId}
            resources={resources}
            selectedEventId={selection.eventId}
          />
        ) : null}
      </div>
    </section>
  );
}

function ViewerTab({
  active,
  label,
  mode,
  onSelect,
}: {
  active: boolean;
  label: string;
  mode: ResolvedTraceViewerMode;
  onSelect: (mode: ResolvedTraceViewerMode) => void;
}) {
  return (
    <button
      aria-controls={`trace-${mode}-panel`}
      aria-selected={active}
      role="tab"
      type="button"
      onClick={() => onSelect(mode)}
    >
      {label}
    </button>
  );
}

function SpanWorkspace({
  project,
  actions,
  earlierError,
  earlierLoading,
  inspectorTab,
  rawEventId,
  resources,
  selectedSpanId,
  spanView,
}: {
  actions: TraceViewerActions;
  earlierError: string;
  earlierLoading: boolean;
  inspectorTab: TraceInspectorTab;
  rawEventId: string;
  resources: TraceViewerResources;
  selectedSpanId: string;
  spanView: TraceSpanView;
  project:string;
}) {
  const { t: uiText } = useUiPreferences();
  const l=useLabels();
  const page = resources.spans.data;
  const modern=page?.items.some(i=>i.last_seq!=null);
  const linked=new URLSearchParams(location.search).get("from_attempt_event");
  const [query,search]=useState("");
  const selectedSpan = page?.items.find((span) => span.span_id === selectedSpanId) ?? null;
  const unresolved=!!(linked||selectedSpanId)&&!resources.spans.loading&&(!selectedSpan||!!linked&&(
    selectedSpan.source_event_ids.at(-1)!==linked||selectedSpan.task_id!==new URLSearchParams(location.search).get("from_task")||
    page?.trace_id!==new URLSearchParams(location.search).get("from_expected_run")));
  const node: TraceInspectorNode = !unresolved && selectedSpan ? { kind: "span", value: selectedSpan } : null;
  return (
    <div className="trace-workspace" id="trace-spans-panel" role="tabpanel">
      <main className="trace-workspace-primary">
        <div className="trace-surface-toolbar">
          <div>
            <strong>{uiText("Lifecycle spans")}</strong>
            <span className="muted">{uiText("Only stable, ledger-backed lifecycle boundaries are shown.")}</span>
          </div>
          <div aria-label={uiText("Span layout")} className="trace-view-toggle" role="tablist">
            {(["tree", "waterfall"] as const).map((view) => (
              <button
                aria-selected={spanView === view}
                key={view}
                role="tab"
                type="button"
                onClick={() => actions.selectSpanView(view)}
              >
                {view === "tree" ? uiText("Span tree") : uiText("Waterfall")}
              </button>
            ))}
          </div>
          {page?.has_more ? (
            <button className="icon-button" disabled={earlierLoading} type="button" onClick={actions.loadEarlierSpans}>
              {earlierLoading ? uiText("Loading…") : uiText("Load earlier spans")}
            </button>
          ) : null}
        </div>
        {unresolved?<p role="alert" className="trace-load-error" data-testid="unresolved-span">{l("无法唯一匹配此尝试，请核对运行、任务和结束事件。","No unique match for this run, task and terminal event.")}</p>:null}
        {modern&&spanView==="tree"?<div className="trace-find">
          <input type="search" placeholder={l("查找任务或角色","Find task or role")} value={query} onChange={e=>search(e.target.value)}/>
          {!page?.items.some(i=>i.parent_span_id)?<small>{l("未记录父级，按任务分组","Parents unobserved · grouped by task")}</small>:null}
        </div>:null}
        <div className="trace-surface-scroll" aria-busy={resources.spans.loading}>
          {resources.spans.loading ? <TraceState>{uiText("Loading bounded lifecycle spans…")}</TraceState> : null}
          {resources.spans.error ? <p className="trace-load-error" role="alert">{uiText("Span coverage unavailable:")} {resources.spans.error}</p> : null}
          {earlierError ? <p className="trace-load-error" role="alert">{uiText("Earlier spans unavailable:")} {earlierError}</p> : null}
          {!resources.spans.loading && !resources.spans.error && page?.items.length ? (
            <>
              {modern && spanView==="waterfall"?
                <TraceFocus spans={page.items} selected={unresolved?null:selectedSpan} select={actions.selectSpan}/>:(
                <TraceSpanSurface onSelect={actions.selectSpan} selectedSpanId={unresolved?"":selectedSpanId}
                  spans={page.items.filter(s=>[s.role,s.actor,s.task_id,s.name,s.kind].join(" ").toLowerCase().includes(query.toLowerCase()))} view={spanView}/>
              )}
              {page.has_more ? <p className="trace-bounded-note">{uiText("Showing")} {page.items.length} {uiText("of")} {page.span_count} {uiText("bounded lifecycle spans.")}</p> : null}
            </>
          ) : null}
          {!resources.spans.loading && !resources.spans.error && page && !page.items.length ? (
            <TraceSpanCoverageEmpty actions={actions} page={page} />
          ) : null}
        </div>
      </main>
      <TraceInspector
        project={project}
        context={!unresolved && selectedSpan?.last_seq ? <Nearby key={selectedSpan.span_id} project={project} span={selectedSpan} focus={actions.focusEvent}/>:null}
        node={node}
        rawEventId={rawEventId}
        rawState={resources.raw}
        tab={inspectorTab}
        onTabChange={actions.selectInspectorTab}
      />
    </div>
  );
}

function TraceSpanCoverageEmpty({ actions, page }: { actions: TraceViewerActions; page: TraceSpanPage }) {
  const { t: uiText } = useUiPreferences();
  const coverage = page.coverage;
  return (
    <div className="trace-coverage-empty">
      <strong>{uiText("No lifecycle spans are proven for this trace.")}</strong>
      <p>{coverage.reason || "The bounded ledger window contains no paired lifecycle boundaries."}</p>
      <dl>
        <div><dt>{uiText("Collector")}</dt><dd>{coverage.collector || "not observed"}</dd></div>
        <div><dt>{uiText("Ledger")}</dt><dd>{coverage.ledger || "events.jsonl"}</dd></div>
        <div><dt>{uiText("Coverage")}</dt><dd>{uiText(coverage.status)}</dd></div>
      </dl>
      <div className="trace-coverage-actions">
        <button className="icon-button" type="button" onClick={() => actions.selectMode("execution")}>{uiText("Open Execution")}</button>
        <button className="icon-button" type="button" onClick={() => actions.selectMode("events")}>{uiText("Open Events")}</button>
      </div>
    </div>
  );
}

function ExecutionWorkspace({
  actions,
  inspectorTab,
  rawEventId,
  resources,
  selectedStageId,
}: {
  actions: TraceViewerActions;
  inspectorTab: TraceInspectorTab;
  rawEventId: string;
  resources: TraceViewerResources;
  selectedStageId: string;
}) {
  const { t: uiText } = useUiPreferences();
  const detail = resources.detail.data;
  const route = detail?.execution_route;
  const l=useLabels();
  const selectedStage = route?.linear.find((stage) => stageKey(stage.stage, stage.first_seq) === selectedStageId) ?? null;
  const node: TraceInspectorNode = selectedStage ? { kind: "stage", value: selectedStage } : null;
  return (
    <div className="trace-workspace" id="trace-execution-panel" role="tabpanel">
      <main className="trace-workspace-primary trace-execution-surface" aria-busy={resources.detail.loading}>
        <div className="trace-surface-toolbar">
          <div><strong>{uiText("Execution route")}</strong><span className="muted">{uiText("ZaoFu stages remain distinct from lifecycle spans.")}</span></div>
        </div>
        <div className="trace-surface-scroll">
          {resources.detail.loading ? <TraceState>{uiText("Loading bounded execution evidence…")}</TraceState> : null}
          {resources.detail.error ? <p className="trace-load-error" role="alert">{uiText("Trace detail unavailable:")} {resources.detail.error}</p> : null}
          {!resources.detail.loading && !resources.detail.error && (!route || route.empty) ? (
            <TraceState>{uiText("No structured route is available for this trace.")}</TraceState>
          ) : null}
          {route && !route.empty ? (
            <>
              <div className="trace-route-summary">
                <span className={`trace-status trace-status-${traceStatus({ status: route.status, last_type: "" })}`}>{uiText(route.status)}</span>
                <strong>{route.summary || route.current_stage_label || route.current_stage}</strong>
              </div>
              <ol className="trace-route-list">
                {route.linear.map((stage) => {
                  const id = stageKey(stage.stage, stage.first_seq);
                  return (
                    <li key={id}>
                      <button
                        aria-current={selectedStageId === id ? "true" : undefined}
                        className={selectedStageId === id ? "selected" : ""}
                        type="button"
                        onClick={() => actions.selectStage(id)}
                      >
                        <span className="trace-route-marker" aria-hidden="true" />
                        <span className="trace-route-copy">
                          <strong>{stage.label || stage.stage}</strong>
                          <span className="muted">
                            {stage.actors.join(", ") || "system"} · {stage.event_count} {uiText("events")}
                            {" · #"+stage.first_seq+"–"+stage.last_seq+" · "+duration(ms(stage.last_ts)-ms(stage.first_ts))}
                            {stage.failed_count ? ` · ${stage.failed_count} ${l("失败","failed")}` : ""}
                          </span>
                        </span>
                        <span className={`trace-status trace-status-${traceStatus({ status: stage.status, last_type: "" })}`}>{uiText(stage.status)}</span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            </>
          ) : null}
        </div>
      </main>
      <TraceInspector context={selectedStage?.first_event_id?<div className="nearby">
        <strong>{l("阶段边界","Stage boundaries")}</strong>
        <button onClick={()=>actions.focusEvent(selectedStage.first_event_id!)}>#{selectedStage.first_seq} ↗</button>
        {selectedStage.last_event_id&&selectedStage.last_seq!==selectedStage.first_seq?
          <button onClick={()=>actions.focusEvent(selectedStage.last_event_id!)}>#{selectedStage.last_seq} ↗</button>:null}
      </div>:null} node={node} rawEventId={rawEventId} rawState={resources.raw} tab={inspectorTab} onTabChange={actions.selectInspectorTab} />
    </div>
  );
}

function EventsWorkspace({
  actions,
  earlierError,
  earlierLoading,
  inspectorTab,
  rawEventId,
  resources,
  selectedEventId,
}: {
  actions: TraceViewerActions;
  earlierError: string;
  earlierLoading: boolean;
  inspectorTab: TraceInspectorTab;
  rawEventId: string;
  resources: TraceViewerResources;
  selectedEventId: string;
}) {
  const { t: uiText } = useUiPreferences();
  const detail = resources.detail.data;
  const l=useLabels();
  const [query,search]=useState("");
  const [quiet,mute]=useState(false);
  const windowRef=useRef<HTMLOListElement>(null);
  const focus=new URLSearchParams(location.search).get("focus_event");
  const events=detail?.timeline.filter(e=>(e.id===selectedEventId&&!query)||(
    (!quiet||!/(heartbeat|poll|tick|worker\.state\.changed)/i.test(e.type))&&
    [e.task_id,e.actor,e.type,e.seq,e.summary].join(" ").toLowerCase().includes(query.toLowerCase())))??[];
  useEffect(()=>{
    const list = windowRef.current;
    const row = list?.querySelector<HTMLElement>(".selected");
    const container = list?.parentElement;
    if (row && container && selectedEventId) {
      const bounds = row.getBoundingClientRect();
      const frame = container.getBoundingClientRect();
      if (bounds.top < frame.top || bounds.bottom > frame.bottom) {
        container.scrollTop += bounds.top - frame.top - (frame.height - bounds.height) / 2;
      }
    }
  },[selectedEventId,detail]);
  const selectedEvent = detail?.timeline.find((event) => event.id === selectedEventId) ?? null;
  const node: TraceInspectorNode = selectedEvent ? { kind: "event", value: selectedEvent } : null;
  return (
    <div className="trace-workspace" id="trace-events-panel" role="tabpanel">
      <main className="trace-workspace-primary" aria-busy={resources.detail.loading}>
        <div className="trace-surface-toolbar">
          <div><strong>{uiText("Event evidence")}</strong><span className="muted">{events.length} / {detail?.event_count??0}</span></div>
          {focus?<button className="icon-button" onClick={()=>actions.focusEvent("")}>{l("回到最新","Latest")}</button>:null}
          {detail?.has_more ? (
            <button className="icon-button" disabled={earlierLoading} type="button" onClick={actions.loadEarlierEvents}>
              {earlierLoading ? uiText("Loading…") : uiText("Load earlier")}
            </button>
          ) : null}
        </div>
        <div className="trace-find">
          <input type="search" placeholder={l("在已载入事件中搜索","Search loaded events")} value={query} onChange={e=>search(e.target.value)}/>
          <button className="icon-button" aria-pressed={quiet} onClick={()=>mute(!quiet)}>{l("隐藏心跳和轮询","Hide heartbeat & polling")}</button>
        </div>
        {focus&&!resources.detail.loading&&!detail?.timeline.some(e=>e.id===focus)?<p className="trace-load-error" role="alert">{l("未找到目标事件，当前显示最近的记录。","Event unavailable. Showing latest records.")}</p>:null}
        <div className="trace-surface-scroll">
          {resources.detail.loading ? <TraceState>{uiText("Loading bounded event evidence…")}</TraceState> : null}
          {resources.detail.error ? <p className="trace-load-error" role="alert">{uiText("Trace detail unavailable:")} {resources.detail.error}</p> : null}
          {earlierError ? <p className="trace-load-error" role="alert">{uiText("Earlier events unavailable:")} {earlierError}</p> : null}
          {!resources.detail.loading && !resources.detail.error && detail && !detail.timeline.length ? <TraceState>{uiText("No events recorded for this trace.")}</TraceState> : null}
          {detail?.timeline.length && !events.length ? <TraceState>{l("当前窗口中没有匹配事件","No matches in this window")}</TraceState>:null}
          {detail?.timeline.length ? (
            <ol ref={windowRef} className="trace-event-list">
              {events.map((event, index) => (
                <TraceEventRow
                  event={event}
                  key={event.id || `seq-${event.seq ?? index}`}
                  selected={selectedEventId === event.id}
                  onSelect={actions.selectEvent}
                />
              ))}
            </ol>
          ) : null}
        </div>
      </main>
      <TraceInspector node={node} rawEventId={rawEventId} rawState={resources.raw} tab={inspectorTab} onTabChange={actions.selectInspectorTab} />
    </div>
  );
}

function TraceEventRow({
  event,
  onSelect,
  selected,
}: {
  event: TraceTimelineEvent;
  onSelect: (eventId: string) => void;
  selected: boolean;
}) {
  const summary = event.summary || event.type;
  return (
    <li>
      <button
        aria-current={selected ? "true" : undefined}
        className={selected ? "selected" : ""}
        type="button"
        onClick={() => onSelect(event.id || "")}
      >
        <span className="trace-event-time mono">#{event.seq}<br/>{time(ms(event.ts))}</span>
        <span className="trace-event-copy">
          <strong>{summary}</strong>
          {summary !== event.type ? <span className="mono muted">{event.type}</span> : null}
        </span>
        <span className="trace-event-actor">{event.actor || "system"}</span>
      </button>
    </li>
  );
}

function TraceState({ children }: { children: string }) {
  return <p className="trace-table-state muted">{children}</p>;
}

function stageKey(stage: string, firstSeq: number): string {
  return `${stage}:${firstSeq}`;
}
