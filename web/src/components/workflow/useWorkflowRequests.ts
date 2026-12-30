import { useCallback, useEffect, useRef, useState } from "react";
import type { MutableRefObject } from "react";
import { getWorkflowRequestDetail, getWorkflowRequests } from "../../api/client";
import type { WorkflowRequestDetail } from "../../api/types";
import { onPageChange } from "../../app/pageChanges";
import { LatestRequestGate } from "../../app/latestRequestGate";
import { textValue } from "../../app/shared";
import { useTaskCanvas } from "./useTaskCanvas";
import type { WorkflowRequest } from "./workflowProposalModel";

// Owned by a project-keyed workbench. Selection changes invalidate detail reads
// immediately; polling shares one timer and never stacks the same read.
export function useWorkflowRequests(projectId: string, reviewBusy: MutableRefObject<boolean>, fromList = "") {
  const [requests, setRequests] = useState<WorkflowRequest[]>([]);
  const [selectedId, setSelection] = useState(() => new URLSearchParams(window.location.search).get("request") || "");
  const selection = useRef(selectedId);
  const [detail, setDetail] = useState<WorkflowRequestDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState("");
  const [detailError, setDetailError] = useState("");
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
      const page = await getWorkflowRequests(projectId, controller.signal, true);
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
      if (listGate.current.isCurrent(ticket) && !controller.signal.aborted) setListError(String(reason));
    } finally {
      if (listGate.current.isCurrent(ticket)) { listFlight.current = null; setLoading(false); }
    }
  }, [projectId, setSelectedId]);

  const loadDetail = useCallback(async (force = true) => {
    if (reviewBusy.current || !projectId || !selectedId || selection.current !== selectedId) return;
    if (detailFlight.current && !force) return;
    detailFlight.current?.abort();
    const controller = new AbortController();
    detailFlight.current = controller;
    const ticket = detailGate.current.issue();
    const current = () => detailGate.current.isCurrent(ticket)
      && !controller.signal.aborted && selection.current === selectedId && !reviewBusy.current;
    try {
      const next = await getWorkflowRequestDetail(selectedId, projectId, controller.signal);
      if (!current()) return;
      if (textValue(next.result.request_id) !== selectedId) throw new Error("Workflow detail identity mismatch");
      const query = new URLSearchParams(window.location.search);
      const expectedRun = query.get("expected_run");
      if (expectedRun && query.get("request") === selectedId
        && expectedRun !== textValue(next.links.run_id || next.result.run_id)) {
        throw new Error("The linked run no longer matches this request. Select a workflow to review its current run.");
      }
      // A background poll may revoke approval, but cannot silently authorize a revised or restored PRD.
      const reviewId = next.prd_review_event_id || "";
      if (force || reviewedPrd.current === undefined) reviewedPrd.current = reviewId;
      setDetail(next);
      setDetailError(!next.lifecycle.submitted && !next.prd_blocker && reviewedPrd.current !== reviewId
        ? "PRD approval changed. Refresh and review the proposal before starting." : "");
    } catch (reason) {
      if (current()) { setDetail(null); setDetailError(String(reason)); }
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
    const refresh = () => {
      void loadRequests(false);
      void loadDetail(false);
    };
    const unsubscribe = onPageChange(projectId, "workflow",
      () => Promise.all([loadRequests(false), loadDetail(false)]),
      () => !!(listFlight.current || detailFlight.current || reviewBusy.current));
    const timer = window.setInterval(() => { if (!document.hidden) refresh(); }, preparing ? 1500 : selectedId ? 8000 : 30000);
    window.addEventListener("online", refresh);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
      window.removeEventListener("online", refresh);
    };
  }, [projectId, preparing, selectedId, loadRequests, loadDetail, reviewBusy]);

  return { requests, snapshotGraph: detailError ? undefined : snapshot, selectedId, setSelectedId, detail: currentDetail, loading,
    error: detailError || listError, loadRequests, loadDetail };
}
