import { deliveryLabel, useDeliveries } from "./useThreadDelivery";
import type { ThreadUpdates } from "./useThreadUnread";
import { useUiPreferences } from "../../app/UiPreferences";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Edit3,
  FilePlus2,
  MoreHorizontal,
  Pin,
  PinOff,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import {
  searchMainBotMessages,
  type MainBotGitHooksStatus,
  type MainBotSearchHit,
  type MainBotThreadSummary,
  type ThreadAttentionBucket,
} from "../../api/mainBotClient";
import { chatTitle, providerLabel, relativeTimeShort } from "./types";

interface ThreadAttentionSidebarProps {
  projectId: string;
  threads: MainBotThreadSummary[];
  unread: ThreadUpdates;
  counts: Record<ThreadAttentionBucket, number>;
  activeThreadId: string;
  gitHooks?: MainBotGitHooksStatus | null;
  includeArchived: boolean;
  onToggleIncludeArchived: () => void;
  onClose?: () => void;
  onSelectThread: (threadId: string) => void;
  onCreateThread: (scopeKind: "project" | "scratch") => void;
  onRenameThread: (threadId: string, title: string) => Promise<void>;
  onTogglePin: (thread: MainBotThreadSummary) => Promise<void>;
  onPromoteScratch: (thread: MainBotThreadSummary) => Promise<void>;
  onSettleThread: (thread: MainBotThreadSummary) => Promise<void>;
  onArchiveThread: (thread: MainBotThreadSummary) => Promise<void>;
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

function renderHighlightedSnippet(snippet: string) {
  const parts = snippet.split(/(<mark>.*?<\/mark>)/gi);
  return parts.map((segment, index) => {
    const match = segment.match(/^<mark>(.*)<\/mark>$/i);
    if (match) {
      return (
        <mark key={index} className="mb-search-mark">
          {match[1]}
        </mark>
      );
    }
    return <span key={index}>{segment}</span>;
  });
}

const BUCKET_META: Record<
  Exclude<ThreadAttentionBucket, "settled" | "archived">,
  { label: string; tone: string }
> = {
  needs_you: { label: "Needs You", tone: "err" },
  working: { label: "Working", tone: "brand" },
  pinned: { label: "Pinned", tone: "warn" },
  active: { label: "Active", tone: "neutral" },
};

export function ThreadAttentionSidebar({
  projectId,
  threads,
  unread,
  counts,
  activeThreadId,
  gitHooks,
  includeArchived,
  onToggleIncludeArchived,
  onClose,
  onSelectThread,
  onCreateThread,
  onRenameThread,
  onTogglePin,
  onPromoteScratch,
  onSettleThread,
  onArchiveThread,
}: ThreadAttentionSidebarProps) {
  const { t } = useUiPreferences();
  const [searchQuery, setSearchQuery] = useState("");
  const [searchHits, setSearchHits] = useState<MainBotSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [settledOpen, setSettledOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [menuOpenId, setMenuOpenId] = useState<string | null>(null);
  const editInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (editingId) {
      editInputRef.current?.focus();
      editInputRef.current?.select();
    }
  }, [editingId]);

