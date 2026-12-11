import { useCallback, useEffect, useRef, useState } from "react";
import type { RecentEvent } from "../../api/types";
import { applyLiveStreamEvent, type LiveStreamOverlay } from "./turnProjection";

interface UseMainBotEventStreamParams {
  events: RecentEvent[];
  effectiveThreadId: string;
  hasActiveRun?: boolean;
  onRefreshCore: () => void;
  onRefreshArtifacts: () => void;
}

function eventDedupKey(ev: RecentEvent): string {
  if (ev.id) return String(ev.id);
  const p = (ev.payload && typeof ev.payload === "object"
    ? ev.payload
    : {}) as Record<string, unknown>;
  return `${ev.seq ?? ""}:${ev.type}:${ev.ts || ""}:${String(p.turn_id || "")}:${String(p.delta_seq ?? p.seq ?? "")}:${String(p.delta || p.content || "").slice(0, 24)}`;
}

export function useMainBotEventStream({
  events,
  effectiveThreadId,
  hasActiveRun = false,
  onRefreshCore,
  onRefreshArtifacts,
}: UseMainBotEventStreamParams) {
  const [liveStream, setLiveStream] = useState<LiveStreamOverlay | null>(null);
  const seenKeysRef = useRef<Set<string>>(new Set());
  const prevActiveRef = useRef<boolean>(hasActiveRun);

  useEffect(() => {
    setLiveStream(null);
  }, [effectiveThreadId]);

  useEffect(() => {
    if (prevActiveRef.current && !hasActiveRun) {
      setLiveStream(null);
      onRefreshArtifacts();
    }
    prevActiveRef.current = hasActiveRun;
  }, [hasActiveRun, onRefreshArtifacts]);

  useEffect(() => {
    if (!hasActiveRun) return;
    const id = window.setInterval(() => onRefreshCore(), 1800);
    return () => window.clearInterval(id);
  }, [hasActiveRun, onRefreshCore]);

  useEffect(() => {
    if (!events.length) return;
    const unseen: RecentEvent[] = [];
    for (let i = 0; i < Math.min(events.length, 32); i += 1) {
      const ev = events[i];
      const key = eventDedupKey(ev);
      if (seenKeysRef.current.has(key)) break;
      unseen.push(ev);
    }
    if (!unseen.length) return;
    for (const ev of unseen) {
      seenKeysRef.current.add(eventDedupKey(ev));
    }
    if (seenKeysRef.current.size > 400) {
      seenKeysRef.current = new Set(Array.from(seenKeysRef.current).slice(-200));
    }

    const chronological = [...unseen].reverse();
    let shouldRefreshCore = false;
    let shouldRefreshArtifacts = false;
    for (const ev of chronological) {
      const t = String(ev.type || "");
      if (
        t === "kanban.agent.turn.delta"
        || t === "kanban.agent.message.delta"
        || t === "kanban.agent.reply"
        || t === "kanban.agent.turn.completed"
        || t === "kanban.agent.message.completed"
        || t === "kanban.agent.turn.failed"
        || t === "agent.session.run.completed"
        || t === "agent.session.run.failed"
        || t === "agent.session.run.cancelled"
      ) {
        setLiveStream((cur) => applyLiveStreamEvent(cur, ev, effectiveThreadId));
      }
      if (
        !t.endsWith(".delta")
        && (t.startsWith("kanban.agent.")
          || t.startsWith("agent.session.")
          || t.startsWith("webchat.")
          || t.startsWith("operator.action.")
          || t.startsWith("workflow.")
          || t.startsWith("task."))
      ) {
        shouldRefreshCore = true;
        if (t.endsWith(".completed") || t.endsWith(".reply") || t.includes("rewound")) {
          shouldRefreshArtifacts = true;
        }
      }
    }
    if (!shouldRefreshCore) return;
    const timer = window.setTimeout(() => {
      onRefreshCore();
      if (shouldRefreshArtifacts) onRefreshArtifacts();
    }, 220);
    return () => window.clearTimeout(timer);
  }, [events, effectiveThreadId, onRefreshCore, onRefreshArtifacts]);

  const clearLiveStream = useCallback(() => setLiveStream(null), []);

  return {
    liveStream,
    clearLiveStream,
  };
}
