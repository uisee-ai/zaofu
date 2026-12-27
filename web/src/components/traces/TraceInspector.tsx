import {useEffect,useState} from "react";
import {getTraceEventRaw} from "../../api/client";
import {useLabels} from "../monitoring/model";
import { useUiPreferences } from "../../app/UiPreferences";
import type {
  TraceEventDetail,
  TraceExecutionRouteStage,
  TraceLifecycleSpan,
  TraceTimelineEvent,
} from "../../api/types";
import { PreBlock } from "../../app/shared";
import { formatDuration, formatTimestamp, traceStatus } from "./traceModel";
import { spanDurationSeconds } from "./traceSpanModel";

export type TraceInspectorTab = "overview" | "raw";
export type TraceInspectorNode =
  | { kind: "span"; value: TraceLifecycleSpan }
  | { kind: "stage"; value: TraceExecutionRouteStage }
  | { kind: "event"; value: TraceTimelineEvent }
  | null;

export interface TraceRawState {
  data: TraceEventDetail | null;
  error: string;
  loading: boolean;
}

export function TraceInspector({
  project,
  context,
  node,
  onTabChange,
  rawEventId,
  rawState,
  tab,
}: {
  project?:string;
  context?: React.ReactNode;
  node: TraceInspectorNode;
  onTabChange: (tab: TraceInspectorTab) => void;
  rawEventId: string;
  rawState: TraceRawState;
  tab: TraceInspectorTab;
}) {
  const { t: uiText } = useUiPreferences();
  return (
    <aside aria-label={uiText("Trace inspector")} className="trace-inspector">
      <header className="trace-inspector-heading">
        <div>
          <span className="muted">{uiText("Inspector")}</span>
          <h4>{nodeLabel(node)}</h4>
        </div>
      </header>
      {tab==="overview"?context:null}
      <div aria-label={uiText("Inspector view")} className="trace-inspector-tabs" role="tablist">
        <button
          aria-controls="trace-inspector-overview"
          aria-selected={tab === "overview"}
          role="tab"
          type="button"
          onClick={() => onTabChange("overview")}
        >
          {uiText("Overview")}
        </button>
        <button
          aria-controls="trace-inspector-raw"
          aria-selected={tab === "raw"}
          disabled={!rawEventId}
          role="tab"
          type="button"
          onClick={() => onTabChange("raw")}
        >
          {uiText("Raw")}
        </button>
      </div>
      <div className="trace-inspector-body">
        {tab === "overview" ? (
          <div id="trace-inspector-overview" role="tabpanel">
            <TraceNodeOverview node={node} />
          </div>
        ) : (
          <div id="trace-inspector-raw" role="tabpanel">
            {project && node?.kind==="span" && node.value.last_seq && node.value.source_event_ids.length>=2?
              <SpanEvents key={JSON.stringify([project,node.value.span_id,rawEventId])} project={project} span={node.value} terminal={rawState}/>:
              <TraceRawEvidence eventId={rawEventId} state={rawState} />}
          </div>
        )}
      </div>
    </aside>
  );
}

function TraceNodeOverview({ node }: { node: TraceInspectorNode }) {
  const { t: uiText } = useUiPreferences();
  if (!node) {
    return <p className="trace-inspector-empty muted">{uiText("Select a span, stage, or event to inspect its evidence.")}</p>;
  }
  if (node.kind === "span") return <SpanOverview span={node.value} />;
  if (node.kind === "stage") return <StageOverview stage={node.value} />;
  return <EventOverview event={node.value} />;
}

