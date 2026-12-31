import { onPageChange } from "../../app/pageChanges";
import { PlanPreviewOverlay } from "./PlanPreviewOverlay";
import { InboxQueueItem } from "./InboxQueueItem";
import { ScheduleNotices } from "../automations/ScheduleNotices";
import { useUiPreferences } from "../../app/UiPreferences";
import { formatDateTime } from "../../lib/uiPreferences";
import { LoadingStatus } from "../common/LoadingStatus";
import { NavigationReads, useListPosition } from "../../app/navigationReads";
import { useContext, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import {
  ArrowLeft,
  Bell,
  Check,
  CheckCheck,
  CheckCircle2,
  Eye,
  FileText,
  MailOpen,
  MessageSquare,
  RefreshCw,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { getOperatorInbox, getPlanPreview, postAction } from "../../api/client";
import type { OperatorInboxItem, OperatorInboxProjection, PlanPreview } from "../../api/types";
import { LatestRequestGate } from "../../app/latestRequestGate";
import { planEvidenceIncomplete, resolvePlanPreviewItem } from "./planReviewModel";
import { providerLabel } from "../workflow/ProviderRecoveryCard";
import { WorkflowWaits } from "../workflow/WorkflowWaits";
import { INBOX_VIEWS as VIEW_OPTIONS, inboxItemsForView, inboxStatusLabel, type InboxView } from "./inboxViewModel";

type InboxKindFilter = "all" | "plan_approval" | "approval";

const KIND_OPTIONS: Array<{ value: InboxKindFilter; label: string }> = [
  { value: "all", label: "All types" },
  { value: "plan_approval", label: "Plan Ready" },
  { value: "approval", label: "Approval" },
];

export function PlanApprovalPanel(props: { readOnly?: boolean; projectId: string; liveState?: string; autoOpenPlanId?: string | null; onInboxUpdate?: (inbox: OperatorInboxProjection | null) => void }) {
  return <OperatorInboxPanel key={props.projectId} {...props} />;
}

function OperatorInboxPanel(
  { projectId, liveState, autoOpenPlanId, onInboxUpdate, readOnly: sessionReadOnly = false }: { readOnly?: boolean; projectId: string; liveState?: string; autoOpenPlanId?: string | null; onInboxUpdate?: (inbox: OperatorInboxProjection | null) => void },
) {
  const { t, language } = useUiPreferences();
  const [mobileDetail, setMobileDetail] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const queueFocus = useRef<HTMLElement | null>(null);
  const detailPane = useRef<HTMLElement | null>(null);
  const reader = useContext(NavigationReads)?.inbox;
  const [inbox, setInbox] = useState<OperatorInboxProjection | null>(() => reader?.peek() ?? null);
  const [busy, setBusy] = useState<string>("");
  const [hasLoadedInbox, setHasLoadedInbox] = useState(false);
  const [inboxRefreshing, setInboxRefreshing] = useState(false);
  const [loadError, setLoadError] = useState("");
  // A directly linked review can accept draft text before the inbox arrives.
  // Rows from a previous visit must not grant actions during revalidation.
  const showingSnapshot = !!inbox && !hasLoadedInbox;
  const readOnly = sessionReadOnly || showingSnapshot || !!loadError;
  const [rejectReason, setRejectReason] = useState<Record<string, string>>({});
  const [previewEditing, setPreviewEditing] = useState(false);
  const [reviewBusy, setReviewBusy] = useState(false);
  const [preview, setPreview] = useState<PlanPreview | null>(null);
  const [previewItem, setPreviewItem] = useState<OperatorInboxItem | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [actionError, setActionError] = useState("");
  const [actionNotice, setActionNotice] = useState("");
  const [view, setView] = useState<InboxView>("decisions");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [kindFilter, setKindFilter] = useState<InboxKindFilter>("all");
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(80);
  const [selectedId, setSelectedId] = useState("");
  const [retainedReadId, setRetainedReadId] = useState("");
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const projectIdRef = useRef(projectId);
  const inboxRefreshInFlight = useRef(false);
  const inboxRequestGate = useRef(new LatestRequestGate());
  const inboxRequest = useRef<AbortController | null>(null);
  const previewRequestGate = useRef(new LatestRequestGate());
  const reconcilePreview = useRef<() => void>(() => undefined);
  const previewPolling = useRef(false);
  const previousLiveState = useRef(liveState);
  const readingItems = useRef(new Set<string>());
  const linkedPlanRead = useRef("");
  const updateCallback = useRef(onInboxUpdate);
  updateCallback.current = onInboxUpdate;
  const currentPreviewItem = resolvePlanPreviewItem(preview, inbox?.items || [], previewItem);
  const previewRequestId = preview?.requested_event_id || previewItem?.created_event_id || "";
  const boundPreviewItem = currentPreviewItem?.created_event_id === previewRequestId ? currentPreviewItem : null;
  const previewOwnerDecision = preview?.actions?.approve === "replan-approve"
    || currentPreviewItem?.owner_route === "plan_synth_owner_decision";

  const baseItems = useMemo(() => inboxItemsForView(inbox, view, retainedReadId), [inbox, view, retainedReadId]);
  const filteredItems = useMemo(() => {
    const normalizedQuery = query.trim().toLowerCase();
    return baseItems.filter((item) => {
      if (unreadOnly && !item.unread && item.id !== retainedReadId) return false;
      if (kindFilter !== "all" && item.kind !== kindFilter) return false;
      if (!normalizedQuery) return true;
      return itemSearchText(item).includes(normalizedQuery);
    });
  }, [baseItems, kindFilter, query, unreadOnly, retainedReadId]);
  const selectedItem = useMemo(
    () => filteredItems.find((item) => item.id === selectedId) ?? filteredItems[0] ?? null,
    [filteredItems, selectedId],
  );

  useEffect(() => { if (detailPane.current) detailPane.current.scrollTop = 0; }, [selectedItem?.id]);
  useEffect(() => { setMobileDetail(false); }, [view, kindFilter, query, unreadOnly]);

  useEffect(() => {
    if (!filteredItems.length) {
      if (selectedId) setSelectedId("");
      return;
    }
    if (!filteredItems.some((item) => item.id === selectedId)) {
      setSelectedId(filteredItems[0].id);
    }
  }, [filteredItems, selectedId]);

  useEffect(() => {
    projectIdRef.current = projectId;
    setMobileDetail(false);
    previewRequestGate.current.invalidate();
    setPreview(null);
    setPreviewItem(null);
    setPreviewLoading(false);
    setLoadError("");
    inboxRefreshInFlight.current = false;
  }, [projectId]);

  const refreshInbox = useCallback(async (force = false, reconcile = false) => {
    if (inboxRefreshInFlight.current && !force) return;
    inboxRequest.current?.abort();
    const controller = new AbortController();
    inboxRequest.current = controller;
    const ticket = inboxRequestGate.current.issue();
    const current = () => alive.current && inboxRequestGate.current.isCurrent(ticket) && !controller.signal.aborted;
    inboxRefreshInFlight.current = true;
    setInboxRefreshing(true);
    setLoadError("");
    try {
      if (force) reader?.invalidate();
      const inboxData = reader ? await reader.take() : await getOperatorInbox(projectId || undefined, controller.signal);
      if (current()) {
        setInbox(inboxData);
        if (reconcile) reconcilePreview.current();
        updateCallback.current?.(inboxData);
      }
    } catch (error) {
      if (current()) {
        setInbox(null);
        setLoadError(error instanceof Error ? error.message : String(error));
        updateCallback.current?.(null);
      }
    } finally {
      if (current()) {
        setHasLoadedInbox(true);
        setInboxRefreshing(false);
        inboxRefreshInFlight.current = false;
      }
    }
  }, [projectId, reader]);

  const refresh = useCallback(async () => {
    await refreshInbox(true);
  }, [projectId, refreshInbox]);

  useEffect(() => {
    void refreshInbox();
    const unsubscribe = onPageChange(projectId || "", "inbox",
      () => refreshInbox(false, true), () => inboxRefreshInFlight.current);
    const inboxTimer = setInterval(() => { if (!document.hidden) void refreshInbox(false, true); }, 15000);
    return () => {
      unsubscribe();
      clearInterval(inboxTimer);
      inboxRequestGate.current.invalidate();
      inboxRequest.current?.abort();
      inboxRefreshInFlight.current = false;
    };
  }, [projectId, refreshInbox]);

  useEffect(() => {
    const previous = previousLiveState.current;
    previousLiveState.current = liveState;
    if (liveState === "live" && (previous === "reconnecting" || previous === "degraded")) void refreshInbox(true, true);
  }, [liveState, refreshInbox]);

  const openPreview = async (planId: string, item?: OperatorInboxItem, editing = false) => {
    const ticket = previewRequestGate.current.issue();
    setPreview(null);
    setPreviewItem(item || null);
    setPreviewLoading(true);
    setPreviewEditing(editing);
    setReviewBusy(false);
    setActionError("");
    setActionNotice("");
    try {
      const result = await getPlanPreview(planId, projectId || undefined, true);
      if (previewRequestGate.current.isCurrent(ticket) && projectIdRef.current === projectId) setPreview(result);
    } catch (error) {
      if (previewRequestGate.current.isCurrent(ticket)) setActionError(String(error instanceof Error ? error.message : error));
    } finally {
      if (previewRequestGate.current.isCurrent(ticket)) setPreviewLoading(false);
    }
  };

  // Deep link `/?page=inbox&plan=<id>` (feishu Plan Ready card) → auto-open the
  // preview for that plan once on mount.
  useEffect(() => {
    if (autoOpenPlanId) void openPreview(autoOpenPlanId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
    return () => previewRequestGate.current.invalidate();
  }, [autoOpenPlanId, projectId]);

  const sameProject = () => alive.current && projectIdRef.current === projectId;
  const previewRefreshFor = (planId: string) => {
    const ticket = preview?.plan_id === planId ? previewRequestGate.current.issue() : null;
    const current = () => sameProject() && ticket !== null && previewRequestGate.current.isCurrent(ticket);
    return async () => {
      if (!current()) return;
      const updated = await getPlanPreview(planId, projectId || undefined, true);
      if (current()) setPreview(updated);
    };
  };

  reconcilePreview.current = () => {
    if (!preview || busy || reviewBusy || previewPolling.current) return;
    const ticket = previewRequestGate.current.issue();
    previewPolling.current = true;
    void getPlanPreview(preview.plan_id, projectId || undefined, true).then(updated => {
      if (sameProject() && previewRequestGate.current.isCurrent(ticket)) setPreview(updated);
    }).catch(error => {
      if (sameProject() && previewRequestGate.current.isCurrent(ticket)) {
        setPreview(null);
        setActionError(`预览已失效，请重新打开：${error instanceof Error ? error.message : String(error)}`);
      }
    }).finally(() => { previewPolling.current = false; });
  };

  const act = async (action: "plan-approve" | "plan-reject", planId: string, requestEventId?: string) => {
    if (readOnly) return;
    if (!requestEventId) {
      setActionError("The request is unavailable. Refresh Inbox before deciding.");
      return;
    }
    const actionKey = `${action}:${planId}`;
    const refreshPreview = previewRefreshFor(planId);
    setBusy(actionKey);
    setActionError("");
    setActionNotice("");
    try {
      if (action === "plan-approve" && !preview) {
        const current = await getPlanPreview(planId, projectId || undefined);
        if (!sameProject()) return;
        if (current.plan_id !== planId || current.requested_event_id !== requestEventId || current.status !== "pending") {
          setActionError("The request has changed. Refresh Inbox before deciding.");
          return;
        }
        if (planEvidenceIncomplete(current)) {
          await openPreview(planId);
          return;
        }
      }
      const payload: Record<string, unknown> = { plan_id: planId, request_event_id: requestEventId };
      if (action === "plan-reject") payload.reason = rejectReason[planId] || "";
      const result = await postAction(action, payload, projectId || undefined);
      if (!sameProject()) return;
      if (result.ok === false) setActionError(result.status === "stale_decision"
        ? t("This request is no longer pending. Your decision was not applied.")
        : result.reason || `${action} failed`);
      await refresh();
      await refreshPreview();
    } catch (error) {
      if (sameProject()) setActionError(error instanceof Error ? error.message : String(error));
    } finally {
      if (sameProject()) setBusy((current) => current === actionKey ? "" : current);
    }
  };

  const openPlanEditor = (plan: OperatorInboxItem) => {
    const planId = String(plan.plan_id || "");
    if (planId) void openPreview(planId, plan, true);
  };

  const actOnItem = async (item: OperatorInboxItem, action: string, reason = "") => {
    if (readOnly || !action) return;
    const actionKey = `${action}:${item.id}`;
    const refreshPreview = previewRefreshFor(String(item.plan_id || ""));
    setBusy(actionKey);
    setActionError("");
    setActionNotice("");
    try {
      const result = await postAction(action, inboxActionPayload(item, reason), projectId || undefined);
      if (!sameProject()) return;
      if (result.ok === false) setActionError(result.reason || `${action} failed`);
      await refresh();
      await refreshPreview();
    } catch (error) {
      if (sameProject()) setActionError(error instanceof Error ? error.message : String(error));
    } finally {
      if (sameProject()) setBusy((current) => current === actionKey ? "" : current);
    }
  };

  const markRead = async (item?: OperatorInboxItem, retainSelection = false) => {
    if (readOnly) return;
    if (item && (!item.unread || readingItems.current.has(item.id))) return;
    if (!item && busy) return;
    if (item) readingItems.current.add(item.id);
    else setBusy("read:all");
    setActionError("");
    if (unreadOnly) setRetainedReadId(item ? (retainSelection || item.id === selectedItem?.id ? item.id : "") : selectedItem?.id || "");
    try {
      const result = await postAction(item ? "inbox-item-read" : "inbox-all-read",
        item ? { item_id: item.id, read_version: item.read_version } : {
          items: (inbox?.pending || []).filter((entry) => entry.unread && entry.read_version)
            .map((entry) => ({ item_id: entry.id, read_version: entry.read_version })),
        }, projectId || undefined);
      if (!alive.current) return;
      if (result.ok === false) setActionError(result.reason || "Mark read failed");
      else await refresh();
    } catch (reason) {
      if (alive.current) setActionError(String(reason));
    } finally {
      if (item) readingItems.current.delete(item.id);
      else if (alive.current) setBusy("");
    }
  };

  useEffect(() => {
    if (readOnly || !autoOpenPlanId || linkedPlanRead.current === autoOpenPlanId || !inbox) return;
    const item = inbox.pending.find((entry) => entry.plan_id === autoOpenPlanId);
    if (!item) return;
    linkedPlanRead.current = autoOpenPlanId;
    if (item.unread) void markRead(item);
  }, [autoOpenPlanId, inbox, readOnly]);

  const moveSelection = useCallback((direction: 1 | -1) => {
    if (!filteredItems.length) return;
    const currentIndex = Math.max(0, filteredItems.findIndex((item) => item.id === (selectedItem?.id || selectedId)));
    const nextIndex = (currentIndex + direction + filteredItems.length) % filteredItems.length;
    setRetainedReadId("");
    setLimit(current => Math.max(current, nextIndex + 1));
    setSelectedId(filteredItems[nextIndex].id);
  }, [filteredItems, selectedId, selectedItem?.id]);

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    const target = event.target as HTMLElement | null;
    if (target?.tagName === "INPUT" || target?.tagName === "SELECT" || target?.tagName === "TEXTAREA") return;
    if (event.key === "j" || event.key === "ArrowDown") {
      event.preventDefault();
      moveSelection(1);
      return;
    }
    if (event.key === "k" || event.key === "ArrowUp") {
      event.preventDefault();
      moveSelection(-1);
      return;
    }
    if (!target?.closest("button, a, summary") && event.key === "Enter" && selectedItem?.kind === "plan_approval" && selectedItem.plan_id && selectedItem.preview?.available) {
      event.preventDefault();
      void openPreview(selectedItem.plan_id);
    }
  };

  const listRef = useListPosition("inbox:" + view, filteredItems.length > 0 && !query && !unreadOnly && kindFilter === "all");
  const initialLoading = !hasLoadedInbox && !inbox;
  const [waitId, setWaitId] = useState("");
  const waits = hasLoadedInbox && view === "decisions" && !query && kindFilter === "all" && !unreadOnly
    ? inbox?.workflow_waits : undefined;
  const activeWait = !selectedItem && waits?.length ? waits.find(w => w.event_id === waitId) ?? waits[0] : null;
  const pendingCount = inbox?.summary.action_required_pending ?? inbox?.pending.filter((item) => item.actionability === "human_required").length ?? 0;
  const unreadCount = inbox?.summary.unread ?? inbox?.items.filter((item) => item.unread).length ?? 0;

  const renderRow = (item: OperatorInboxItem, detail = false) => (
    <InboxRow
      key={item.id}
      item={item}
      detail={detail}
      projectId={projectId}
      selected={item.id === selectedItem?.id}
      busy={readOnly ? "read-only" : busy}
      rejectReason={rejectReason[inboxItemReasonKey(item)] || ""}
      onRejectReason={(value) => {
        const reasonKey = inboxItemReasonKey(item);
        setRejectReason((current) => ({ ...current, [reasonKey]: value }));
      }}
      onSelect={() => { if (selectedItem?.id !== item.id) setRetainedReadId(""); queueFocus.current = document.activeElement as HTMLElement; setSelectedId(item.id); setMobileDetail(true); if (item.unread) void markRead(item, true); if (window.matchMedia("(max-width: 760px)").matches) requestAnimationFrame(() => detailPane.current?.focus()); }}
      onRead={() => {
        setSelectedId(item.id);
        void markRead(item, true);
      }}
      onPreview={() => item.plan_id && void openPreview(String(item.plan_id), item)}
      onApprove={() => item.plan_id && void act("plan-approve", String(item.plan_id), item.created_event_id)}
      onReject={() => item.plan_id && void act("plan-reject", String(item.plan_id), item.created_event_id)}
      onRepair={() => openPlanEditor(item)}
      onAction={(action) => void actOnItem(item, action)}
    />
  );

  return (
    <section
      className={`panel plan-approval-panel operator-inbox-panel ${mobileDetail ? "inbox-show-detail" : ""}`}
      data-testid="plan-approval-panel"
      tabIndex={0}
      onKeyDown={handleKeyDown}
    >
      <div className="inbox-workspace-grid">
      <div className="inbox-queue">
      <div className="plan-approval-head operator-inbox-head">
        <div className="inbox-title-row"><h3>{t("Inbox")}</h3>{!initialLoading && inbox && !activeWait && <span className="inbox-pending-count" title={`${pendingCount} ${t("pending decisions")}`}>{pendingCount}</span>}
          <label className="inbox-unread-toggle"><input type="checkbox" checked={unreadOnly} onChange={event => { setRetainedReadId(""); setUnreadOnly(event.target.checked); }} /> {t("Unread")}</label>
          <button type="button" className="inbox-header-control" aria-label={t("Mark all read")} title={t("Mark all as read")} disabled={readOnly || Boolean(busy) || !unreadCount} onClick={() => void markRead()}><CheckCheck size={15} aria-hidden="true" /></button>
          <button type="button" className={`inbox-header-control ${query || kindFilter !== "all" ? "active" : ""}`} aria-label={t("Search inbox")} aria-expanded={searchOpen} onClick={() => setSearchOpen(!searchOpen)}><Search size={15} aria-hidden="true" /></button>
          <button type="button" className="inbox-header-control" aria-label={t("Refresh")} onClick={() => void refresh()} disabled={inboxRefreshing}><RefreshCw size={15} aria-hidden="true" /></button>
        </div>
          <div className="operator-inbox-mode" aria-label={t("Inbox display view")}>
            {VIEW_OPTIONS.filter(option => ["decisions", "resolved"].includes(option.value)).map((option) => (
              <button
                key={option.value}
                type="button"
                className={view === option.value ? "active" : ""}
                aria-pressed={view === option.value}
                onClick={() => { setRetainedReadId(""); setView(option.value); }}
              >
                {t(option.label)}
              </button>
            ))}
            {!readOnly && <ScheduleNotices project={projectId} />}
          </div>
        {searchOpen && <div className="operator-inbox-tools">
          <label className="operator-inbox-search">
            <Search size={14} aria-hidden="true" />
            <input
              value={query}
              aria-label={t("Search inbox")}
              placeholder={t("Search")}
              onChange={(event) => { setRetainedReadId(""); setQuery(event.target.value); }}
            />
          </label>
          <label className="operator-inbox-filter">
            <SlidersHorizontal size={14} aria-hidden="true" />
            <select
              value={kindFilter}
              aria-label={t("Inbox kind")}
              onChange={(event) => { setRetainedReadId(""); setKindFilter(event.target.value as InboxKindFilter); }}
            >
              {KIND_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>{t(option.label)}</option>
              ))}
            </select>
          </label>
        </div>}
      </div>

      {selectedItem && <WorkflowWaits projectId={projectId} waits={waits} />}
      {!preview && actionError ? <p className="error plan-approval-error">{actionError}</p> : null}
      {actionNotice ? <p className="muted plan-approval-notice">{actionNotice}</p> : null}
      {loadError ? <p className="error plan-approval-error">{t("Inbox refresh failed:")} {loadError}</p> : null}

      {initialLoading ? (
        <LoadingStatus>{t("Loading inbox...")}</LoadingStatus>
      ) : loadError && !inbox ? null : activeWait ? (
        <div className="operator-inbox-list wf-wait-list">
          {waits?.map(wait => (
            <button key={wait.event_id} type="button" aria-pressed={activeWait.event_id === wait.event_id}
              onClick={() => { setWaitId(wait.event_id); setMobileDetail(true); }}>
              <strong>{wait.provider ? providerLabel(wait.provider, language === "zh-CN") : t("Workflow blocker")}</strong>
              <small>{wait.provider ? wait.provider.backend : wait.task_id || wait.run_id}</small>
              <span>{wait.provider ? wait.provider.members.map(m => m.instance_id).join(" · ") : wait.reason}</span>
            </button>
          ))}
        </div>
      ) : filteredItems.length === 0 ? (
        <p className="muted plan-approval-empty operator-inbox-empty">
          {t(query || kindFilter !== "all" ? "No matching inbox items." : "No inbox items in this view.")}
        </p>
      ) : (
        <div ref={listRef} className="operator-inbox-list" role="list" aria-busy={!hasLoadedInbox} aria-label={t("Operator inbox items")}>
          {filteredItems.slice(0, limit).map((item) => renderRow(item))}
          {filteredItems.length > limit && <div role="listitem">
            <button type="button" className="workbench-control" onClick={() => setLimit(limit + 80)}>
              {t("Load more")} · {filteredItems.length - limit}
            </button>
          </div>}
        </div>
      )}

      </div>
      <aside className="inbox-reading-pane" ref={detailPane} tabIndex={-1} aria-label={t("Inbox")}>
        <button type="button" className="workbench-control inbox-back" onClick={() => { setMobileDetail(false); requestAnimationFrame(() => queueFocus.current?.focus()); }}><ArrowLeft size={15} />{t("Back to inbox")}</button>
        {selectedItem ? renderRow(selectedItem, true) : activeWait ? (
          <WorkflowWaits projectId={projectId} waits={[activeWait]} />
        ) : <div className="inbox-reader-empty"><Bell size={26} /><p>{t("Select an item to read its details.")}</p></div>}
      </aside>
      </div>
      {preview || previewLoading ? (
        <PlanPreviewOverlay
          projectId={projectId}
          readOnly={readOnly}
          preview={preview}
          actionError={actionError}
          loading={previewLoading}
          busy={busy}
          rejectReason={preview ? rejectReason[preview.plan_id] || "" : ""}
          onRejectReason={(value) => {
            if (!preview) return;
            setRejectReason((current) => ({ ...current, [preview.plan_id]: value }));
          }}
          editing={previewEditing}
          onRead={() => setPreviewEditing(false)}
          reviewBusy={reviewBusy}
          onReviewBusy={setReviewBusy}
          onApplied={async () => {
            if (!preview) return;
            await openPreview(preview.plan_id, currentPreviewItem || undefined, true);
            await refreshInbox();
          }}
          onClose={() => {
            previewRequestGate.current.invalidate();
            setPreviewLoading(false);
            setPreview(null);
            setPreviewItem(null);
          }}
          onApprove={() => {
            if (!preview) return;
            if (previewOwnerDecision) {
              if (boundPreviewItem) void actOnItem(boundPreviewItem, "replan-approve");
            } else {
              void act("plan-approve", preview.plan_id, previewRequestId);
            }
          }}
          onReject={() => {
            if (!preview) return;
            if (previewOwnerDecision) {
              if (boundPreviewItem) void actOnItem(boundPreviewItem, "replan-reject", rejectReason[preview.plan_id] || "");
            } else {
              void act("plan-reject", preview.plan_id, previewRequestId);
            }
          }}
          onRepair={() => setPreviewEditing(true)}
          ownerDecision={previewOwnerDecision}
          decisionReady={previewOwnerDecision
            ? Boolean(boundPreviewItem?.proposal_ref && boundPreviewItem?.eval_ref)
            : Boolean(previewRequestId)}
          actionKey={currentPreviewItem?.id || preview?.plan_id || ""}
        />
      ) : null}
    </section>
  );
}

