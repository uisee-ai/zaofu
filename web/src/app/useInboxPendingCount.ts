import { useCallback, useEffect, useRef, useState } from "react";
import { onPageChange } from "./pageChanges";
import type { ViewRead } from "./navigationReads";
import type { ActionResponse, OperatorInboxProjection } from "../api/types";

// The rail and the decision panel count the same unresolved actions, including read items.
function pendingCount(inbox: OperatorInboxProjection | null) {
  if (!inbox) return null;
  return (inbox.summary.action_required_pending ?? inbox.summary.pending ?? 0)
    + (inbox.summary.workflow_waits ?? inbox.workflow_waits?.length ?? 0);
}

export function useInboxPendingCount(
  project: string, inbox: ViewRead<OperatorInboxProjection>, count: ViewRead<number>, enabled: boolean, panelOpen: boolean, actionResult: ActionResponse | null,
  deferInitial = false,
) {
  const [inboxPendingCount, setCount] = useState<number | null>(null);
  const epoch = useRef(0);
  const onInboxUpdate = useCallback((inbox: OperatorInboxProjection | null) => {
    // A panel refresh supersedes any in-flight poll.
    epoch.current += 1;
    setCount(pendingCount(inbox));
  }, []);

  useEffect(() => {
    setCount(null);
    return () => { epoch.current++; };
  }, [inbox]);

  const receipt = actionResult?.action?.startsWith("channel-") && actionResult.ok ? actionResult : null;
  const handled = useRef<ActionResponse | null>(null);
  useEffect(() => {
    // The panel publishes its own results. Other pages share one rail timer.
    if (!enabled || panelOpen) return;
    const pull = async () => {
      const ticket = ++epoch.current;
      try {
        const result = await count.read();
        if (ticket === epoch.current) setCount(result);
      } catch {
        if (ticket === epoch.current) setCount(null);
      }
    };
    if (receipt && handled.current !== receipt) {
      handled.current = receipt;
      inbox.invalidate();
      count.invalidate();
    }
    // A slow or unavailable conversation must not suppress the rail badge indefinitely.
    const delayed = deferInitial && !receipt && !inbox.peek();
    const initial = delayed ? window.setTimeout(pull, 3000) : undefined;
    if (!delayed && !inbox.peek()) void pull();
    const unsubscribe = onPageChange(project, "inbox", pull, () => count.loading());
    const timer = window.setInterval(() => { if (!document.hidden) void pull(); }, 15000);
    return () => {
      epoch.current += 1;
      unsubscribe();
      window.clearTimeout(initial);
      window.clearInterval(timer);
    };
  }, [project, inbox, count, receipt, enabled, panelOpen, deferInitial]);
  return { inboxPendingCount, onInboxUpdate };
}
