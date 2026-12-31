import { useCallback, useEffect, useRef, useState } from "react";
import type { MutableRefObject } from "react";
import { getWorkflowRequestDetail, getWorkflowRequests } from "../../api/client";
import type { WorkflowRequestDetail } from "../../api/types";
import { onPageChange } from "../../app/pageChanges";
import { LatestRequestGate } from "../../app/latestRequestGate";
import { textValue } from "../../app/shared";
import { useTaskCanvas, PREVIEW_MS } from "./useTaskCanvas";
import { usePlanText } from "./WorkflowExecutionPlan";
import type { WorkflowRequest } from "./workflowProposalModel";

const timedOut = Symbol("workflow read timeout");
const LONG_READ_MS = 30_000;

// Bound the entire read, including the response body. Only cancel this
// attempt. The outer signal still owns navigation and explicit refreshes.
async function readWithin<T>(owner: AbortSignal | undefined, ms: number, read: (signal: AbortSignal) => Promise<T>) {
  const deadline = new AbortController();
  const signal = owner ? AbortSignal.any([owner, deadline.signal]) : deadline.signal;
  const timer = window.setTimeout(() => deadline.abort(), ms);
  try {
    const value = await read(signal);
    signal.throwIfAborted();
    return value;
  } catch (error) {
    throw deadline.signal.aborted ? timedOut : error;
  } finally {
    window.clearTimeout(timer);
  }
}

