import { useEffect, useMemo, useRef, type Dispatch, type SetStateAction } from "react";

import { getChannelConversation } from "../api/client";
import type { ChannelDetail } from "../api/types";
import {
  bridgeChannelConversation, historyCursor, mergeChannelConversationPages, mergeChannelConversationRefresh,
} from "./channelConversationState";
import {
  CHANNEL_LIVE_CONVERGENCE_INTERVAL_MS,
  channelNeedsLiveConvergence,
} from "./channelLiveRefreshPolicy";
import { onStreamResume } from "./projectStreamResume";
import { serialRefresh } from "./serialRefresh";

interface ChannelLiveConvergenceArgs {
  projectId: string;
  channelId: string;
  detail: ChannelDetail | null;
  setDetail: Dispatch<SetStateAction<ChannelDetail | null>>;
  setError: (value: string | null) => void;
}

// One queue per selection. Background polling, SSE, reconnects and post-action
// refreshes share it so slow responses can commit even under sustained traffic.
export function useChannelLiveConvergence({
  projectId, channelId, detail, setDetail, setError,
}: ChannelLiveConvergenceArgs) {
  const latest = useRef(detail);
  latest.current = detail;
  const feed = useMemo(() => {
    let active = false;
    let timer: number | undefined;
    let historyRead = 0;
    const read = (before = "", limit = 50) => getChannelConversation(channelId, projectId || undefined, {
      before, limit, requireFresh: true,
    });
    const queue = serialRefresh(async () => {
      if (!active) return;
      const fresh = await read();
      if (!active) return;
      const next = await bridgeChannelConversation(
        latest.current, fresh, cursor => read(cursor, cursor ? 100 : 50), () => active,
      );
      if (!active) return;
      setDetail(current => mergeChannelConversationRefresh(current, next));
      setError(null);
    });
    function refresh() {
      window.clearTimeout(timer);
      timer = undefined;
      return queue.refresh();
    }
    function report(error: unknown) {
      if (active) setError(error instanceof Error ? error.message : String(error));
    }
    function schedule() {
      if (!active || timer !== undefined) return;
      // A fixed deadline prevents continuous events from postponing the read.
      timer = window.setTimeout(() => {
        void refresh().catch(() => {
          // A failed backfill leaves the previous contiguous window intact.
          if (active && timer === undefined) {
            timer = window.setTimeout(() => { void refresh().catch(report); }, 500);
          }
        });
      }, 50);
    }
    async function earlier() {
      const cursor = latest.current && historyCursor(latest.current);
      if (!active || !cursor) return;
      const ticket = ++historyRead;
      const page = await read(cursor);
      if (!active || ticket !== historyRead) return;
      setDetail(current => current && historyCursor(current) === cursor
        ? mergeChannelConversationPages(current, page) : current);
    }
    function connect() {
      if (!channelId) {
        setDetail(null);
        return;
      }
      active = true;
      setError(null);
      setDetail(current => current?.channel_id === channelId ? current : null);
      void refresh().catch(report);
      const disconnect = onStreamResume(projectId, gapRecovered => {
        if (!gapRecovered) schedule();
      });
      window.addEventListener("focus", schedule);
      window.addEventListener("online", schedule);
      return () => {
        disconnect();
        active = false;
        window.clearTimeout(timer);
        timer = undefined;
        window.removeEventListener("focus", schedule);
        window.removeEventListener("online", schedule);
      };
    }
    return { connect, schedule, refresh, earlier, poll: queue.poll };
  }, [projectId, channelId, setDetail, setError]);

  useEffect(feed.connect, [feed]);

  const converging = channelId && detail?.channel_id === channelId && channelNeedsLiveConvergence(detail);
  useEffect(() => {
    if (!converging) return;
    const timer = window.setInterval(() => {
      if (!document.hidden) void feed.poll().catch(() => undefined);
    }, CHANNEL_LIVE_CONVERGENCE_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [converging, feed]);

  return feed;
}