  useEffect(() => {
    const needle = searchQuery.trim();
    if (!needle || !projectId) {
      setSearchHits([]);
      setSearching(false);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSearching(true);
      void searchMainBotMessages(projectId, needle, "", 20, controller.signal)
        .then((res) => {
          if (!controller.signal.aborted) {
            setSearchHits(res.items || []);
            setSearching(false);
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) {
            setSearchHits([]);
            setSearching(false);
          }
        });
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [projectId, searchQuery]);

  const grouped = useMemo(() => {
    const map: Record<ThreadAttentionBucket, MainBotThreadSummary[]> = {
      needs_you: [],
      working: [],
      pinned: [],
      active: [],
      settled: [],
      archived: [],
    };
    for (const thread of threads) {
      const bucket = map[thread.bucket] ? thread.bucket : "active";
      map[bucket].push(thread);
    }
    return map;
  }, [threads]);

  const commitRename = async (threadId: string) => {
    const trimmed = editDraft.trim();
    setEditingId(null);
    if (!trimmed) return;
    await onRenameThread(threadId, trimmed);
  };

  const deliveries = useDeliveries();
  const renderThreadRow = (thread: MainBotThreadSummary) => {
    const latest = deliveries?.feed?.items.find(item => item.thread_id === thread.thread_id);
    const isActive = thread.thread_id === activeThreadId;
    const update = unread.get(thread.thread_id);
    const state = thread.latest_state;
    const reply = thread.pending_count > 0 || state?.startsWith("waiting_") ? "Waiting for input"
      : thread.bucket === "working" ? "Running"
      : state === "failed" ? "Reply failed"
      : ["interrupted", "cancelled", "abandoned"].includes(state) ? "Reply interrupted"
      : update === "reply" ? "New reply" : "";
    const progress = latest && !deliveries?.error && (!reply || update === "delivery" || latest.status === "running")
      ? deliveryLabel(latest) : reply;
    const isEditing = editingId === thread.thread_id;
    const isScratch = thread.scope_kind === "scratch";

    return (
      <div
        key={thread.thread_id}
        className={`mb-thread-row ${isActive ? "is-active" : ""} bucket-${thread.bucket}`}
        data-testid={`mb-thread-item-${thread.thread_id}`}
        data-unread={!!update}
      >
        {isEditing ? (
          <div className="mb-thread-edit-wrap">
            <input
              ref={editInputRef}
              className="mb-thread-edit-input"
              aria-label="Rename thread"
              value={editDraft}
              onChange={(e) => setEditDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void commitRename(thread.thread_id);
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setEditingId(null);
                }
              }}
              onBlur={() => void commitRename(thread.thread_id)}
            />
            <button
              type="button"
              className="mb-icon-btn"
              aria-label="Save thread title"
              onMouseDown={(e) => {
                e.preventDefault();
                void commitRename(thread.thread_id);
              }}
            >
              <Check size={13} />
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="mb-thread-select"
            aria-current={isActive || undefined}
            aria-description={update ? t("Unread updates") : undefined}
            onClick={() => onSelectThread(thread.thread_id)}
          >
            <div className="mb-thread-line-top">
              <span
                className={`mb-thread-dot dot-${thread.bucket}`}
                aria-hidden="true"
              />
              <span className="mb-thread-title" title={chatTitle(thread.title, thread.thread_id, projectId, t)}>
                {chatTitle(thread.title, thread.thread_id, projectId, t)}
              </span>
              {thread.pending_count > 0 ? (
                <span className="mb-count-pill tone-err" title="Needs your input">
                  {thread.pending_count}
                </span>
              ) : (
                <span className="mb-thread-age">
                  {t(relativeTimeShort(thread.latest_updated_at || thread.updated_at))}
                </span>
              )}
            </div>
            <div className="mb-thread-line-sub">
              {isScratch ? (
                <span className="mb-scope-tag scope-scratch">Scratch</span>
              ) : thread.scope_kind === "task" ? (
                <span className="mb-scope-tag scope-task">Task</span>
              ) : null}
              {thread.latest_backend ? (
                <span className="mb-thread-provider">
                  {providerLabel(thread.latest_backend)}
                </span>
              ) : null}
              {progress ? (
                <span className="mb-thread-progress" title={t(progress)}>{t(progress)}</span>
              ) : thread.goal_text ? (
                <span className="mb-thread-goal-preview" title={thread.goal_text}>
                  Goal: {thread.goal_text}
                </span>
              ) : thread.turn_count > 0 ? (
                <span className="mb-thread-turns">
                  {thread.turn_count} {thread.turn_count === 1 ? "turn" : "turns"}
                </span>
              ) : (
                <span className="mb-thread-turns">{t("Ready")}</span>
              )}
            </div>
          </button>
        )}

        {!isEditing && (
          <div className="mb-thread-menu-wrap">
            <button
              type="button"
              className={`mb-icon-btn mb-thread-more-btn ${menuOpenId === thread.thread_id ? "is-active" : ""}`}
              title="Thread options"
              aria-label="Thread options"
              aria-expanded={menuOpenId === thread.thread_id}
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpenId((cur) => (cur === thread.thread_id ? null : thread.thread_id));
              }}
            >
              <MoreHorizontal size={14} />
            </button>
            {menuOpenId === thread.thread_id && (
              <div
                className="mb-thread-menu"
                role="menu"
                onClick={(e) => e.stopPropagation()}
              >
                {isScratch && (
                  <button
                    type="button"
                    role="menuitem"
                    className="mb-thread-menu-item"
                    onClick={() => {
                      setMenuOpenId(null);
                      void onPromoteScratch(thread);
                    }}
                  >
                    <Sparkles size={13} /> Promote to Project
                  </button>
                )}
                <button
                  type="button"
                  role="menuitem"
                  className="mb-thread-menu-item"
                  onClick={() => {
                    setMenuOpenId(null);
                    setEditDraft(chatTitle(thread.title, thread.thread_id, projectId, t));
                    setEditingId(thread.thread_id);
                  }}
                >
                  <Edit3 size={13} /> Rename
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="mb-thread-menu-item"
                  onClick={() => {
                    setMenuOpenId(null);
                    void onTogglePin(thread);
                  }}
                >
                  {thread.pinned ? <><PinOff size={13} /> Unpin</> : <><Pin size={13} /> Pin to top</>}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="mb-thread-menu-item"
                  onClick={() => {
                    setMenuOpenId(null);
                    void onSettleThread(thread);
                  }}
                >
                  <CheckCircle2 size={13} /> {thread.settled ? "Mark active" : "Mark settled"}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="mb-thread-menu-item"
                  onClick={() => {
                    setMenuOpenId(null);
                    void onArchiveThread(thread);
                  }}
                >
                  <Archive size={13} /> {thread.archived ? "Restore" : "Archive"}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  const settledAndArchived = [...grouped.settled, ...grouped.archived];

  return (
    <aside className="mb-sidebar" aria-label="Chat threads" data-testid="mb-sidebar">
      {deliveries?.error && <button type="button" className="mb-btn-ghost" onClick={() => void deliveries.refresh()}>
        {t("Delivery status unavailable")} · {t("Retry")}
      </button>}
      <div className="mb-sidebar-head">
        <div className="mb-sidebar-cta-row">
          <button
            type="button"
            className="mb-btn-primary mb-new-chat-btn"
            data-testid="mb-new-chat-btn"
            onClick={() => onCreateThread("project")}
          >
            <Plus size={14} strokeWidth={2.2} />
            <span>{t("New chat")}</span>
          </button>
          <button
            type="button"
            className="mb-btn-ghost mb-scratch-btn"
            data-testid="mb-new-scratch-btn"
            title="Start a lightweight scratch chat"
            onClick={() => onCreateThread("scratch")}
          >
            <FilePlus2 size={14} strokeWidth={1.9} />
            <span>Scratch</span>
          </button>
          {onClose && <button type="button" className="mb-icon-btn" aria-label={t("Close thread list")} onClick={onClose}>
            <X size={16} />
          </button>}
        </div>

        <div className="mb-search-box">
          <Search size={13} className="mb-search-icon" aria-hidden="true" />
          <input
            type="search"
            className="mb-search-input"
            aria-label="Search messages (FTS5)"
            data-testid="mb-fts-search-input"
            placeholder="Search conversations…"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="mb-icon-btn"
              aria-label="Clear search"
              onClick={() => setSearchQuery("")}
            >
              <X size={12} />
            </button>
          )}
        </div>
      </div>

      {searchQuery.trim() ? (
        <div className="mb-search-results" data-testid="mb-fts-search-results">
          <div className="mb-bucket-header">
            <span>Search results</span>
            <span className="mb-bucket-count">
              {searching ? "…" : searchHits.length}
            </span>
          </div>
          {searchHits.length ? (
            searchHits.map((hit) => (
              <button
                key={`${hit.thread_id}:${hit.message_id}`}
                type="button"
                className="mb-search-hit"
                onClick={() => {
                  onSelectThread(hit.thread_id);
                  setSearchQuery("");
                }}
              >
                <div className="mb-search-hit-top">
                  <span className="mb-search-hit-title">
                    {chatTitle(hit.thread_title, hit.thread_id, projectId, t)}
                  </span>
                  <span className="mb-search-hit-role">{hit.role}</span>
                </div>
                <p className="mb-search-hit-snippet">
                  {renderHighlightedSnippet(hit.snippet)}
                </p>
              </button>
            ))
          ) : (
            <p className="mb-empty-note">
              {searching ? "Searching index…" : "No matching messages."}
            </p>
          )}
        </div>
      ) : (
        <div className="mb-thread-scroll">
          {(["needs_you", "working", "pinned", "active"] as const).map((bucket) => {
            const list = grouped[bucket];
            if (!list.length && bucket !== "needs_you") return null;
            if (!list.length && bucket === "needs_you" && (counts.needs_you ?? 0) === 0) {
              return null;
            }
            const meta = BUCKET_META[bucket];
            return (
              <section
                key={bucket}
                className={`mb-bucket mb-bucket-${bucket}`}
                data-testid={`mb-bucket-${bucket}`}
                aria-label={t(meta.label)}
              >
                <div className="mb-bucket-header">
                  <span className={`mb-bucket-label tone-${meta.tone}`}>
                    {t(meta.label)}
                  </span>
                  <span className={`mb-bucket-count tone-${meta.tone}`}>
                    {list.length}
                  </span>
                </div>
                <div className="mb-bucket-list">{list.map(renderThreadRow)}</div>
              </section>
            );
          })}

          {(settledAndArchived.length > 0 || includeArchived) && (
            <section className="mb-bucket mb-bucket-settled">
              <button
                type="button"
                className="mb-bucket-toggle"
                aria-expanded={settledOpen}
                onClick={() => setSettledOpen((open) => !open)}
              >
                {settledOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <span>{t("Settled & Archived")}</span>
                {!settledOpen && settledAndArchived.some(item => unread.has(item.thread_id)) &&
                  <span className="mb-thread-dot dot-unread" role="img" aria-label={t("Unread updates")} />}
                <span className="mb-bucket-count">{settledAndArchived.length}</span>
              </button>
              {settledOpen && (
                <div className="mb-bucket-list">
                  {settledAndArchived.map(renderThreadRow)}
                  <button
                    type="button"
                    className="mb-text-link mb-archive-toggle"
                    onClick={onToggleIncludeArchived}
                  >
                    {includeArchived ? "Hide archived" : "Show archived threads"}
                  </button>
                </div>
              )}
            </section>
          )}
        </div>
      )}

      <footer className="mb-sidebar-foot">
        <div
          className="mb-hook-badge"
          title={
            gitHooks?.has_hooks
              ? `Verified pre-push hook SHA-256: ${gitHooks.digest}`
              : "No custom pre-push git hook detected"
          }
          data-testid="mb-git-hooks-badge"
        >
          <ShieldCheck size={13} strokeWidth={1.9} />
          <span>
            {gitHooks?.has_hooks
              ? `Hooks · ${gitHooks.digest.replace(/^sha256:/i, "").slice(0, 8)}`
              : "Git hooks · clean"}
          </span>
        </div>
        {!includeArchived && (counts.archived ?? 0) > 0 && (
          <button
            type="button"
            className="mb-text-link"
            onClick={onToggleIncludeArchived}
          >
            +{counts.archived} archived
          </button>
        )}
      </footer>
    </aside>
  );
}
