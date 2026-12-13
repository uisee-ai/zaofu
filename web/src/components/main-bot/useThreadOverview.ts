import { useCallback, useEffect, useRef, useState } from "react";
import { getMainBotOverview, type MainBotOverview } from "../../api/mainBotClient";

// A late response from another project must not activate a conversation here.
export function useThreadOverview(projectId: string, onNeedsYouCountChange?: (count: number) => void) {
  const [includeArchived, setIncludeArchived] = useState(false);
  const [loaded, setOverview] = useState<MainBotOverview | null>(null);
  const [activeThreadId, setActiveThreadId] = useState("");
  const overview = loaded?.project_id === projectId ? loaded : null;
  const activeThread = overview?.threads.find(item => item.thread_id === activeThreadId);
  const request = useRef(0);
  const threadStorageKey = `zf.chat.thread.v1:${projectId}`;
  useEffect(() => {
    if (overview?.project_id !== projectId || !activeThreadId || !activeThread) return;
    try { sessionStorage.setItem(threadStorageKey, activeThreadId); } catch { /* Tab storage is optional. */ }
  }, [threadStorageKey, projectId, overview?.project_id, activeThreadId, activeThread]);

  const loadOverview = useCallback(async () => {
    if (!projectId) return;
    try {
      const revision = ++request.current;
      const data = await getMainBotOverview(projectId, includeArchived);
      if (request.current !== revision || data.project_id !== projectId) return;
      setOverview(data);
      onNeedsYouCountChange?.(data.counts?.needs_you ?? 0);
      let savedThread = "";
      try { savedThread = sessionStorage.getItem(threadStorageKey) || ""; } catch { /* Use default. */ }
      const restored = data.threads.find(item => item.thread_id === savedThread && !item.archived);
      setActiveThreadId((cur) => cur || restored?.thread_id || data.default_thread_id);
    } catch {
      /* handled gracefully on next refresh */
    }
  }, [projectId, includeArchived, onNeedsYouCountChange, threadStorageKey]);

  useEffect(() => { setActiveThreadId(""); }, [projectId]);
  useEffect(() => { void loadOverview(); }, [loadOverview]);
  return { overview, activeThreadId, setActiveThreadId, includeArchived, setIncludeArchived, loadOverview };
}
