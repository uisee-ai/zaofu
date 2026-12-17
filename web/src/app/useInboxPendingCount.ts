import { useCallback, useEffect, useRef, useState } from "react";
import { getOperatorInbox } from "../api/client";
import type { ActionResponse, OperatorInboxProjection } from "../api/types";

// The rail and the decision panel count the same unresolved actions, including read items.
function pendingCount(inbox: OperatorInboxProjection | null) {
  return inbox?.summary.action_required_pending ?? inbox?.summary.pending ?? null;
}

export function useInboxPendingCount(
  projectId: string, sessionMode: string | undefined, page: string, actionResult: ActionResponse | null,
) {
  const [inboxPendingCount, setCount] = useState<number | null>(null);
  const epoch = useRef(0);
  const onInboxUpdate = useCallback((inbox: OperatorInboxProjection | null) => {
    // A panel refresh supersedes any in-flight poll.
    epoch.current += 1;
    setCount(pendingCount(inbox));
  }, []);

  const receipt = actionResult?.action?.startsWith("channel-") && actionResult.ok ? actionResult : null;
  useEffect(() => {
    setCount(null);
    if (!sessionMode || !projectId) return;
    const pull = async () => {
      const ticket = ++epoch.current;
      try {
        const inbox = await getOperatorInbox(projectId);
        if (ticket === epoch.current) setCount(pendingCount(inbox));
      } catch {
        if (ticket === epoch.current) setCount(null);
      }
    };
    void pull();
    const timer = window.setInterval(() => void pull(), 15000);
    return () => {
      epoch.current += 1;
      window.clearInterval(timer);
    };
  }, [projectId, receipt, sessionMode, page]);
  return { inboxPendingCount, onInboxUpdate };
}
