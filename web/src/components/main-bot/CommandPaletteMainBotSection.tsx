import { useUiPreferences } from "../../app/UiPreferences";
import { chatTitle } from "./types";
import { useEffect, useState } from "react";
import {
  getMainBotOverview,
  searchMainBotMessages,
  type MainBotSearchHit,
  type MainBotThreadSummary,
} from "../../api/mainBotClient";

interface CommandPaletteMainBotSectionProps {
  projectId: string;
  query: string;
  onSelectThread: (threadId: string) => void;
  onNewChat: () => void;
}

function renderHighlightedText(snippet: string) {
  const plain = snippet.replace(/<\/?mark>/gi, "");
  const clean = plain.length > 76 ? `${plain.slice(0, 76)}…` : plain;
  const parts = snippet.split(/(<mark>.*?<\/mark>)/gi);
  if (parts.length <= 1) return clean;
  let remaining = 76;
  return parts.map((seg, idx) => {
    if (remaining <= 0) return null;
    const isMark = /^<mark>.*<\/mark>$/i.test(seg);
    const raw = isMark ? seg.replace(/^<mark>|<\/mark>$/gi, "") : seg;
    const sliced = raw.slice(0, remaining);
    remaining -= sliced.length;
    if (!sliced) return null;
    return isMark ? <mark key={idx}>{sliced}</mark> : <span key={idx}>{sliced}</span>;
  });
}

export function CommandPaletteMainBotSection({
  projectId,
  query,
  onSelectThread,
  onNewChat,
}: CommandPaletteMainBotSectionProps) {
  const { t } = useUiPreferences();
  const [threads, setThreads] = useState<MainBotThreadSummary[]>([]);
  const [hits, setHits] = useState<MainBotSearchHit[]>([]);
  const trimmed = query.trim();

  useEffect(() => {
    if (!projectId) return;
    let active = true;
    void getMainBotOverview(projectId, false)
      .then((res) => {
        if (active) setThreads(res.threads || []);
      })
      .catch(() => {
        if (active) setThreads([]);
      });
    return () => {
      active = false;
    };
  }, [projectId]);

  useEffect(() => {
    if (!projectId || trimmed.length < 2) {
      setHits([]);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void searchMainBotMessages(projectId, trimmed, "", 6, controller.signal)
        .then((res) => {
          if (!controller.signal.aborted) setHits(res.items || []);
        })
        .catch(() => {
          if (!controller.signal.aborted) setHits([]);
        });
    }, 150);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [projectId, trimmed]);

  const needle = trimmed.toLowerCase();
  const matchedThreads = threads
    .filter((thread) => !needle || `${chatTitle(thread.title, thread.thread_id, projectId, t)} ${thread.thread_id} ${thread.scope_kind}`.toLowerCase().includes(needle))
    .slice(0, 5);

  return (
    <div className="subsection command-section" data-testid="cmd-palette-main-bot">
      <div className="section-heading">
        <h3>{t("Chat")}</h3>
        <button
          className="icon-button"
          type="button"
          data-testid="cmd-palette-new-chat-btn"
          onClick={onNewChat}
        >
          + {t("New chat")}
        </button>
      </div>
      {hits.length > 0 && (
        <div className="mb-cmd-hits" data-testid="cmd-palette-fts-hits">
          {hits.map((hit) => (
            <button
              className="inline-row mb-cmd-hit-row"
              key={hit.message_id}
              type="button"
              data-testid="cmd-palette-fts-hit"
              onClick={() => onSelectThread(hit.thread_id)}
            >
              <span className="mb-cmd-hit-title">{chatTitle(hit.thread_title, hit.thread_id, projectId, t)}</span>
              <span className="muted mb-cmd-hit-snippet">{renderHighlightedText(hit.snippet)}</span>
            </button>
          ))}
        </div>
      )}
      {matchedThreads.length ? matchedThreads.map((thread) => (
        <button
          className="inline-row"
          key={thread.thread_id}
          type="button"
          data-testid={`cmd-palette-thread-${thread.thread_id}`}
          onClick={() => onSelectThread(thread.thread_id)}
        >
          <span>{chatTitle(thread.title, thread.thread_id, projectId, t)}</span>
          <span className="muted">{thread.bucket} · {thread.turn_count}t</span>
        </button>
      )) : !hits.length ? (
        <p className="empty-text compact-error">{t("No conversations yet")}</p>
      ) : null}
    </div>
  );
}