// Owned by a project-keyed workbench. Selection changes invalidate detail reads
// immediately; polling shares one timer and never stacks the same read.
export function useWorkflowRequests(projectId: string, reviewBusy: MutableRefObject<boolean>, fromList = "") {
  const t = usePlanText();
  const [requests, setRequests] = useState<WorkflowRequest[]>([]);
  const [selectedId, setSelection] = useState(() => new URLSearchParams(window.location.search).get("request") || "");
  const selection = useRef(selectedId);
  const [detail, setDetail] = useState<WorkflowRequestDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | typeof timedOut>("");
  const [detailError, setDetailError] = useState<string | typeof timedOut>("");
  const listGate = useRef(new LatestRequestGate());
  const detailGate = useRef(new LatestRequestGate());
  const reviewedPrd = useRef<string | undefined>(undefined);
  const listFlight = useRef<AbortController | null>(null);
  const detailFlight = useRef<AbortController | null>(null);

  const setSelectedId = useCallback((id: string) => {
    if (selection.current === id) return;
    selection.current = id;
    reviewedPrd.current = undefined;
    detailGate.current.invalidate();
    detailFlight.current?.abort();
    detailFlight.current = null;
    reviewBusy.current = false;
    setDetail(null);
    setDetailError("");
    setSelection(id);
  }, [reviewBusy]);

  const loadRequests = useCallback(async (force = true) => {
    if (!projectId) { setLoading(false); return; }
    if (listFlight.current && !force) return;
    listFlight.current?.abort();
    const controller = new AbortController();
    listFlight.current = controller;
    const ticket = listGate.current.issue();
    try {
      const page = await readWithin(controller.signal, LONG_READ_MS, signal => getWorkflowRequests(projectId, signal, true));
      if (!listGate.current.isCurrent(ticket) || controller.signal.aborted) return;
      if (!Array.isArray(page.items)) throw new Error("Workflow list unavailable");
      setRequests(page.items);
      if (!page.items.some((item) => textValue(item.request_id) === selection.current)) {
        const query = new URLSearchParams(window.location.search);
        if (selection.current && query.get("request") === selection.current) {
          setListError("The linked workflow is unavailable. Choose a different request or refresh.");
          return;
        }
        const taskId = query.get("task") || "";
        const matches = taskId ? page.items.filter(item => textValue(item.task_id) === taskId) : [];
        const chosen = matches.find(item => ["running", "submitted"].includes(textValue(item.status))) ?? matches[0] ?? (!taskId && (query.has("graph") || query.has("node")) ? page.items[0] : undefined);
        setSelectedId(textValue(chosen?.request_id));
      }
      setListError("");
    } catch (reason) {
      if (listGate.current.isCurrent(ticket) && !controller.signal.aborted) setListError(reason === timedOut ? timedOut : String(reason));
    } finally {
      if (listGate.current.isCurrent(ticket)) { listFlight.current = null; setLoading(false); }
    }
  }, [projectId, setSelectedId]);

  const loadDetail = useCallback(async (force = true, intent: "sync" | "review" | "preparing" = "sync") => {
    if (reviewBusy.current || !projectId || !selectedId || selection.current !== selectedId) return;
    if (detailFlight.current && !force) return;
    detailFlight.current?.abort();
    const controller = new AbortController();
    detailFlight.current = controller;
    const ticket = detailGate.current.issue();
    const current = () => detailGate.current.isCurrent(ticket)
      && !controller.signal.aborted && selection.current === selectedId && !reviewBusy.current;
    try {
      const read = (signal: AbortSignal) => getWorkflowRequestDetail(selectedId, projectId, signal);
      let next: WorkflowRequestDetail;
      // Preparing already has a fast poll. Warn at the normal deadline, but
      // let its single in-flight request finish before starting another.
      const preparing = intent === "preparing";
      const warning = preparing ? window.setTimeout(() => {
        if (current()) setDetailError(timedOut);
      }, PREVIEW_MS) : undefined;
      try {
        next = await readWithin(controller.signal, preparing ? LONG_READ_MS : PREVIEW_MS, read);
      } catch (error) {
        if (error !== timedOut || !current()) throw error;
        // A timed-out preview must disappear. A verified view can retain its
        // selection and historical cursor, but becomes read-only during retry.
        setDetailError(timedOut);
        next = await readWithin(controller.signal, LONG_READ_MS, read);
      } finally {
        window.clearTimeout(warning);
      }
      if (!current()) return;
      if (textValue(next.result.request_id) !== selectedId) throw new Error("Workflow detail identity mismatch");
      const query = new URLSearchParams(window.location.search);
      const expectedRun = query.get("expected_run");
      if (expectedRun && query.get("request") === selectedId
        && expectedRun !== textValue(next.links.run_id || next.result.run_id)) {
        throw new Error("The linked run no longer matches this request. Select a workflow to review its current run.");
      }
      // Replacing an in-flight read after an action is not a user review.
      const reviewId = next.prd_review_event_id || "";
      if (intent === "review" || reviewedPrd.current === undefined) reviewedPrd.current = reviewId;
      setDetail(next);
      setDetailError(!next.lifecycle.submitted && !next.prd_blocker && reviewedPrd.current !== reviewId
        ? "PRD approval changed. Refresh and review the proposal before starting." : "");
    } catch (reason) {
      if (current()) {
        if (reason !== timedOut) setDetail(null);
        setDetailError(reason === timedOut ? timedOut : String(reason));
      }
    } finally {
      if (detailGate.current.isCurrent(ticket)) detailFlight.current = null;
    }
  }, [projectId, selectedId, reviewBusy]);

  useEffect(() => {
    void loadRequests(false);
    return () => {
      listGate.current.invalidate();
      detailGate.current.invalidate();
      listFlight.current?.abort();
      detailFlight.current?.abort();
      listFlight.current = null;
      detailFlight.current = null;
    };
  }, [loadRequests]);
  const currentDetail = textValue(detail?.result.request_id) === selectedId ? detail : null;
  const { waiting, snapshot } = useTaskCanvas(projectId, fromList === selectedId ? selectedId : "", currentDetail);
  useEffect(() => { if (!waiting) void loadDetail(false); }, [loadDetail, waiting]);
  const preparing = ["queued", "running"].includes(textValue(currentDetail?.operation?.queue_status));
  useEffect(() => {
    const refresh = () => Promise.all([
      loadRequests(false), loadDetail(false, preparing ? "preparing" : "sync"),
    ]);
    const unsubscribe = onPageChange(projectId, "workflow", refresh,
      () => !!(listFlight.current || detailFlight.current || reviewBusy.current));
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, preparing ? 1500 : selectedId ? PREVIEW_MS : LONG_READ_MS);
    window.addEventListener("online", refresh);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
      window.removeEventListener("online", refresh);
    };
  }, [projectId, preparing, selectedId, loadRequests, loadDetail, reviewBusy]);

  // Launch must never retry or reuse a previous approval after a timeout.
  async function recheckForStart() {
    try {
      return await readWithin(undefined, LONG_READ_MS, signal => getWorkflowRequestDetail(selectedId, projectId, signal));
    } catch (reason) {
      if (reason !== timedOut) throw reason;
      throw new Error(t("启动前核对超时，未提交。请重新审阅后再试。", "Pre-launch check timed out. Nothing was submitted. Review and try again."));
    }
  }

  const detailStale = detailError === timedOut;
  const error = detailStale
    ? currentDetail
      ? t("详情刷新超时，当前内容可能已过时。核对期间操作暂时停用。",
          "Refresh timed out. Details may be stale. Actions are paused until the details are verified.")
      : t("工作流详情读取超时，已隐藏旧数据。正在自动重试。", "Workflow details timed out. Old data is hidden. Retrying automatically.")
    : detailError || (listError === timedOut
      ? t("工作流列表读取超时，请刷新或等待自动重试。", "Workflow list timed out. Refresh or wait for an automatic retry.")
      : listError);
  return { requests, snapshotGraph: detailError ? undefined : snapshot, selectedId, setSelectedId, detail: currentDetail, loading,
    error, detailStale, loadRequests, loadDetail, recheckForStart };
}