function SpanOverview({ span }: { span: TraceLifecycleSpan }) {
  const { t: uiText } = useUiPreferences();
  const status = traceStatus({ status: span.status, last_type: "" });
  return (
    <div className="trace-inspector-overview">
      <InspectorStatus status={status} value={span.status} />
      <InspectorFacts facts={[
        ["Kind", span.kind],
        ["Duration", formatDuration(spanDurationSeconds(span))],
        ["Started", span.started_at ? formatTimestamp(span.started_at) : uiText("Unavailable")],
        ["Ended", span.ended_at ? formatTimestamp(span.ended_at) : uiText("Unavailable")],
        ["Source", span.source],
        ["Truth class", span.truth_class],
        ["Parent", span.parent_span_id || (span.provenance?.parent==="unobserved"?uiText("unobserved"):uiText("Root"))],
        ["Task", span.task_id || "—"],
        ["Actor", span.actor || "—"],
        ...(span.role ? [["Role",span.role] as [string,string]] : []),
        ["Backend", span.backend || "—"],
      ]} />
      {span.degraded ? (
        <p className="trace-coverage-note" role="status">
          {uiText("Degraded lifecycle evidence")}{span.degradation_reason ? `: ${span.degradation_reason}` : "."}
        </p>
      ) : null}
      <EvidenceList eventIds={span.source_event_ids} />
      {span.provenance && Object.keys(span.provenance).length ? (
        <section className="trace-inspector-section">
          <h5>{uiText("Provenance")}</h5>
          <PreBlock value={span.provenance} />
        </section>
      ) : null}
    </div>
  );
}

function StageOverview({ stage }: { stage: TraceExecutionRouteStage }) {
  const { t: uiText } = useUiPreferences();
  const status = traceStatus({ status: stage.status, last_type: "" });
  const duration = durationBetween(stage.first_ts, stage.last_ts);
  return (
    <div className="trace-inspector-overview">
      <InspectorStatus status={status} value={stage.status} />
      <InspectorFacts facts={[
        ["Duration", formatDuration(duration)],
        ["Started", formatTimestamp(stage.first_ts)],
        ["Ended", formatTimestamp(stage.last_ts)],
        ["Events", String(stage.event_count)],
        ["Failed events", String(stage.failed_count)],
        ["Execution", stage.parallel ? "Parallel" : "Sequential"],
      ]} />
      <ValueList label={uiText("Actors")} values={stage.actors} />
      <ValueList label={uiText("Tasks")} values={stage.task_ids} />
      <ValueList label={uiText("Event types")} values={stage.event_types} />
    </div>
  );
}

function EventOverview({ event }: { event: TraceTimelineEvent }) {
  const status = traceStatus({ status: event.status ?? "", last_type: event.type });
  return (
    <div className="trace-inspector-overview">
      <InspectorStatus status={status} value={event.status || "observed"} />
      <InspectorFacts facts={[
        ["Time", event.ts ? formatTimestamp(event.ts) : "Unknown"],
        ["Type", event.type],
        ["Actor", event.actor || "system"],
        ["Task", event.task_id || "—"],
        ["Sequence", event.seq == null ? "—" : String(event.seq)],
        ["Causation", event.causation_id || "—"],
        ["Correlation", event.correlation_id || "—"],
      ]} />
      {event.summary ? <p className="trace-event-summary">{event.summary}</p> : null}
    </div>
  );
}

function InspectorStatus({ status, value }: { status: string; value: string }) {
  const { t } = useUiPreferences();
  return <span className={`trace-status trace-status-${status}`}>{t(value)}</span>;
}

function InspectorFacts({ facts }: { facts: Array<[string, string]> }) {
  const { t } = useUiPreferences();
  return (
    <dl className="trace-inspector-facts">
      {facts.map(([label, value]) => (
        <div key={label}><dt>{t(label)}</dt><dd>{value}</dd></div>
      ))}
    </dl>
  );
}

function EvidenceList({ eventIds }: { eventIds: string[] }) {
  const { t: uiText } = useUiPreferences();
  return (
    <section className="trace-inspector-section">
      <h5>{uiText("Source evidence")}</h5>
      {eventIds.length ? (
        <ul className="trace-evidence-list">
          {eventIds.map((eventId) => <li className="mono" key={eventId}>{eventId}</li>)}
        </ul>
      ) : <p className="muted">{uiText("No source event links were recorded.")}</p>}
    </section>
  );
}

function ValueList({ label, values }: { label: string; values: string[] }) {
  const { t: uiText } = useUiPreferences();
  return (
    <section className="trace-inspector-section">
      <h5>{label}</h5>
      {values.length ? <p>{values.join(", ")}</p> : <p className="muted">{uiText("None recorded.")}</p>}
    </section>
  );
}