function InboxRow({
  item,
  detail,
  projectId,
  selected,
  busy,
  rejectReason,
  onRejectReason,
  onSelect,
  onRead,
  onPreview,
  onApprove,
  onReject,
  onRepair,
  onAction,
}: {
  item: OperatorInboxItem;
  detail: boolean;
  projectId: string;
  selected: boolean;
  busy: string;
  rejectReason: string;
  onRejectReason: (value: string) => void;
  onSelect: () => void;
  onRead: () => void;
  onPreview: () => void;
  onApprove: () => void;
  onReject: () => void;
  onRepair: () => void;
  onAction: (action: string) => void;
}) {
  const { t, language } = useUiPreferences();
  const Icon = kindIcon(item.kind);
  const disabled = Boolean(busy);
  const kind = item.kind === "plan_approval" && item.status !== "pending"
    ? (language === "zh-CN" ? "计划审批" : "Plan review") : t(kindLabel(item.kind));
  if (!detail) return <InboxQueueItem item={item} selected={selected} kind={kind} primaryRef={item.source_role==="agent" || item.source_role==="channel" ? "" : inboxItemPrimaryRef(item)} onSelect={onSelect} onRead={onRead} disabled={disabled} />;
  return (
    <article
      className={`operator-inbox-row inbox-reading-card ${selected ? "selected" : ""} ${item.status === "pending" ? "pending" : "resolved"}`}
      data-testid={item.kind === "plan_approval" ? "approval-card" : "operator-inbox-row"}
      role="listitem"
    >
      {selected && item.unread === true && <button type="button" className="inbox-detail-read" aria-label={t("Mark read")} title={t("Mark as read")} disabled={disabled} onClick={onRead}><MailOpen size={15} aria-hidden="true" /></button>}
      <div className="operator-inbox-row-grid">
        <div className="operator-inbox-avatar" aria-hidden="true">
          <Icon size={17} />
          {item.unread === true ? <span className="operator-inbox-unread-dot" aria-label={t("Unread")} /> : null}
        </div>
        <div className="operator-inbox-row-main">
          <div className="operator-inbox-title-line">
            <span className="operator-inbox-kind">{kind}</span>
            <strong className="operator-inbox-title">{item.kind === "plan_approval" && item.title === "Plan Ready" ? kind : item.title || kind}</strong>
            <span className={`badge ${item.status === "pending" ? "badge-warn" : ""}`}>{t(inboxStatusLabel(item))}</span>
            <time className="muted">{formatDateTime(item.resolved_ts || item.created_ts)}</time>
          </div>
          <p>{item.summary || inboxItemPrimaryRef(item) || "Operator action requested."}</p>
          {item.verification_required && item.status === "pending" ? (
            <p className="muted">{t("Review the original context to determine the available action.")}</p>
          ) : null}
          {item.reject_reason && <p><strong>{t("Rejection reason")}</strong>　{item.reject_reason}</p>}
          {item.resolved_event_id && <small className="muted">{language === "zh-CN" ? "回执" : "Receipt"} · {item.resolved_event_id}</small>}
          {item.resolution ? <p>{t("Decision result")}: {item.resolution}</p> : null}
          {item.execution_status ? <p>{language === "zh-CN"
            ? `${item.execution_status === "running" ? "执行已启动。" : "启动请求已提交。"}授权通过不代表任务完成，请在工作流中查看最新结果。`
            : `${item.execution_status === "running" ? "Execution started." : "Launch request submitted."} Approval authorizes execution. Check Workflow for the latest result.`}</p> : null}
          <details className="operator-inbox-source"><summary>{t("Source and records")}</summary><div className="operator-inbox-meta-line">
            {inboxItemPrimaryRef(item) ? <span className="mono">{inboxItemPrimaryRef(item)}</span> : null}
            {item.stage_id ? <span>{t("stage")} {item.stage_id}</span> : null}
            {typeof item.task_count === "number" ? <span>{item.task_count} {t("tasks")}</span> : null}
            {item.trace_id ? <span>{t("trace")} {item.trace_id}</span> : null}
            {item.checkpoint_id ? <span>{t("checkpoint")} {item.checkpoint_id}</span> : null}
            {item.run_id ? <span>{t("run")} {item.run_id}</span> : null}
            {item.channel_id ? <span>{t("channel")} {item.channel_id}</span> : null}
            {item.thread_id ? <span>{t("thread")} {item.thread_id}</span> : null}
            {typeof item.revision === "number" ? <span>{t("revision")} {item.revision}</span> : null}
            {typeof item.question_count === "number" && item.question_count > 1 ? <span>{item.question_count} {t("questions")}</span> : null}
            {item.category ? <span>{categoryLabel(item.category)}</span> : null}
            {item.source_role ? <span>{sourceLabel(item.source_role)}</span> : null}
            {Number(item.dedupe_count || 0) > 1 ? <span>{item.dedupe_count} {t("grouped")}</span> : null}
          </div></details>
        </div>
      </div>
      {selected ? (
        <>
          {item.deep_link ? (
            <div className="operator-inbox-inline-actions">
              <a className="delivery-action-button" href={inboxDeepLink(item.deep_link, projectId)}>
                {item.deep_link_label || t("Open source")}
              </a>
            </div>
          ) : null}
          <InboxRowActions
            item={item}
            disabled={disabled}
            rejectReason={rejectReason}
            onRejectReason={onRejectReason}
            onPreview={onPreview}
            onApprove={onApprove}
            onReject={onReject}
            onRepair={onRepair}
            onAction={onAction}
          />
        </>
      ) : null}
    </article>
  );
}

