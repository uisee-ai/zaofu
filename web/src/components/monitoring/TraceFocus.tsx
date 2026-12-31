import { useEffect, useState } from "react";
import { ArrowUpRight, Crosshair } from "lucide-react";
import { getTraceDetail } from "../../api/client";
import type { TraceLifecycleSpan, TraceTimelineEvent } from "../../api/types";
import { intervals, time, ms, useLabels } from "./model";
import { TimeGrid, Zoom } from "./TimeGrid";
import "./monitor.css";

export function TraceFocus({
  spans,
  selected,
  select,
}: {
  spans: TraceLifecycleSpan[];
  selected?: TraceLifecycleSpan | null;
  select: (span: string) => void;
}) {
  const l = useLabels();
  const [taskOnly, focus] = useState(!!new URLSearchParams(location.search).get("from_attempt_event"));
  const [query, search] = useState("");
  const [zoom, scale] = useState(1);
  const [folded, fold] = useState<string[]>([]);
  const items = intervals(spans);
  const visible = items.filter(
    (a) =>
      (!taskOnly || !selected?.task_id || a.task === selected.task_id) &&
      (a.role + " " + a.task + " " + a.status).toLowerCase().includes(query.trim().toLowerCase()),
  );
  return (
    <div className="mo mo-water" role="group" aria-label={l("区间瀑布图", "Span waterfall")}>
      <div className="mo-tool">
        <button disabled={!selected?.task_id} aria-pressed={taskOnly} onClick={() => focus(!taskOnly)}>
          <Crosshair />
          {taskOnly ? l("当前任务", "This task") : l("整条追踪", "Entire trace")}
        </button>
        <label>
          <input
            type="search"
            value={query}
            placeholder={l("任务或角色", "Task or role")}
            onChange={(e) => search(e.target.value)}
          />
        </label>
        <Zoom zoom={zoom} change={scale} />
      </div>
      <TimeGrid
        items={visible}
        selected={items.find((s) => s.id === selected?.span_id)}
        zoom={zoom}
        expanded={folded}
        expand={(id) => fold(folded.includes(id) ? folded.filter((t) => t !== id) : [...folded, id])}
        waterfall
        choose={(a) => select(a.id)}
      />
    </div>
  );
}

export function Nearby({
  project,
  span,
  focus,
}: {
  project: string;
  span: TraceLifecycleSpan;
  focus: (id: string) => void;
}) {
  const l = useLabels();
  const [events, setEvents] = useState<TraceTimelineEvent[]>();
  const id = span.source_event_ids.at(-1);
  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    void getTraceDetail(span.trace_id, project, { eventId: id, limit: 5 })
      .then((page) => {
        if (cancelled) return;
        const valid =
          page.trace_id === span.trace_id && page.timeline.some((e) => e.id === id && e.seq === span.last_seq);
        setEvents(valid ? page.timeline : []);
      })
      .catch(() => {
        if (!cancelled) setEvents([]);
      });
    return () => {
      cancelled = true;
    };
  }, [project, span.trace_id, id, span.last_seq]);
  if (!id) return null;
  return (
    <div className="nearby">
      <strong>{l("结束事件附近", "Around terminal event")}</strong>
      <button onClick={() => focus(id)}>
        #{span.last_seq} <ArrowUpRight size={13} />
      </button>
      {events?.length === 0 ? <p>{l("当前窗口无法定位结束事件", "Terminal event unavailable")}</p> : null}
      {events?.map((e) => (
        <button key={e.seq} className={e.id === id ? "current" : ""} onClick={() => focus(e.id || "")}>
          <small>#{e.seq}</small>
          <span>{e.type}</span>
          <small>{time(ms(e.ts))}</small>
        </button>
      ))}
    </div>
  );
}