function TraceRawEvidence({ eventId, state }: { eventId: string; state: TraceRawState }) {
  const { t: uiText } = useUiPreferences();
  if (!eventId) return <p className="trace-inspector-empty muted">{uiText("Raw evidence is unavailable for this node.")}</p>;
  if (state.loading) return <p className="trace-inspector-empty muted">{uiText("Loading the redacted event record...")}</p>;
  if (state.error) return <p className="trace-load-error" role="alert">{uiText("Raw event unavailable:")} {state.error}</p>;
  if (!state.data) return null;
  return (
    <section className="trace-raw-panel">
      <div className="trace-raw-heading">
        <h5>{uiText("Event")} {state.data.event_id}</h5>
        <span className="muted">{uiText("redacted read-only")}</span>
      </div>
      <PreBlock value={state.data.event} />
    </section>
  );
}

function nodeLabel(node: TraceInspectorNode): string {
  if (!node) return "Nothing selected";
  if (node.kind === "span") return node.value.name || node.value.span_id;
  if (node.kind === "stage") return node.value.label || node.value.stage;
  return node.value.summary || node.value.type;
}

function durationBetween(first: string, last: string): number | null {
  const start = Date.parse(first);
  const end = Date.parse(last);
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? (end - start) / 1000 : null;
}

function SpanEvents({ project, span, terminal }: { project: string; span: TraceLifecycleSpan; terminal: TraceRawState }) {
  const l = useLabels();
  const [choice, select] = useState<"start" | "end" | "source">("end");
  const [loaded, setLoaded] = useState<TraceRawState & { id: string }>();
  const first = span.source_event_ids[0],
    last = span.source_event_ids.at(-1)!;
  const event = terminal.data?.event;
  const verified = event?.id === last && event.seq === span.last_seq && terminal.data?.event_id === last;
  const source = verified ? event.payload?.source_event_id : null;
  const run = verified ? event.payload?.workflow_run_id : null;
  const origin = typeof source === "string" && source !== first && source !== last && source.length <= 512 ? source : "";
  const id = choice === "start" ? first : choice === "source" && origin ? origin : last;
  const mismatch = l("无法核对事件与当前区间的关联", "Could not verify the event for this interval");
  const { first_seq, last_seq, trace_id, task_id } = span;
  useEffect(() => {
    if (id === last) return;
    let ignore = false;
    setLoaded(undefined);
    void getTraceEventRaw(id, project)
      .then((data) => {
        const e = data.event;
        if (data.event_id !== id || e.id !== id) throw Error(mismatch);
        if (id === first) {
          if (first_seq && first_seq !== e.seq) throw Error(mismatch);
        } else {
          const task = e.task_id || e.payload?.task_id;
          const trace = e.correlation_id || e.payload?.trace_id || (task ? "task:" + task : "");
          const sameRun = typeof run === "string" && run.length > 0 && run === e.payload?.workflow_run_id;
          const conflictingRun = Boolean(run && e.payload?.workflow_run_id && !sameRun);
          if (
            !task_id ||
            task !== task_id ||
            !e.seq ||
            !last_seq ||
            e.seq >= last_seq ||
            conflictingRun ||
            (!sameRun && trace !== trace_id)
          )
            throw Error(mismatch);
        }
        if (!ignore) setLoaded({ id, loading: false, error: "", data });
      })
      .catch(() => {
        if (!ignore) setLoaded({ id, loading: false, error: mismatch, data: null });
      });
    return () => {
      ignore = true;
    };
  }, [project, id, first, last, first_seq, last_seq, trace_id, task_id, run, mismatch]);
  const state =
    id === last
      ? terminal.data && !verified
        ? { loading: false, error: mismatch, data: null }
        : terminal
      : loaded?.id === id
        ? loaded
        : { loading: true, error: "", data: null };
  return (
    <>
      <div className="mo mo-switch">
        <button aria-pressed={id === first} onClick={() => select("start")}>
          {l("开始事件", "Start event")}
        </button>
        <button aria-pressed={id === last} onClick={() => select("end")}>
          {l("结束事件", "End event")}
        </button>
        {origin && task_id ? (
          <button aria-pressed={id === origin} onClick={() => select("source")}>
            {l("来源事件", "Source event")}
          </button>
        ) : null}
      </div>
      <TraceRawEvidence eventId={id} state={state} />
    </>
  );
}
