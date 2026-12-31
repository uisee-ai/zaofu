import { useUiPreferences } from "../../app/UiPreferences";
import { loopReturn } from "../../lib/monitoringLinks";
import { Activity, ArrowDown, ArrowLeft, ArrowUp, ArrowUpDown, RefreshCw, Search, X } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";

import { getProjectTraces, getTraceDetail, getTraceEventRaw, getTraceSpans } from "../../api/client";
import type { RecentEvent, TraceDetail, TraceEventDetail, TraceSpanPage, TraceSummary } from "../../api/types";
import { useTraceRefresh } from "./useTraceRefresh";
import type { LiveState } from "../../app/sharedTypes";
import type { TraceViewerActions, TraceViewerResources } from "./TraceViewer";
import type { TraceInspectorTab } from "./TraceInspector";
import type { TraceSpanView } from "./TraceSpanViews";
import {
  errorMessage,
  formatDuration,
  formatTimestamp,
  mergeTraceEvents,
  mergeTraceRows,
  optionValues,
  persistTraceFilters,
  readInitialTraceFilters,
  readInitialSpanId,
  readInitialTraceId,
  traceDurationSeconds,
  traceIndex,
  defaultTraceFilters,
  type TraceSort,
  traceStatus,
  uniqueValues,
  writeTraceSelection,
  type TraceDurationFilter,
  type TraceFilters,
  type TraceStatusFilter,
} from "./traceModel";
import {
  resolveTraceViewerMode,
  type ResolvedTraceViewerMode,
  type TraceViewerMode,
} from "./traceSpanModel";

const TRACE_LIST_LIMIT = 50;
const TRACE_DETAIL_LIMIT = 80;
const TRACE_SPAN_LIMIT = 100;
const LazyTraceViewer = lazy(() => import("./TraceViewer").then((module) => ({
  default: module.TraceViewer,
})));

