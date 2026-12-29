import { onStreamResume } from "../../app/projectStreamResume";
import { useCallback, useEffect, useRef } from "react";

// An active team changes the interval, not the identity of the feed.
// Only an explicit refresh (e.g. after an action) can supersede a slow read.
export function useTeamPolling(project: string, enabled: boolean, interval: number, read: (signal: AbortSignal) => Promise<void>) {
  const current = useRef<AbortController>();
  const latest = useRef(read);
  latest.current = read;
  const refresh = useCallback(async () => {
    if (read !== latest.current) return;
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    try {
      await read(controller.signal);
    } finally {
      if (current.current === controller) current.current = undefined;
    }
  }, [read]);
  const poll = useCallback(() => {
    if (!current.current && !document.hidden) void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!enabled) return;
    void refresh();
    const disconnect = onStreamResume(project, poll);
    window.addEventListener("online", poll);
    window.addEventListener("focus", poll);
    window.addEventListener("zf:dashboard-session-ready", refresh);
    return () => {
      current.current?.abort();
      current.current = undefined;
      disconnect();
      window.removeEventListener("online", poll);
      window.removeEventListener("focus", poll);
      window.removeEventListener("zf:dashboard-session-ready", refresh);
    };
  }, [project, enabled, poll, refresh]);

  useEffect(() => {
    if (!enabled) return;
    const timer = window.setInterval(poll, interval);
    return () => window.clearInterval(timer);
  }, [enabled, interval, poll]);
  return refresh;
}
