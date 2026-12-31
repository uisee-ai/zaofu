import { useChatAccess } from "../../app/navigationReads";
import { useCallback, useEffect, useRef, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import type { ReviewView } from "./reviewModel";

export function useReviewDiff(projectId: string, threadId: string, checkoutId?: string, running = false) {
  const access = useChatAccess();
  const scope = JSON.stringify([projectId, threadId, checkoutId, access.revision]);
  const [selection, setSelection] = useState({ scope, value: "" });
  const selected = selection.scope === scope ? selection.value : "";
  const path = `/threads/${encodeURIComponent(threadId)}/review`;
  const key = JSON.stringify([scope, selected]);
  const [result, setResult] = useState<{ key: string; view?: ReviewView; error?: string }>();
  const [loading, setLoading] = useState(false);
  const currentRequest = useRef<AbortController>();
  const activeKey = useRef(key);
  const loadDiff = useCallback(async (background = false) => {
    if (!access.allows("review") || !projectId || !threadId || !checkoutId || key !== activeKey.current) return;
    if (background && currentRequest.current) return;
    currentRequest.current?.abort();
    const controller = new AbortController();
    currentRequest.current = controller;
    const query = new URLSearchParams({ checkout_id: checkoutId });
    if (selected.startsWith("check:")) query.set("check_id", selected.slice(6));
    else if (selected) query.set("checkpoint_id", selected);
    if (!background) setLoading(true);
    try {
      const view = await mbFetch<ReviewView>(projectId, `${path}?${query}`, { signal: controller.signal });
      if (!Array.isArray(view.rows) || view.checkout_id !== checkoutId || !view.workspace_tree
          || (view.check_id ? `check:${view.check_id}` : view.checkpoint_id) !== selected) {
        throw new Error("Review unavailable for this worktree.");
      }
      if (!controller.signal.aborted) setResult({ key, view });
    } catch (error) {
      if (controller.signal.aborted) return;
      access.reject("review", error);
      if (!background || !access.allows("review")) setResult({ key, error: String(error instanceof Error ? error.message : error) });
    } finally {
      if (currentRequest.current === controller) currentRequest.current = undefined;
      if (!controller.signal.aborted && !background) setLoading(false);
    }
  }, [projectId, threadId, checkoutId, key, path, selected, access]);

  useEffect(() => {
    activeKey.current = key;
    void loadDiff();
    const onFocus = () => void loadDiff();
    window.addEventListener("focus", onFocus);
    return () => {
      currentRequest.current?.abort();
      window.removeEventListener("focus", onFocus);
    };
  }, [key, loadDiff]);

  useEffect(() => {
    if (!running || selected) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadDiff(true);
    }, 5000);
    return () => window.clearInterval(timer);
  }, [running, selected, loadDiff]);

  const latest = access.allows("review") && result?.key === key ? result : undefined;
  return {
    projectId, threadId, checkoutId, path, scope, selected, loading, loadDiff,
    select: (value: string) => setSelection({ scope, value }),
    diff: latest?.view ?? null, error: latest?.error,
  };
}

export function reviewNavigation(review: ReturnType<typeof useReviewDiff>, showDiff: () => void) {
  function openWorkspaceDiff() {
    // Changing checkpoints triggers a load. Reopen the current workspace with fresh data.
    if (review.selected) review.select("");
    else void review.loadDiff();
    showDiff();
  }

  function openTurn(checkpoint: string) {
    review.select(checkpoint);
    showDiff();
  }

  return { openWorkspaceDiff, turnDiff: { turns: review.diff?.turns, checks: review.diff?.checks, open: openTurn } };
}