function InboxRowActions({
  item,
  disabled,
  rejectReason,
  onRejectReason,
  onPreview,
  onApprove,
  onReject,
  onRepair,
  onAction,
}: {
  item: OperatorInboxItem;
  disabled: boolean;
  rejectReason: string;
  onRejectReason: (value: string) => void;
  onPreview: () => void;
  onApprove: () => void;
  onReject: () => void;
  onRepair: () => void;
  onAction: (action: string) => void;
}) {
  const { t } = useUiPreferences();
  if (item.status !== "pending") return null;
  if (item.owner_route === "plan_synth_owner_decision" && item.plan_id) {
    return (
      <div className="operator-inbox-inline-actions" onClick={(event) => event.stopPropagation()}>
        <button type="button" className="delivery-action-button" onClick={onPreview} disabled={disabled}>
          <Eye size={14} /> {item.preview?.available ? t("Review the candidate plan and reply") : t("Review questions and reply")}
        </button>
      </div>
    );
  }
  if (item.kind === "plan_approval") {
    return (
      <div className="operator-inbox-inline-actions" onClick={(event) => event.stopPropagation()}>
        <button type="button" className="delivery-action-button" onClick={onPreview} disabled={!item.preview?.available}>
          <Eye size={14} /> {t("Preview")}
        </button>
        <button type="button" className="delivery-action-button" onClick={onApprove} disabled={disabled}>
          <Check size={14} /> {t("Approve")}
        </button>
        <input
          className="operator-inbox-reject-input"
          disabled={disabled}
          value={rejectReason}
          aria-label={t("Reject reason")}
          placeholder={t("Reject reason")}
          onChange={(event) => onRejectReason(event.target.value)}
        />
        <button type="button" className="delivery-action-button" onClick={onReject} disabled={disabled || !rejectReason.trim()}>
          <X size={14} /> {t("Reject")}
        </button>
        <button type="button" className="delivery-action-button" onClick={onRepair} disabled={disabled}>
          <MessageSquare size={14} /> {t("Quote to edit")}
        </button>
      </div>
    );
  }

  const actions = (item.actions ?? [])
    .map((action) => ({
      action: typeof action.action === "string" ? action.action : "",
      label: typeof action.label === "string" ? action.label : "",
    }))
    .filter((action) => action.action && (item.actionability !== "informational" || action.action === "run-delivery-ack"));
  if (!actions.length) return null;

  return (
    <div className="operator-inbox-inline-actions" onClick={(event) => event.stopPropagation()}>
      {actions.map((action) => (
        <button
          key={action.action}
          type="button"
          className="delivery-action-button"
          onClick={() => onAction(action.action)}
          disabled={disabled}
        >
          <MessageSquare size={14} /> {t(action.label || action.action)}
        </button>
      ))}
    </div>
  );
}

