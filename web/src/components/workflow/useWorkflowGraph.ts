import { formatDateTime } from "../../lib/uiPreferences.js";
import { useCallback, useEffect, useRef, useState } from "react";
import type { RecentEvent } from "../../api/types";
import { LoopViewRefreshScheduler } from "../delivery-trace/loopViewRefreshScheduler";
import type { SdlcStructure, WorkflowGraphResult } from "./sdlcGraphModel";

// Reuse the page's event stream. Stable reads return 304 without replacing the
// graph object (and therefore without recomputing layout or losing selection).
export function useWorkflowGraph(projectId: string, requestId: string, revision: string,
  asOf: number, events: RecentEvent[], liveState: string, fullGraph = false) {
  const identity = JSON.stringify([projectId, requestId, revision, asOf, fullGraph]);
  const [state, setState] = useState<{ identity: string; graph: WorkflowGraphResult | null; error: string; syncing?: boolean; updatedAt: string }>({
    identity, graph: null, error: "", updatedAt: "",
  });
  const invalidate = useRef<(seq: number, force: boolean) => void>(() => {});
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const requireFullRef = useRef<() => void>(() => {});
  const refreshNow = useCallback(() => refreshRef.current(), []);
  const requireFull = useCallback(() => requireFullRef.current(), []);
  const seen = useRef({ identity: "", key: "", liveState });
  const latest = events[0];
  const eventKey = `${latest?.id ?? ""}:${latest?.seq ?? ""}:${latest?.type ?? ""}`;

  useEffect(() => {
    let disposed = false;
    let inFlight = false;
    let pending = false;
    let forcePending = false;
    let dirtySeq = 0;
    let sourceSeq = 0;
    let retriedSeq = 0;
    let lastScope: WorkflowGraphResult["scope"] | undefined;
    let etag = "";
    let fullRequested = fullGraph;
    let structureGeneration = "";
    let structureScope: SdlcStructure["scope"] | null = null;
    let replacementScope: SdlcStructure["scope"] | null = null;
    let loadFullAfterStructure = false;
    let generationConflicts = 0;
    let structureFallbackUsed = false;
    let controller: AbortController | null = null;
    setState({ identity, graph: null, error: "", updatedAt: "" });

    function recoverGeneration() {
      // Retry the generation-bound read once. Under continuous writes a second
      // race needs an atomic full snapshot, still pinned to this run and revision.
      replacementScope = structureScope;
      loadFullAfterStructure = generationConflicts++ === 0;
      fullRequested = !loadFullAfterStructure;
      structureGeneration = ""; structureScope = null; etag = "";
      pending = true; forcePending = true;
      if (!disposed) setState(current => ({ ...current, error: "", syncing: true }));
    }

    async function refresh() {
      if (disposed) return;
      if (inFlight) { pending = true; return; }
      inFlight = true;
      pending = false;
      forcePending = false;
      const active = new AbortController();
      controller = active;
      // Full execution graphs can cold-build several megabytes of history.
      const timeout = setTimeout(() => active.abort(), fullGraph ? 180_000 : 60_000);
      const structure = !fullRequested;
      try {
        const headers: Record<string, string> = {};
        if (etag) headers["If-None-Match"] = etag;
        if (!structure && structureGeneration) headers["X-ZF-Structure-Generation"] = structureGeneration;
        const suffix = structure ? "/graph/structure" : "/graph";
        const response = await fetch(`/api/projects/${encodeURIComponent(projectId)}/workflow-requests/${encodeURIComponent(requestId)}${suffix}?as_of=${asOf}${fullGraph ? "&view=studio" : ""}`, {
          signal: active.signal, cache: "no-store", headers,
        });
        if (response.status === 409 && !structure && structureGeneration) {
          recoverGeneration();
          return;
        }
        if (response.status === 304) {
          if (!disposed) setState(current => ({ ...current, error: "", updatedAt: formatDateTime(new Date().toISOString(), undefined, true) }));
        } else {
          if (!response.ok) throw new Error(`图读取失败 HTTP ${response.status}`);
          const graph = await response.json() as WorkflowGraphResult;
          if (!Array.isArray(graph.nodes) || !Array.isArray(graph.edges) || graph.scope?.request_id !== requestId) {
            if (structure) { fullRequested = true; pending = true; forcePending = true; etag = ""; return; }
            throw new Error("Workflow graph identity mismatch");
          }
          if (fullGraph && lastScope && graph.scope.run_id === lastScope.run_id
            && graph.scope.revision === lastScope.revision && graph.scope.proposal_digest === lastScope.proposal_digest
            && graph.scope.head_seq < sourceSeq) {
            throw new Error("Workflow graph sequence regressed");
          }
          const isPartial = "partial" in graph && graph.partial === true;
          if (isPartial && (!graph.generation || graph.schema_version !== "sdlc-workbench-structure.v1")) {
            throw new Error("Workflow graph structure generation missing");
          }
          if (replacementScope && ((!structure && isPartial)
            || graph.scope.project_id !== replacementScope.project_id
            || graph.scope.historical !== replacementScope.historical
            || !Number.isSafeInteger(graph.scope.head_seq)
            || !Number.isSafeInteger(graph.scope.source_seq)
            || graph.scope.source_seq !== (asOf ? Math.min(asOf, graph.scope.head_seq) : graph.scope.head_seq)
            || graph.scope.revision !== replacementScope.revision
            || graph.scope.run_id !== replacementScope.run_id
            || graph.scope.proposal_digest !== replacementScope.proposal_digest
            || graph.scope.head_seq < replacementScope.head_seq)) {
            throw new Error("Workflow graph replacement scope mismatch");
          }
          if (!structure && structureScope && (
            graph.scope.revision !== structureScope.revision || graph.scope.run_id !== structureScope.run_id
            || graph.scope.proposal_digest !== structureScope.proposal_digest
            || graph.scope.head_seq !== structureScope.head_seq || dirtySeq > graph.scope.head_seq
          )) {
            recoverGeneration();
            return;
          }
          if (!disposed) {
            lastScope = graph.scope;
            sourceSeq = graph.scope.head_seq;
            etag = response.headers.get("ETag") || "";
            if (isPartial) {
              structureGeneration = graph.generation; structureScope = graph.scope;
              if (loadFullAfterStructure || fullRequested) {
                loadFullAfterStructure = false; fullRequested = true; etag = "";
                pending = true; forcePending = true;
                // Keep the visible snapshot unchanged until its replacement
                // and the requested details can be installed together.
                if (replacementScope) return;
              }
            } else {
              // Once installed, the complete graph and all its details share
              // its own generation; future updates need no partial binding.
              if (structureGeneration && structureScope) graph.generation = structureGeneration;
              fullRequested = true; structureGeneration = ""; structureScope = null;
              // A newer signal may have arrived before the replacement read
              // began. Coalesce one follow-up without starving this snapshot.
              if (replacementScope && dirtySeq > sourceSeq) pending = true;
              replacementScope = null;
              generationConflicts = 0;
            }
            setState({ identity, graph, error: "", updatedAt: formatDateTime(new Date().toISOString(), undefined, true) });
          }
        }
        // An event can precede publication even when a conditional read returns
        // 304. Give each newer cursor one catch-up read, then rely on polling.
        if (fullGraph && !pending && dirtySeq > sourceSeq && dirtySeq > retriedSeq) {
          retriedSeq = dirtySeq;
          pending = true;
        }
      } catch (reason) {
        if (!disposed && structure && !structureFallbackUsed && !replacementScope) {
          // Older servers and temporarily unavailable structure projections
          // retain the original complete read path. Attempt it only once.
          structureFallbackUsed = true; fullRequested = true; etag = "";
          pending = true; forcePending = true;
        } else if (!disposed) setState(current => ({ ...current, syncing: false, error: String(reason) }));
      } finally {
        clearTimeout(timeout);
        if (controller === active) controller = null;
        inFlight = false;
        if (!disposed && pending && (forcePending || dirtySeq > sourceSeq)) scheduler.invalidate();
      }
    }
    const scheduler = new LoopViewRefreshScheduler({
      debounceMs: 250, maxWaitMs: 1500,
      isVisible: () => document.visibilityState === "visible",
      refresh: () => { void refresh(); },
    });
    const signal = (seq: number, force: boolean) => {
      if (asOf || disposed) return;
      dirtySeq = Math.max(dirtySeq, seq);
      forcePending ||= force;
      if (forcePending || dirtySeq > sourceSeq) {
        if (inFlight) pending = true;
        else scheduler.invalidate();
      }
    };
    invalidate.current = signal;
    const requestFull = () => {
      if (fullRequested) return;
      fullRequested = true; etag = ""; forcePending = true;
      if (inFlight) pending = true;
      else void refresh();
    };
    requireFullRef.current = requestFull;
    const explicitRefresh = async () => {
      if (loadFullAfterStructure) {
        // Retry after a failed structure reload using the same pinned scope.
        loadFullAfterStructure = false; fullRequested = true; etag = "";
      }
      forcePending = true;
      await refresh();
    };
    refreshRef.current = explicitRefresh;
    const initial = setTimeout(() => { void refresh(); }, 0);
    const timer = asOf ? undefined : setInterval(() => signal(0, true), 30_000);
    const visible = () => {
      scheduler.visibilityChanged();
      if (document.visibilityState === "visible") signal(0, true);
    };
    // Only interrupt this live Studio GET. Its own finally releases the
    // in-flight slot before a reconnect can start another conditional read.
    const offline = () => { if (fullGraph && !asOf) controller?.abort(); };
    const online = () => signal(0, true);
    window.addEventListener("offline", offline);
    window.addEventListener("online", online);
    document.addEventListener("visibilitychange", visible);
    return () => {
      disposed = true; controller?.abort(); clearTimeout(initial); clearInterval(timer);
      window.removeEventListener("offline", offline);
      window.removeEventListener("online", online);
      scheduler.cancel(); document.removeEventListener("visibilitychange", visible);
      if (invalidate.current === signal) invalidate.current = () => {};
      if (refreshRef.current === explicitRefresh) refreshRef.current = async () => {};
      if (requireFullRef.current === requestFull) requireFullRef.current = () => {};
    };
  }, [identity, projectId, requestId, revision, asOf, fullGraph]);

  useEffect(() => {
    const previous = seen.current;
    const reconnect = liveState === "live" && ["reconnecting", "degraded"].includes(previous.liveState);
    if (previous.identity === identity && (eventKey !== previous.key || reconnect)) {
      invalidate.current(Number(latest?.seq || 0), reconnect || !latest?.seq || latest.type === "stream.gap");
    }
    seen.current = { identity, key: eventKey, liveState };
  }, [identity, eventKey, liveState]);

  const visible = state.identity === identity ? state : { identity, graph: null, error: "", updatedAt: "" };
  return { ...visible, refresh: refreshNow, requireFull };
}