export function TracesPage({
  recentEvents = [],
  liveState,
  projectId,
}: {
  recentEvents?: RecentEvent[];
  liveState: LiveState;
  projectId: string;
}) {
  const { t: uiText, language } = useUiPreferences();
  const zh = language === "zh-CN";
  const [sort, setSort] = useState<TraceSort>("time");
  const [ascending, setAscending] = useState(false);
  const back = loopReturn(projectId, new URLSearchParams(window.location.search));
  const sourceTask = back ? new URLSearchParams(back).get("task") : "";
  const [filters, setFilters] = useState<TraceFilters>(readInitialTraceFilters);
  const [remoteFilters, setRemoteFilters] = useState<boolean>();
  const [search, setSearch] = useState(() => ({task: filters.task, role: filters.role, query: filters.query, category: filters.category}));
  const searchKey = JSON.stringify(search);
  useEffect(() => {
    if (!remoteFilters) return;
    const timer = window.setTimeout(() => {
      const next = {task: filters.task, role: filters.role, query: filters.query, category: filters.category};
      if (JSON.stringify(next) !== searchKey) {
        setHistory(null);
        setSearch(next);
      }
    }, 240);
    return () => clearTimeout(timer);
  }, [filters.task, filters.role, filters.query, filters.category, remoteFilters, searchKey]);
  const origin = new URLSearchParams(location.search);
  const [anchor, setAnchor] = useState(origin.get("focus_event") || "");
  const terminal = origin.get("from_attempt_event") || "";
  const [rows, setRows] = useState<TraceSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [selectedTraceId, setSelectedTraceId] = useState(readInitialTraceId);
  const [detail, setDetail] = useState<TraceDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(() => Boolean(readInitialTraceId()));
  const [detailError, setDetailError] = useState("");
  const [earlierLoading, setEarlierLoading] = useState(false);
  const [earlierError, setEarlierError] = useState("");
  const [spanPage, setSpanPage] = useState<TraceSpanPage | null>(null);
  const [spanLoading, setSpanLoading] = useState(() => Boolean(readInitialTraceId()));
  const [spanError, setSpanError] = useState("");
  const [earlierSpansLoading, setEarlierSpansLoading] = useState(false);
  const [earlierSpansError, setEarlierSpansError] = useState("");
  const [viewerMode, setViewerMode] = useState<TraceViewerMode>(() => anchor ? "events" : readInitialSpanId() || terminal ? "spans" : "auto");
  const [spanView, setSpanView] = useState<TraceSpanView>(terminal ? "waterfall" : "tree");
  const [selectedSpanId, setSelectedSpanId] = useState(() => terminal ? "" : readInitialSpanId());
  const [selectedStageId, setSelectedStageId] = useState("");
  const [selectedEventId, setSelectedEventId] = useState(anchor);
  const [inspectorTab, setInspectorTab] = useState<TraceInspectorTab>("overview");
  const [rawDetail, setRawDetail] = useState<TraceEventDetail | null>(null);
  const [rawLoading, setRawLoading] = useState(false);
  const [rawError, setRawError] = useState("");
  const [sourceSeq, setSourceSeq] = useState(0);
  const revision = useTraceRefresh(projectId, recentEvents, liveState,
    listLoading || detailLoading || spanLoading || loadingMore || earlierLoading || earlierSpansLoading, sourceSeq);
  // Preserve older pages as one snapshot without freezing an open trace's live detail.
  const [history, setHistory] = useState<{ project: string; revision: number } | null>(null);
  const browsing = history?.project === projectId;
  const listRevision = browsing ? history.revision : revision;
  const listScopeRef = useRef(projectId);
  const detailScopeRef = useRef(`${projectId}::${selectedTraceId}`);
  listScopeRef.current = `${projectId}::${listRevision}::${searchKey}`;
  detailScopeRef.current = `${projectId}::${selectedTraceId}::${revision}`;
  const eventScope = useRef("");
  eventScope.current = anchor;
  const loadedProject = useRef("");
  const loadedDetail = useRef("");
  const loadedSpans = useRef("");

  useEffect(() => {
    let cancelled = false;
    if (browsing) return;
    if (loadedProject.current !== projectId) { setRows([]); setSourceSeq(0); setHistory(null); }
    loadedProject.current = projectId;
    setListLoading(true);
    setListError("");
    setHasMore(false);
    setNextCursor(null);
    setLoadingMore(false);
    if (!projectId) return undefined;
    void getProjectTraces(projectId, { limit: TRACE_LIST_LIMIT, ...search })
      .then((page) => {
        if (cancelled) return;
        setRemoteFilters(Boolean(page.membership_filters));
        setRows(page.items.slice(0, TRACE_LIST_LIMIT));
        setSourceSeq(page.as_of_seq);
        setHasMore(page.has_more);
        setNextCursor(page.next_cursor);
      })
      .catch((error: unknown) => {
        if (!cancelled) setListError(errorMessage(error));
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, listRevision, browsing, searchKey]);

  useEffect(() => {
    if (!selectedTraceId || !projectId) {
      setDetail(null);
      setDetailError("");
      setDetailLoading(Boolean(selectedTraceId));
      return undefined;
    }
    let cancelled = false;
    const scope = JSON.stringify([projectId,selectedTraceId,anchor]);
    if (loadedDetail.current !== scope) setDetail(null);
    loadedDetail.current = scope;
    setDetailLoading(true);
    setDetailError("");
    setEarlierLoading(false);
    setEarlierError("");
    void getTraceDetail(selectedTraceId, projectId, { limit: TRACE_DETAIL_LIMIT, eventId: anchor })
      .then((value) => {
        if (value.trace_id !== selectedTraceId) throw Error("Trace identity mismatch");
        if (!cancelled) setDetail(value);
      })
      .catch((error: unknown) => {
        if (!cancelled) setDetailError(errorMessage(error));
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, selectedTraceId, revision, anchor]);

  useEffect(() => {
    if (!selectedTraceId || !projectId) {
      setSpanPage(null);
      setSpanError("");
      setSpanLoading(Boolean(selectedTraceId));
      setEarlierSpansLoading(false);
      setEarlierSpansError("");
      return undefined;
    }
    let cancelled = false;
    const scope = `${projectId}::${selectedTraceId}`;
    const newTrace = loadedSpans.current !== scope;
    if (newTrace) setSpanPage(null);
    loadedSpans.current = scope;
    setSpanLoading(true);
    setSpanError("");
    setEarlierSpansLoading(false);
    setEarlierSpansError("");
    const focusedSpanId = selectedSpanId;
    void getTraceSpans(selectedTraceId, projectId, {
      limit: TRACE_SPAN_LIMIT,
      spanId: focusedSpanId || undefined,
      eventId: terminal, taskId: origin.get("from_task") || undefined,
    })
      .then((value) => {
        if (cancelled) return;
        if (value.trace_id !== selectedTraceId) throw Error("Trace identity mismatch");
        if (newTrace && value.items.some(item => item.last_seq != null)) setSpanView("waterfall");
        const focused = value.focused_item;
        setSpanPage(focused && !value.items.some((span) => span.span_id === focused.span_id)
          ? { ...value, items: [...value.items, focused] }
          : value);
      })
      .catch((error: unknown) => {
        if (!cancelled) setSpanError(errorMessage(error));
      })
      .finally(() => {
        if (!cancelled) setSpanLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, selectedTraceId, revision]);

  const resolvedViewerMode = resolveTraceViewerMode(viewerMode, spanLoading, detailLoading, spanPage, detail);
  useEffect(() => {
    if (resolvedViewerMode !== "spans" || !spanPage?.items.length || !selectedTraceId) return;
    const origin = new URLSearchParams(window.location.search);
    let firstSpanId = spanPage.items[0].span_id;
    if (terminal) {
      const linked = spanPage.items.filter(span => span.trace_id === selectedTraceId && span.kind === "task.attempt"
          && span.task_id === origin.get("from_task") && span.source_event_ids.at(-1) === terminal);
      if (origin.get("from_expected_run") !== selectedTraceId || linked.length !== 1
        || (origin.get("span_id") && origin.get("span_id") !== linked[0].span_id)
        || (linked[0].last_seq!=null && spanPage.focused_item !== undefined && spanPage.focused_item?.span_id !== linked[0].span_id)
        || (selectedSpanId && selectedSpanId !== linked[0].span_id)) return;
      firstSpanId = linked[0].span_id;
    }
    if (selectedSpanId) return;
    setSelectedSpanId(firstSpanId);
    writeTraceSelection(selectedTraceId, firstSpanId);
  }, [resolvedViewerMode, selectedSpanId, selectedTraceId, spanPage, terminal]);

  const selectedSpan = useMemo(
    () => spanPage?.items.find((span) => span.span_id === selectedSpanId) ?? null,
    [selectedSpanId, spanPage?.items],
  );

  const selectedEvent = useMemo(
    () => detail?.timeline.find((event) => event.id === selectedEventId) ?? null,
    [detail?.timeline, selectedEventId],
  );
  const selectedEventHasRaw = Boolean(selectedEvent?.id && selectedEvent.has_raw !== false);
  const rawEventId = resolvedViewerMode === "spans"
    ? (selectedSpan?.last_seq ? selectedSpan.source_event_ids.at(-1) : selectedSpan?.source_event_ids[0]) ?? ""
    : resolvedViewerMode === "events" && selectedEventHasRaw
      ? selectedEventId
      : "";

  useEffect(() => {
    if (!projectId || inspectorTab !== "raw" || !rawEventId) {
      setRawDetail(null);
      setRawError("");
      setRawLoading(false);
      return undefined;
    }
    let cancelled = false;
    setRawDetail(null);
    setRawLoading(true);
    setRawError("");
    void getTraceEventRaw(rawEventId, projectId)
      .then((value) => {
        if (value.event_id !== rawEventId || value.event.id !== rawEventId) throw Error("Event identity mismatch");
        if (!cancelled) setRawDetail(value);
      })
      .catch((error: unknown) => {
        if (!cancelled) setRawError(errorMessage(error));
      })
      .finally(() => {
        if (!cancelled) setRawLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [inspectorTab, projectId, rawEventId]);

  useEffect(() => {
    persistTraceFilters(filters);
  }, [filters]);

  useEffect(() => {
    if (!selectedTraceId) return undefined;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setSelectedTraceId("");
      setSelectedSpanId("");
      setSelectedStageId("");
      setSelectedEventId("");
      setInspectorTab("overview");
      writeTraceSelection("", "");
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [selectedTraceId]);

  const roles = useMemo(() => uniqueValues(rows.flatMap((row) => row.actors ?? [])), [rows]);
  const backends = useMemo(() => uniqueValues(rows.flatMap((row) => row.backends ?? [])), [rows]);
  const { visible: visibleRows, counts, maxDuration } = useMemo(
    () => traceIndex(rows, remoteFilters ? {...filters, task: "", role: "", query: ""} : filters, sort, ascending),
    [rows, filters, sort, ascending, remoteFilters],
  );
  const defaults = defaultTraceFilters();
  const filtered = (Object.keys(defaults) as (keyof TraceFilters)[]).some(k => filters[k] !== defaults[k]);

  const openTrace = (traceId: string) => {
    setAnchor("");
    setSelectedTraceId(traceId);
    setDetail(null);
    setDetailLoading(true);
    setSpanPage(null);
    setSpanLoading(true);
    setViewerMode("auto");
    setSpanView("tree");
    setSelectedSpanId("");
    setSelectedStageId("");
    setSelectedEventId("");
    setInspectorTab("overview");
    writeTraceSelection(traceId, "");
  };

  const closeTrace = () => {
    setSelectedTraceId("");
    setSelectedSpanId("");
    setSelectedStageId("");
    setSelectedEventId("");
    setInspectorTab("overview");
    writeTraceSelection("", "");
  };

  const selectViewerMode = (mode: ResolvedTraceViewerMode) => {
    setViewerMode(mode);
    setInspectorTab("overview");
    if (mode!=="events"){
      const params=new URLSearchParams(location.search);
      params.delete("focus_event");
      window.history.replaceState(null,"","?"+params);
    }else if(anchor){
      const params=new URLSearchParams(location.search);
      params.set("focus_event",anchor);
      window.history.replaceState(null,"","?"+params);
    }
    writeTraceSelection(selectedTraceId, mode === "spans" ? selectedSpanId : "");
  };

  const focusEvent = (eventId: string) => {
    setAnchor(eventId);
    setDetailLoading(eventId !== anchor);
    setViewerMode("events");
    setSelectedEventId(eventId);
    setInspectorTab("overview");
    const params = new URLSearchParams(location.search);
    if (eventId) params.set("focus_event", eventId);
    else params.delete("focus_event");
    window.history.replaceState(null, "", "?" + params);
  };

  const selectSpan = (spanId: string) => {
    const params = new URLSearchParams(location.search);
    params.delete("from_attempt_event");
    params.delete("focus_event");
    window.history.replaceState(null, "", "?" + params);
    setAnchor("");
    setSelectedSpanId(spanId);
    setSelectedStageId("");
    setSelectedEventId("");
    setInspectorTab("overview");
    writeTraceSelection(selectedTraceId, spanId);
  };

  const selectStage = (stageId: string) => {
    setSelectedStageId(stageId);
    setSelectedEventId("");
    setInspectorTab("overview");
    writeTraceSelection(selectedTraceId, "");
  };

  const selectEvent = (eventId: string) => {
    setSelectedEventId(eventId);
    setSelectedStageId("");
    setInspectorTab("overview");
    writeTraceSelection(selectedTraceId, "");
  };

  const loadMore = async () => {
    if (!nextCursor || loadingMore) return;
    const requestScope = listScopeRef.current;
    setLoadingMore(true);
    setListError("");
    try {
      const page = await getProjectTraces(projectId || undefined, {
        cursor: nextCursor,
        limit: TRACE_LIST_LIMIT, ...search,
      });
      if (listScopeRef.current !== requestScope) return;
      setHistory({ project: projectId, revision: listRevision });
      setRows((current) => mergeTraceRows(current, page.items));
      setHasMore(page.has_more);
      setNextCursor(page.next_cursor);
    } catch (error: unknown) {
      if (listScopeRef.current === requestScope) setListError(errorMessage(error));
    } finally {
      if (listScopeRef.current === requestScope) setLoadingMore(false);
    }
  };

  const loadEarlierEvents = async () => {
    if (!selectedTraceId || !detail?.next_cursor || earlierLoading || detailLoading) return;
    const traceId = selectedTraceId;
    const requestScope = `${projectId}::${traceId}::${revision}`;
    setEarlierLoading(true);
    setEarlierError("");
    try {
      const page = await getTraceDetail(traceId, projectId || undefined, {
        cursor: detail.next_cursor,
        limit: TRACE_DETAIL_LIMIT,
      });
      if (detailScopeRef.current !== requestScope || eventScope.current !== anchor) return;
      setDetail((current) => {
        if (current?.trace_id !== page.trace_id) return current;
        const timeline = mergeTraceEvents(page.timeline, current.timeline);
        return {
          ...current,
          first_seq: page.first_seq,
          first_ts: page.first_ts,
          has_more: page.has_more,
          next_cursor: page.next_cursor,
          timeline,
          truncated: timeline.length < current.event_count,
        };
      });
    } catch (error: unknown) {
      if (detailScopeRef.current === requestScope) setEarlierError(errorMessage(error));
    } finally {
      if (detailScopeRef.current === requestScope) setEarlierLoading(false);
    }
  };

  const loadEarlierSpans = async () => {
    if (!selectedTraceId || !spanPage?.next_cursor || earlierSpansLoading || spanLoading) return;
    const traceId = selectedTraceId;
    const requestScope = `${projectId}::${traceId}::${revision}`;
    setEarlierSpansLoading(true);
    setEarlierSpansError("");
    try {
      const page = await getTraceSpans(traceId, projectId || undefined, {
        cursor: spanPage.next_cursor,
        limit: TRACE_SPAN_LIMIT,
      });
      if (detailScopeRef.current !== requestScope) return;
      setSpanPage((current) => current?.trace_id === page.trace_id ? {
        ...current,
        has_more: page.has_more,
        items: mergeSpanRows(page.items, current.items),
        next_cursor: page.next_cursor,
      } : current);
    } catch (error: unknown) {
      if (detailScopeRef.current === requestScope) setEarlierSpansError(errorMessage(error));
    } finally {
      if (detailScopeRef.current === requestScope) setEarlierSpansLoading(false);
    }
  };

  const viewerResources: TraceViewerResources = {
    detail: { data: detail, error: detailError, loading: detailLoading },
    spans: { data: spanPage, error: spanError, loading: spanLoading },
    raw: { data: rawDetail, error: rawError, loading: rawLoading },
  };
  const viewerActions: TraceViewerActions = {
    close: closeTrace,
    loadEarlierEvents: () => void loadEarlierEvents(),
    loadEarlierSpans: () => void loadEarlierSpans(),
    selectEvent,
    focusEvent,
    selectInspectorTab: setInspectorTab,
    selectMode: selectViewerMode,
    selectSpan,
    selectSpanView: setSpanView,
    selectStage,
  };

  return (
    <div className="traces-page" data-testid="traces-page">
      <div
        aria-hidden={selectedTraceId ? true : undefined}
        className={`trace-index-context${selectedTraceId ? " trace-index-context-hidden" : ""}`}
      >
        {back && <a className="trace-return" href={back}><ArrowLeft size={14}/>{zh ? "返回循环" : "Back to loop"}</a>}
        <header className="traces-heading">
          <div>
            <h2>{zh ? "执行追踪" : "Execution traces"}</h2>
            <p className="muted">{zh ? "已加载" : "Loaded"} {rows.length} · {zh ? "当前匹配" : "Matching"} {visibleRows.length}
              {hasMore && (zh ? " · 统计仅包括已加载记录" : " · Counts cover loaded pages only")}</p>
          </div>
          <a className="icon-button" href={`?page=observability&obs_tab=operations&project=${encodeURIComponent(projectId)}`}><Activity size={14} /> {uiText("Operations")}</a>
        </header>

        {liveState !== "live" ? (
          <div className="trace-stream-notice" role="status">
            {uiText("Live updates are")} {liveState}{uiText(". The bounded trace index remains available.")}
          </div>
        ) : null}

        {browsing && <div className="trace-history" role="status">
          <span>{zh ? "正在查看历史快照，列表已暂停刷新" : "Browsing history · list updates paused"}</span>
          <button type="button" onClick={() => setHistory(null)}><RefreshCw size={13}/>{zh ? "回到最新" : "Return to latest"}</button>
        </div>}
        <div className="trace-facets" role="group" aria-label={zh ? "按状态筛选" : "Filter by status"}>
          {(Object.keys(counts) as TraceStatusFilter[]).map(status =>
            (counts[status] > 0 || filters.status === status || status === "all") &&
            <button key={status} type="button" aria-pressed={filters.status === status}
              onClick={() => setFilters({ ...filters, status })}>
              {uiText(status[0].toUpperCase() + status.slice(1))}<small>{counts[status]}</small>
            </button>
          )}
          {remoteFilters && <select className="trace-category" aria-label={zh?"追踪分类":"Trace category"}
            value={filters.category||""} onChange={e=>setFilters({...filters,category:e.target.value})}>
            <option value="">{zh?"全部来源":"All sources"}</option>
            <option value="trace">{zh?"独立追踪":"Explicit traces"}</option>
            <option value="task">{zh?"任务聚合":"Task aggregates"}</option>
            <option value="risk">{zh?"含失败或阻塞事件":"Contains failure or block"}</option>
          </select>}
          {sourceTask && <button type="button" aria-pressed={filters.task === sourceTask}
            onClick={() => setFilters({ ...filters, task: filters.task === sourceTask ? "" : sourceTask })}>
            {zh ? "来自循环" : "From Loop"} · {sourceTask}
          </button>}
          {filtered && <button type="button" className="trace-reset" onClick={() => setFilters(defaults)}>
            <X size={13}/>{zh ? "清空筛选" : "Clear filters"}</button>}
        </div>

        <TraceToolbar
          backends={backends}
          filters={filters}
          roles={roles}
          onChange={setFilters}
        />

        <section className="trace-index-panel" aria-busy={listLoading}>
          {listError ? <p className="trace-load-error" role="alert">{uiText("Trace index unavailable:")} {listError}</p> : null}
          {listLoading && !rows.length ? (
            <p className="trace-table-state muted">{uiText("Loading traces...")}</p>
          ) : visibleRows.length ? (
            <TraceTable sort={sort} ascending={ascending} setSort={value => {
              setAscending(value === sort && !ascending);
              setSort(value);
            }} maxDuration={maxDuration} rows={visibleRows} selectedTraceId={selectedTraceId} onOpen={openTrace} />
          ) : (
            <p className="trace-table-state muted">
              {hasMore ? (zh ? "已加载记录中没有匹配项，可继续加载更早的追踪。" : "No matches in loaded records. Load earlier traces to continue.")
                : rows.length ? uiText("No traces match the current filters.") : uiText("No traces recorded yet.")}
            </p>
          )}
          {hasMore && nextCursor ? (
            <div className="trace-load-more">
              <button className="icon-button" disabled={loadingMore} type="button" onClick={() => void loadMore()}>
                {loadingMore ? uiText("Loading...") : uiText("Load more")}
              </button>
            </div>
          ) : null}
        </section>
      </div>

      {selectedTraceId ? (
        <Suspense fallback={<section aria-label={`Trace ${selectedTraceId}`} className="trace-viewer-route-loading"><p className="muted">{uiText("Loading trace viewer…")}</p></section>}>
          <LazyTraceViewer
            projectId={projectId}
            actions={viewerActions}
            earlierError={earlierError}
            earlierLoading={earlierLoading}
            earlierSpansError={earlierSpansError}
            earlierSpansLoading={earlierSpansLoading}
            inspectorTab={inspectorTab}
            mode={resolvedViewerMode}
            rawEventId={rawEventId}
            resources={viewerResources}
            selection={{ eventId: selectedEventId, spanId: selectedSpanId, stageId: selectedStageId }}
            spanView={spanView}
            traceId={selectedTraceId}
          />
        </Suspense>
      ) : null}
    </div>
  );
}

function mergeSpanRows(earlier: TraceSpanPage["items"], current: TraceSpanPage["items"]): TraceSpanPage["items"] {
  const merged = new Map<string, TraceSpanPage["items"][number]>();
  for (const span of [...earlier, ...current]) merged.set(span.span_id, span);
  return [...merged.values()];
}

function TraceToolbar({
  backends,
  filters,
  onChange,
  roles,
}: {
  backends: string[];
  filters: TraceFilters;
  onChange: (filters: TraceFilters) => void;
  roles: string[];
}) {
  const { t: uiText, language } = useUiPreferences();
  const zh = language === "zh-CN";
  const moreActive = Boolean(filters.role || filters.backend);
  return (
    <div className="trace-toolbar" aria-label={uiText("Trace filters")}>
      {filters.task && <button className="trace-task-filter" type="button"
        aria-label={zh ? "移除任务筛选" : "Remove task filter"} title={filters.task}
        onClick={() => onChange({ ...filters, task: "" })}>
        {zh ? "任务" : "Task"}<code>{filters.task}</code><X size={13}/>
      </button>}
      <label className="trace-search-field">
        <Search aria-hidden="true" size={15} />
        <span className="sr-only">{uiText("Search traces")}</span>
        <input
          aria-label={uiText("Search traces")}
          placeholder={uiText("Search trace, task, actor")}
          type="search"
          value={filters.query}
          onChange={(event) => onChange({ ...filters, query: event.target.value })}
        />
      </label>
      <label className="trace-filter-field">
        <span>{uiText("Duration")}</span>
        <select
          aria-label={uiText("Trace duration")}
          value={filters.duration}
          onChange={(event) => onChange({ ...filters, duration: event.target.value as TraceDurationFilter })}
        >
          <option value="all">{uiText("All")}</option>
          <option value="short">{uiText("Under 1m")}</option>
          <option value="medium">{uiText("1–10m")}</option>
          <option value="long">{uiText("Over 10m")}</option>
          <option value="unknown">{uiText("Unknown")}</option>
        </select>
      </label>
      <details className="trace-more-filters" open={moreActive || undefined}>
        <summary>{uiText("More")}{moreActive ? " · 1+" : ""}</summary>
        <div className="trace-more-popover">
          <label>
            <span>{zh?"精确任务 ID":"Exact task ID"}</span>
            <input value={filters.task??""} onChange={e=>onChange({...filters,task:e.target.value})}/>
          </label>
          <label>
            <span>{uiText("Role / actor")}</span>
            <select
              aria-label={uiText("Trace role")}
              value={filters.role}
              onChange={(event) => onChange({ ...filters, role: event.target.value })}
            >
              <option value="">{uiText("All roles")}</option>
              {optionValues(roles, filters.role).map((role) => <option key={role} value={role}>{role}</option>)}
            </select>
          </label>
          <label>
            <span>{uiText("Backend")}</span>
            <select
              aria-label={uiText("Trace backend")}
              value={filters.backend}
              onChange={(event) => onChange({ ...filters, backend: event.target.value })}
            >
              <option value="">{uiText("All backends")}</option>
              {optionValues(backends, filters.backend).map((backend) => (
                <option key={backend} value={backend}>{backend}</option>
              ))}
            </select>
          </label>
        </div>
      </details>
    </div>
  );
}

function TraceTable({
  sort, ascending, setSort, maxDuration,
  onOpen,
  rows,
  selectedTraceId,
}: {
  onOpen: (traceId: string) => void;
  rows: TraceSummary[];
  selectedTraceId: string;
  sort: TraceSort;
  ascending: boolean;
  setSort: (sort: TraceSort) => void;
  maxDuration: number;
}) {
  const { t: uiText, language } = useUiPreferences();
  const zh = language === "zh-CN";
  const sortHeader = (value: TraceSort, label: string) => (
    <th aria-sort={sort === value ? ascending ? "ascending" : "descending" : "none"}>
      <button type="button" onClick={() => setSort(value)}>
        {label}{sort === value ? ascending ? <ArrowUp size={13}/> : <ArrowDown size={13}/> : <ArrowUpDown size={13}/>}
      </button>
    </th>
  );
  const list = (values?: string[], truncated?: boolean) => values?.length
    ? values.join(" · ") + (truncated ? " …" : "") : "—";
  return (
    <div className="trace-table-scroll">
      <table className="trace-table" aria-label={uiText("Trace index")}>
        <thead>
          <tr>
            <th>{uiText("Status")}</th>
            <th>{uiText("Trace / Task")}</th>
            <th>{zh ? "角色 / 后端" : "Role / Backend"}</th>
            {sortHeader("time", uiText("Started"))}
            {sortHeader("duration", uiText("Duration"))}
            <th>{uiText("Events")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const status = traceStatus(row);
            const seconds = traceDurationSeconds(row);
            return (
              <tr className={selectedTraceId === row.trace_id ? "selected" : ""} key={row.trace_id}
                onClick={event => {
                  if (!(event.target as Element).closest("button") && !window.getSelection()?.toString()) onOpen(row.trace_id);
                }}>
                <td><span className={`trace-status trace-status-${status}`}>{uiText(status)}</span></td>
                <td>
                  <button className="trace-id-link mono" title={row.trace_id} type="button" onClick={() => onOpen(row.trace_id)}>
                    {row.trace_id}
                  </button>
                  <span className="trace-task-label mono" title={row.task_ids?.join(", ")}>{row.task_ids?.length ? list(row.task_ids, row.task_ids_truncated) : uiText("No task")}</span>
                </td>
                <td>
                  <span title={row.actors?.join(", ")}>{list(row.actors, row.actors_truncated)}</span>
                  <span className="trace-task-label" title={row.backends?.join(", ")}>{list(row.backends, row.backends_truncated)}</span>
                </td>
                <td><time dateTime={row.first_ts} title={row.first_ts}>{formatTimestamp(row.first_ts)}</time></td>
                <td>
                  {seconds === null ? uiText("Unknown") : formatDuration(seconds)}
                  {seconds !== null && maxDuration > 0 && <div className="trace-duration-bar" aria-hidden="true">
                    <i className={status} style={{ width: `${seconds / maxDuration * 100}%` }} />
                  </div>}
                </td>
                <td>{row.event_count}<span className="trace-count-caption"> {uiText("Events")}</span></td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
