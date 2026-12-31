import { useEffect, useState } from "react";
import { getKanbanCapabilities, type KanbanCapabilities } from "../../api/client";
import type { Snapshot } from "../../api/types";

// Capabilities describe the project. The dashboard session independently gates every action.
export function useTaskChatCapabilities(projectId: string, accessKey: string, snapshot: Snapshot | null) {
  const runtime = snapshot?.project.project_id === projectId ? snapshot.runtime : null;
  const projected = runtime?.actions && runtime.agent_surface
    ? { allowed: runtime.actions.allowed, agent_surface: runtime.agent_surface } : null;
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ key: string; data: KanbanCapabilities | null }>();
  const key = !projected && accessKey ? JSON.stringify([projectId, accessKey, attempt]) : "";

  useEffect(() => {
    if (!key) {
      setResult(undefined);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      controller.abort();
      setResult({ key, data: null });
    }, 6000);
    // A probe mount or session change can retire the read before it is sent.
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      void getKanbanCapabilities(projectId, controller.signal).then(data => {
        if (!controller.signal.aborted) setResult({ key, data });
      }).catch(() => {
        if (!controller.signal.aborted) setResult({ key, data: null });
      }).finally(() => window.clearTimeout(timer));
    });
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [projectId, key]);

  const current = key && result?.key === key ? result.data : undefined;
  return {
    data: projected ?? current,
    failed: current === null,
    retry: () => setAttempt(n => n + 1),
  };
}
