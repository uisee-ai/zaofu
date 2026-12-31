import { useEffect, useMemo, useState } from "react";
import type { MainBotOverview } from "../../api/mainBotClient";
import type { DeliveryFeed } from "./useThreadDelivery";

type Update = "reply" | "delivery";
export type ThreadUpdates = ReadonlyMap<string, Update>;
interface Cursor {
  turn: string;
  state: string;
  at: number;
  sequence?: number;
  receipt?: string;
  unread?: Update;
}

// Store only identities and progress markers, never chat text or the contents of a receipt.
function readCursors(key: string) {
  try { return new Map<string, Cursor>(JSON.parse(sessionStorage.getItem(key) || "[]")); }
  catch { return new Map<string, Cursor>(); }
}

const replyOutcomes = new Set(["completed", "failed", "interrupted", "cancelled", "abandoned"]);

export function useThreadUnread(
  projectId: string, activeThreadId: string, overview: MainBotOverview | null,
  feed: DeliveryFeed | undefined, stale: boolean,
): ThreadUpdates {
  const key = `zf.chat.unread.v1:${projectId}`;
  const cursors = useMemo(() => readCursors(key), [key]);
  const [updates, setUpdates] = useState<{ key: string; unread: ThreadUpdates }>();
  useEffect(() => {
    if (!overview || overview.project_id !== projectId) return;
    const current = !stale && feed?.project_id === projectId ? feed : undefined;
    const latest = new Map(current?.items.slice().reverse().map(item => [item.thread_id, item]));
    function reconcile() {
      const unread = new Map<string, Update>();
      for (const row of overview!.threads) {
        const id = row.thread_id;
        const previous = cursors.get(id);
        const cursor = previous ?? { turn: "", state: "", at: 0 };
        const at = Date.parse(row.latest_updated_at);
        const state = row.latest_state;
        // The first snapshot establishes a baseline. Replayed or rewound turns cannot re-alert.
        if (state && state !== "idle" && at >= cursor.at) {
          const turn = row.latest_turn_id || row.latest_updated_at;
          if (previous && replyOutcomes.has(state) && (turn !== cursor.turn || state !== cursor.state)) {
            cursor.unread = "reply";
          }
          cursor.turn = turn;
          cursor.state = state;
          cursor.at = at;
        }
        if (current && current.sequence > (cursor.sequence ?? -1)) {
          const item = latest.get(id);
          // A summary of the same terminal event must not turn a read delivery back into an unread one.
          if (item && !(item.detail_deferred && cursor.receipt?.startsWith(item.id + "/"))) {
            const receipt = item.id + "/" + item.status;
            if (cursor.sequence !== undefined && cursor.receipt !== receipt && item.status !== "running") {
              cursor.unread = "delivery";
            }
            cursor.receipt = receipt;
          }
          cursor.sequence = current.sequence;
        }
        if (row.archived || (id === activeThreadId && !document.hidden)) delete cursor.unread;
        if (cursor.unread) unread.set(id, cursor.unread);
        cursors.set(id, cursor);
      }
      try { sessionStorage.setItem(key, JSON.stringify([...cursors])); } catch { /* In-memory cursors still work. */ }
      setUpdates({ key, unread });
    }
    reconcile();
    document.addEventListener("visibilitychange", reconcile);
    return () => document.removeEventListener("visibilitychange", reconcile);
  }, [projectId, activeThreadId, overview, feed, stale, key, cursors]);
  return updates?.key === key ? updates.unread : new Map();
}
