import { useCallback, useEffect, useRef, useState } from "react";
import { getChatCheckouts, getMainBotOverview, type ChatCheckoutCatalog, type MainBotOverview } from "../../api/mainBotClient";

export const EMPTY_COUNTS: MainBotOverview["counts"] = {
  needs_you: 0,
  attention: 0,
  working: 0,
  pinned: 0,
  active: 0,
  settled: 0,
  archived: 0,
};

// A late response from another project must not activate a conversation here.
export function useThreadOverview(projectId: string) {
  const [failed, setFailed] = useState(false);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [loaded, setOverview] = useState<MainBotOverview | null>(null);
  const [activeThreadId, setActiveThreadId] = useState("");
  const overview = loaded?.project_id === projectId ? loaded : null;
  const activeThread = overview?.threads.find(item => item.thread_id === activeThreadId);
  const request = useRef<{ projectId: string }>();
  const threadStorageKey = `zf.chat.thread.v1:${projectId}`;
  useEffect(() => {
    if (overview?.project_id !== projectId || !activeThreadId || !activeThread) return;
    try { sessionStorage.setItem(threadStorageKey, activeThreadId); } catch { /* Tab storage is optional. */ }
  }, [threadStorageKey, projectId, overview?.project_id, activeThreadId, activeThread]);

  const loadOverview = useCallback(async () => {
    if (!projectId) return;
    const revision = { projectId };
    request.current = revision;
    setFailed(false);
    try {
      const data = await getMainBotOverview(projectId, includeArchived, AbortSignal.timeout(15000));
      if (request.current !== revision) return;
      if (data.project_id !== projectId || !data.default_thread_id || !Array.isArray(data.threads)) {
        setFailed(true);
        return;
      }
      setOverview(data);
      let savedThread = "";
      try { savedThread = sessionStorage.getItem(threadStorageKey) || ""; } catch { /* Use default. */ }
      const restored = data.threads.find(item => item.thread_id === savedThread && !item.archived);
      setActiveThreadId((cur) => cur || restored?.thread_id || data.default_thread_id);
    } catch {
      // A network failure is not evidence that the saved conversation disappeared.
      if (request.current === revision) setFailed(true);
    }
  }, [projectId, includeArchived, threadStorageKey]);

  useEffect(() => { setActiveThreadId(""); }, [projectId]);
  useEffect(() => { void loadOverview(); }, [loadOverview]);
  // The catalog is project-wide. Start it alongside the overview, but let the
  // selected conversation bind its saved worktree before reading history.
  const initialCatalog = useRef<{ projectId: string; read: Promise<ChatCheckoutCatalog> }>();
  useEffect(() => {
    if (overview) return;
    if (!projectId || failed) {
      initialCatalog.current = undefined;
      return;
    }
    if (initialCatalog.current?.projectId === projectId) return;
    const read = getChatCheckouts(projectId);
    // The selection hook handles rejection once mounted. The overview may fail first.
    void read.catch(() => {});
    initialCatalog.current = { projectId, read };
  }, [projectId, overview, failed]);
  const readCheckouts = useCallback(() => {
    const pending = initialCatalog.current;
    if (pending?.projectId !== projectId) return getChatCheckouts(projectId);
    initialCatalog.current = undefined;
    return pending.read;
  }, [projectId]);

  // The active turn already polls the overview. Use one project refresh while
  // only background chats are working, even with the thread list closed.
  const backgroundWork = overview?.threads.some(row => row.thread_id !== activeThreadId && row.bucket === "working")
    && activeThread?.bucket !== "working";
  useEffect(() => {
    const refresh = () => { if (!document.hidden) void loadOverview(); };
    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", refresh);
    const timer = backgroundWork ? window.setInterval(refresh, 15000) : undefined;
    return () => {
      window.removeEventListener("online", refresh);
      document.removeEventListener("visibilitychange", refresh);
      window.clearInterval(timer);
    };
  }, [loadOverview, backgroundWork]);

  function recordHandoff(threadId: string, taskId: string) {
    // A pre-handoff overview must not reopen the composer after the kernel accepted the transfer.
    if (request.current?.projectId === projectId) request.current = undefined;
    setOverview(current => current?.project_id === projectId ? {
      ...current,
      threads: current.threads.map(thread => thread.thread_id === threadId
        ? { ...thread, l1_read_only_lock: { read_only: true, task_id: taskId } }
        : thread),
    } : current);
  }

  return { failed, overview, activeThreadId, setActiveThreadId, includeArchived, setIncludeArchived, loadOverview, recordHandoff, readCheckouts };
}