function itemSearchText(item: OperatorInboxItem): string {
  return [
    item.id,
    item.kind,
    item.category,
    item.actionability,
    item.source_role,
    item.owner_route,
    item.group_key,
    item.status,
    item.title,
    item.summary,
    item.approval_ref,
    item.plan_id,
    item.stage_id,
    item.trace_id,
    item.pdd_id,
    item.decision_token,
    item.checkpoint_id,
    item.fingerprint,
    item.attention_id,
    item.question_id,
    item.channel_id,
    item.thread_id,
    item.asked_by,
    item.request_id,
    item.subject_type,
    item.conversation_id,
  ].filter(Boolean).join(" ").toLowerCase();
}

function inboxItemReasonKey(item: OperatorInboxItem): string {
  return String(item.plan_id || item.approval_ref || item.id);
}

function inboxItemActionKey(item: OperatorInboxItem): string {
  return String(item.plan_id || item.id);
}

function inboxItemPrimaryRef(item: OperatorInboxItem): string {
  return String(item.plan_id || item.decision_token || item.question_id || item.request_id || item.attention_id || item.approval_ref || item.id || "");
}

function inboxActionPayload(item: OperatorInboxItem, reason = ""): Record<string, unknown> {
  return {
    source: "operator-inbox",
    approval_ref: item.approval_ref,
    plan_id: item.plan_id,
    decision_token: item.decision_token,
    checkpoint_id: item.checkpoint_id,
    workflow_run_id: item.workflow_run_id,
    fanout_id: item.fanout_id,
    source_event_id: item.source_event_id,
    proposal_ref: item.proposal_ref,
    eval_ref: item.eval_ref,
    candidate_task_map_ref: item.candidate_task_map_ref,
    fingerprint: item.fingerprint,
    attention_id: item.attention_id,
    created_event_id: item.created_event_id,
    ...(reason.trim() ? { reason: reason.trim() } : {}),
  };
}

function kindLabel(kind: string): string {
  if (kind === "agent_question") return "Question";
  if (kind === "decision_receipt") return "Decision receipt";
  if (kind === "plan_approval") return "Plan Ready";
  if (kind === "approval") return "Approval";
  return kind.replace(/_/g, " ");
}

function categoryLabel(category: string): string {
  if (category === "action_required") return "Decision";
  if (category === "automation_diagnostic") return "Automation";
  if (category === "runtime_attention") return "Runtime";
  if (category === "notification") return "Notification";
  if (category === "resolved") return "Resolved";
  return category.replace(/_/g, " ");
}

function sourceLabel(source: string): string {
  if (source === "run_manager") return "Run Manager";
  if (source === "autoresearch") return "Autoresearch";
  if (source === "supervisor") return "Supervisor";
  if (source === "orchestrator") return "Orchestrator";
  if (source === "worker") return "Worker";
  if (source === "channel") return "Channel";
  if (source === "kanban_agent") return "zaofu agent";
  return source.replace(/_/g, " ");
}

function kindIcon(kind: string): LucideIcon {
  if (kind === "plan_approval") return FileText;
  if (kind === "approval") return CheckCircle2;
  return Bell;
}


function inboxDeepLink(value: string, projectId: string): string {
  const target = new URL(value, window.location.href);
  if (projectId) target.searchParams.set("project", projectId);
  if (/^https?:\/\//i.test(value)) return target.toString();
  return `${target.pathname}${target.search}${target.hash}`;
}
