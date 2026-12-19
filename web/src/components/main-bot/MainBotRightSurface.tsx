import { ProjectHtmlPreview } from "./ProjectHtmlPreview";
import { HtmlPreviewFrame } from "./HtmlPreviewFrame";
import { ChatToolsMenu } from "./ChatToolsMenu";
import type { PrdQuote } from "../prd/prdReadingModel";
import type { ReviewBinding } from "./types";
import type { WorkflowHistory } from "./ThreadWorkflows";
import { MainBotReviewPane } from "./MainBotReviewPane";
import { OperationsPanel, type OperationsContext } from "./OperationsPanel";
import type { useReviewDiff } from "./useReviewDiff";
import { useEffect, useRef, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import {
  ArrowUpRight,
  Brain,
  Users,
  ListChecks,
  Code2,
  Eye,
  FileCode2,
  FileText,
  FolderSearch,
  GitBranch,
  History,
  Layers,
  Lock,
  MessageSquareDashed,
  Plus,
  RotateCcw,
  Save,
  Send,
  ShieldAlert,
  X,
} from "lucide-react";
import {
  createMainBotCheckpoint,
  listMainBotFiles,
  previewMainBotHtml,
  putMainBotMemory,
  readMainBotFile,
  undoMainBotMemory,
  type MainBotCheckpoint,
  type MainBotMemoryResponse,
  type MainBotPrdApproveResult,
  type MainBotThreadPrdList,
} from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
import type { PrdReply } from "./useChatPanels";
import { MainBotPrdPanel } from "./MainBotPrdPanel";
import { MainBotWorkflowPreviewPanel } from "./MainBotWorkflowPreviewPanel";
import {
  relativeTimeShort,
  type MainBotSurfaceTab,
  type MainBotWorkflowPreviewTarget,
  type ReviewNote,
  type SideChatMessage,
} from "./types";

interface MainBotRightSurfaceProps {
  operations: OperationsContext;
  teamPanel: React.ReactNode;
  checkoutId?: string;
  projectId: string;
  conversationId: string;
  threadId: string;
  events: RecentEvent[];
  activeTab: MainBotSurfaceTab;
  userActionRevision: number;
  onPrdListUpdated: (list: MainBotThreadPrdList) => void;
  workflowHistory: WorkflowHistory;
  onSelectTab: (tab: MainBotSurfaceTab) => void;
  onClose: () => void;
  review: ReturnType<typeof useReviewDiff>;
  checkpoints: MainBotCheckpoint[];
  onRefreshCheckpoints: () => Promise<void>;
  onPreviewRewind: (checkpoint: MainBotCheckpoint) => void;
  memory: MainBotMemoryResponse | null;
  onMemoryUpdated: (next: MainBotMemoryResponse) => void;
  reviewNotes: ReviewNote[];
  onAddReviewNote: (note: Omit<ReviewNote, "id" | "createdAt">) => void;
  onRemoveReviewNote: (id: string) => void;
  onSendReviewNotesToComposer: () => void;
  onAttachFileToComposer: (path: string) => void;
  sideMessages: SideChatMessage[];
  sideBusy: boolean;
  onSendSideChat: (prompt: string) => Promise<void>;
  onAddSideReplyToMain: (content: string) => void;
  previewSourceHtml: string;
  onChangePreviewSourceHtml: (html: string) => void;
  workflowPreviewTarget: MainBotWorkflowPreviewTarget | null;
  onChangeWorkflowPreviewTarget: (next: MainBotWorkflowPreviewTarget | null) => void;
  onPrdApproved: (res: MainBotPrdApproveResult) => Promise<void>;
  prdRevision?: number;
  prdReply?: PrdReply;
  prdList?: MainBotThreadPrdList;
  onRequestPrdRevision: (title: string, revision: number, sourcePath: string, quote?: PrdQuote) => void;
  onQuoteStage: (label: string, value: string, binding?: ReviewBinding) => void;
  onApproveProposal?: (reviewEvent?: string) => void;
  onSelectRoute?: () => void;
  proposalBusy: boolean;
  onWorkflowSubmitted: (info: { requestId?: string; runId?: string; routeId?: string }) => Promise<void>;
  onOpenPage?: (page: string) => void;
}

const SURFACE_TABS: Array<{ id: MainBotSurfaceTab; label: string; title: string; icon: typeof GitBranch }> = [
  { id: "diff", label: "Diff", title: "Workspace Git Diff & Review Notes", icon: GitBranch },
  { id: "team", label: "Team", title: "Team", icon: Users },
  { id: "operations", label: "Operations", title: "Operations", icon: ListChecks },
  { id: "prd", label: "PRD", title: "PRD Preview, Diff & Approval", icon: FileText },
  { id: "workflow", label: "Workflow", title: "Workflow Preview & Graph", icon: Layers },
  { id: "files", label: "Files", title: "Project Files Explorer", icon: FolderSearch },
  { id: "checkpoints", label: "Snapshot history", title: "Snapshot history", icon: History },
  { id: "memory", label: "Memory", title: "operator/MEMORY.md & Audit", icon: Brain },
  { id: "side_chat", label: "/btw", title: "Isolated Side Chat (/btw)", icon: MessageSquareDashed },
  { id: "preview", label: "HTML", title: "Safe Prologue-CSP HTML Preview", icon: Eye },
];

export function MainBotRightSurface({
  operations, teamPanel,
  checkoutId,
  projectId,
  conversationId,
  threadId,
  events,
  activeTab,
  userActionRevision,
  onPrdListUpdated,
  workflowHistory,
  onSelectTab,
  onClose,
  review,
  checkpoints,
  onRefreshCheckpoints,
  onPreviewRewind,
  memory,
  onMemoryUpdated,
  reviewNotes,
  onAddReviewNote,
  onRemoveReviewNote,
  onSendReviewNotesToComposer,
  onAttachFileToComposer,
  sideMessages,
  sideBusy,
  onSendSideChat,
  onAddSideReplyToMain,
  previewSourceHtml,
  onChangePreviewSourceHtml,
  workflowPreviewTarget,
  onChangeWorkflowPreviewTarget,
  onPrdApproved,
  onRequestPrdRevision, prdRevision, prdReply, prdList, onQuoteStage, onApproveProposal, onSelectRoute, proposalBusy,
  onWorkflowSubmitted,
  onOpenPage,
}: MainBotRightSurfaceProps) {
  const { t } = useUiPreferences();
  const tabs = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const bar = tabs.current;
    const selected = bar?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!bar || !selected) return;
    const left = selected.getBoundingClientRect().left - bar.getBoundingClientRect().left;
    bar.scrollLeft += left < 0 ? left : Math.max(0, left + selected.offsetWidth - bar.clientWidth);
  }, [activeTab]);
  // Files tab state
  const [fileQuery, setFileQuery] = useState("");
  const [fileList, setFileList] = useState<Array<{ path: string; size: number; kind: string }>>([]);
  const [filePreview, setFilePreview] = useState<{ path: string; content: string; lines: number; truncated: boolean } | null>(null);
  const [filesLoading, setFilesLoading] = useState(false);

  // Checkpoints state
  const [checkpointBusy, setCheckpointBusy] = useState<string | null>(null);
  const [checkpointNotice, setCheckpointNotice] = useState<string>("");

  // Memory tab state
  const [memoryDraft, setMemoryDraft] = useState(memory?.content ?? "");
  const [memoryDirty, setMemoryDirty] = useState(false);
  const [memorySaving, setMemorySaving] = useState(false);
  const [memoryNotice, setMemoryNotice] = useState<{ tone: "ok" | "warn" | "err"; text: string } | null>(null);

  // Side chat state
  const [sideInput, setSideInput] = useState("");

  useEffect(() => setSideInput(""), [threadId]);

  // HTML Preview state
  const [sanitizedHtml, setSanitizedHtml] = useState("");
  const [previewCsp, setPreviewCsp] = useState("");
  const [previewError, setPreviewError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);

  useEffect(() => {
    if (!memoryDirty && memory) {
      setMemoryDraft(memory.content);
    }
  }, [memory, memoryDirty]);

  useEffect(() => {
    if (!projectId) return;
    const timer = window.setTimeout(() => {
      setFilesLoading(true);
      void listMainBotFiles(projectId, fileQuery.trim(), 80, checkoutId)
        .then((res) => setFileList(res.items || []))
        .catch(() => setFileList([]))
        .finally(() => setFilesLoading(false));
    }, 150);
    return () => window.clearTimeout(timer);
  }, [projectId, fileQuery, checkoutId]);

  // Auto-run HTML preview sanitization when previewSourceHtml updates
  useEffect(() => {
    if (!projectId || !previewSourceHtml.trim()) {
      setSanitizedHtml("");
      setPreviewError("");
      return;
    }
    let cancelled = false;
    setPreviewBusy(true);
    void previewMainBotHtml(projectId, previewSourceHtml)
      .then((res) => {
        if (!cancelled) {
          setSanitizedHtml(res.html);
          setPreviewCsp(res.csp);
          setPreviewError("");
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setSanitizedHtml("");
          setPreviewError(err instanceof Error ? err.message : "Preview blocked");
        }
      })
      .finally(() => {
        if (!cancelled) setPreviewBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, previewSourceHtml]);

  const openFile = async (path: string) => {
    try {
      const res = await readMainBotFile(projectId, path, checkoutId);
      setFilePreview(res);
    } catch {
      setFilePreview({ path, content: "(Unable to read file)", lines: 0, truncated: false });
    }
  };

  const handleSaveMemory = async () => {
    setMemorySaving(true);
    setMemoryNotice(null);
    try {
      const res = await putMainBotMemory(projectId, {
        content: memoryDraft,
        actor: "owner",
        reason: "manual_edit",
      });
      onMemoryUpdated(res);
      setMemoryDirty(false);
      if (res.blocked_lines?.length) {
        setMemoryNotice({
          tone: "warn",
          text: `Saved · 14-day Zombie Guard archived ${res.blocked_lines.length} previously deleted line(s).`,
        });
      } else {
        setMemoryNotice({ tone: "ok", text: "Saved to operator/MEMORY.md" });
      }
    } catch (err) {
      setMemoryNotice({
        tone: "err",
        text: err instanceof Error ? err.message : "Failed to save memory",
      });
    } finally {
      setMemorySaving(false);
    }
  };

  const handleUndoMemory = async (entryId: string) => {
    setMemorySaving(true);
    setMemoryNotice(null);
    try {
      const next = await undoMainBotMemory(projectId, entryId);
      onMemoryUpdated(next);
      setMemoryDraft(next.content);
      setMemoryDirty(false);
      setMemoryNotice({ tone: "ok", text: "Restored previous MEMORY.md snapshot" });
    } catch (err) {
      setMemoryNotice({
        tone: "err",
        text: err instanceof Error ? err.message : "Undo rejected",
      });
    } finally {
      setMemorySaving(false);
    }
  };

  const handleCreateCheckpoint = async () => {
    setCheckpointBusy("create");
    setCheckpointNotice("");
    try {
      await createMainBotCheckpoint(projectId, threadId, t("Manual snapshot"), checkoutId);
      await onRefreshCheckpoints();
      setCheckpointNotice(t("Snapshot created."));
    } catch (err) {
      setCheckpointNotice(err instanceof Error ? err.message : "Failed to snapshot");
    } finally {
      setCheckpointBusy(null);
    }
  };

  const submitSidePrompt = async () => {
    const trimmed = sideInput.trim();
    if (!trimmed || sideBusy) return;
    setSideInput("");
    await onSendSideChat(trimmed);
  };

  return (
    <aside
      className="mb-right-surface"
      aria-label={t("Workspace Context Surface")}
      data-testid="mb-right-surface"
    >
      <header className="mb-surface-header">
        <div ref={tabs} className="mb-surface-tabs" role="tablist" aria-label={t("Context tabs")}>
          {SURFACE_TABS.map((tab) => {
            if (tab.id !== activeTab && !["diff", "operations", "files"].includes(tab.id)) return null;
            const Icon = tab.icon;
            const isSelected = activeTab === tab.id;
            const badge =
              tab.id === "diff" && reviewNotes.length > 0
                ? reviewNotes.length
                : tab.id === "checkpoints" && checkpoints.length > 0
                  ? checkpoints.length
                  : null;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                title={t(tab.title)}
                aria-selected={isSelected}
                data-testid={`mb-surface-tab-${tab.id}`}
                className={`mb-surface-tab ${isSelected ? "is-active" : ""}`}
                onClick={() => { if (!isSelected) onSelectTab(tab.id); }}
              >
                <Icon size={13} strokeWidth={1.9} />
                <span>{t(tab.label)}</span>
                {badge !== null && <span className="mb-tab-badge">{badge}</span>}
              </button>
            );
          })}
        </div>
        <ChatToolsMenu onSelect={onSelectTab} />
        <button
          type="button"
          className="mb-icon-btn"
          aria-label={t("Close context panel")}
          title={t("Close context panel")}
          onClick={onClose}
        >
          <X size={15} />
        </button>
      </header>

      <div className="mb-surface-body">
        {activeTab === "team" && teamPanel}
        {activeTab === "operations" && (
          <OperationsPanel {...operations} projectId={projectId} threadId={threadId} checkoutId={checkoutId}
            head={review.diff?.head} onRefresh={review.loadDiff} />
        )}
        {/* 1. DIFF TAB (Zero-unmount preserved via hidden) */}
        <section
          className="mb-surface-pane"
          hidden={activeTab !== "diff"}
          data-testid="mb-pane-diff"
        >
          <MainBotReviewPane
            key={review.scope}
            review={review}
            notes={reviewNotes}
            onAdd={onAddReviewNote}
            onRemove={onRemoveReviewNote}
            onAttach={onSendReviewNotesToComposer}
            onAttachFile={onAttachFileToComposer}
          />
        </section>

        {/* 2. FILES TAB */}
        <section
          className="mb-surface-pane"
          hidden={activeTab !== "files"}
          data-testid="mb-pane-files"
        >
          <div className="mb-pane-toolbar">
            <input
              type="search"
              className="mb-inline-input"
              placeholder={t("Filter workspace files…")}
              value={fileQuery}
              onChange={(e) => setFileQuery(e.target.value)}
            />
          </div>
          {filePreview ? (
            <div className="mb-file-preview-box">
              <div className="mb-file-preview-head">
                <span className="mono">{filePreview.path}</span>
                {!filePreview.truncated && <ProjectHtmlPreview key={JSON.stringify([projectId, checkoutId, filePreview.path])}
                  projectId={projectId} checkoutId={checkoutId} path={filePreview.path} expected={filePreview.content} />}
                <div className="mb-row-actions">
                  <button
                    type="button"
                    className="mb-btn-primary mb-btn-sm"
                    onClick={() => onAttachFileToComposer(filePreview.path)}
                  >
                    <Plus size={12} /> {t("Attach @")}{filePreview.path.split("/").pop()}
                  </button>
                  <button
                    type="button"
                    className="mb-btn-ghost mb-btn-sm"
                    onClick={() => setFilePreview(null)}
                  >
                    {t("Back")}
                  </button>
                </div>
              </div>
              <pre className="mb-code-block mono">{filePreview.content}</pre>
            </div>
          ) : (
            <div className="mb-file-list">
              {filesLoading && !fileList.length ? (
                <p className="mb-empty-note">{t("Scanning project files…")}</p>
              ) : fileList.length ? (
                fileList.map((f) => (
                  <div key={f.path} className="mb-file-row">
                    <button
                      type="button"
                      className="mb-file-open-btn"
                      onClick={() => void openFile(f.path)}
                    >
                      <FileCode2 size={13} />
                      <span className="mono">{f.path}</span>
                    </button>
                    <ProjectHtmlPreview key={JSON.stringify([projectId, checkoutId, f.path])}
                      projectId={projectId} checkoutId={checkoutId} path={f.path} />
                    <button
                      type="button"
                      className="mb-icon-btn"
                      title={t("Attach @file to Composer")}
                      aria-label={`Attach ${f.path}`}
                      onClick={() => onAttachFileToComposer(f.path)}
                    >
                      <Plus size={13} />
                    </button>
                  </div>
                ))
              ) : (
                <p className="mb-empty-note">{t("No files match filter.")}</p>
              )}
            </div>
          )}
        </section>

        {/* 3. CHECKPOINTS TAB */}
        <section
          className="mb-surface-pane"
          hidden={activeTab !== "checkpoints"}
          data-testid="mb-pane-checkpoints"
        >
          <div className="mb-pane-toolbar">
            <span className="mb-pane-title">{t("Snapshot history")}</span>
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-create-checkpoint-btn"
              disabled={checkpointBusy !== null}
              onClick={() => void handleCreateCheckpoint()}
            >
              <Plus size={12} />
              <span>{t("Snapshot now")}</span>
            </button>
          </div>
          {checkpointNotice && (
            <div className="mb-notice-strip" role="status">
              {checkpointNotice}
            </div>
          )}
          {checkpoints.length ? (
            <div className="mb-checkpoint-list">
              {checkpoints.map((chk) => (
                <article key={chk.checkpoint_id} className="mb-checkpoint-card">
                  <div className="mb-checkpoint-head">
                    <span className="mb-checkpoint-title">
                      {chk.prompt_preview || t("Turn snapshot")}
                    </span>
                    <span className="mb-muted">{t(relativeTimeShort(chk.created_at))}</span>
                  </div>
                  <div className="mb-checkpoint-meta mono">
                    <span>{t("tree")} {chk.tree_sha.slice(0, 8)}</span>
                    <span>·</span>
                    <span>{chk.branch || "HEAD"}</span>
                  </div>
                  <div className="mb-checkpoint-actions">
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-sm"
                      data-testid={`mb-rewind-files-${chk.checkpoint_id}`}
                      disabled={checkpointBusy !== null}
                      onClick={() => onPreviewRewind(chk)}
                    >
                      <RotateCcw size={12} /> {t("Preview rewind")}
                    </button>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <div className="mb-surface-empty">
              <History size={20} strokeWidth={1.6} />
              <p>{t("No snapshots yet.")}</p>
              <span className="mb-muted">
                {t("A snapshot is taken before an editable turn. You can also create one manually.")}
              </span>
            </div>
          )}
        </section>

        {/* 4. MEMORY TAB */}
        <section
          className="mb-surface-pane"
          hidden={activeTab !== "memory"}
          data-testid="mb-pane-memory"
        >
          <div className="mb-pane-toolbar mb-memory-toolbar">
            <div className="mb-memory-title-stack">
              <span className="mb-pane-title mono">operator/MEMORY.md</span>
              <span className="mb-guard-pill" title={t("Deleted lines cannot be silently re-added by agents for 14 days")}>
                <ShieldAlert size={11} /> {t("14d Zombie Guard (")}{memory?.recent_deleted_count ?? 0})
              </span>
            </div>
            <button
              type="button"
              className={memoryDirty ? "mb-btn-primary mb-btn-sm" : "mb-btn-ghost mb-btn-sm"}
              data-testid="mb-memory-save-btn"
              disabled={memorySaving || !memoryDirty}
              onClick={() => void handleSaveMemory()}
            >
              <Save size={12} /> {memoryDirty ? t("Save") : t("Saved")}
            </button>
          </div>
          {memoryNotice && (
            <div className={`mb-notice-strip tone-${memoryNotice.tone}`} role="status">
              {memoryNotice.text}
            </div>
          )}
          <textarea
            className="mb-memory-editor mono"
            aria-label={t("Project MEMORY.md")}
            data-testid="mb-memory-editor"
            rows={12}
            placeholder="# Project Working Memory&#10;- Preferred architecture conventions, commands, constraints…"
            value={memoryDraft}
            onChange={(e) => {
              setMemoryDraft(e.target.value);
              setMemoryDirty(true);
            }}
          />
          <div className="mb-memory-audit">
            <h4 className="mb-subhead">{t("Audit History")}</h4>
            {memory?.history?.length ? (
              <div className="mb-audit-list">
                {memory.history.slice(0, 12).map((entry) => (
                  <div key={entry.entry_id} className="mb-audit-row">
                    <div className="mb-audit-meta">
                      <span className="mb-audit-actor">{entry.actor}</span>
                      <span className="mb-muted">{entry.reason}</span>
                      <span className="mb-muted">{relativeTimeShort(String((entry as { created_at?: string }).created_at || entry.ts || ""))}</span>
                    </div>
                    {entry.undoable ? (
                      <button
                        type="button"
                        className="mb-btn-ghost mb-btn-sm"
                        disabled={memorySaving}
                        onClick={() => void handleUndoMemory(entry.entry_id)}
                      >
                        <RotateCcw size={11} /> {t("Undo")}
                      </button>
                    ) : (
                      <span className="mb-redacted-badge" title={t("Redacted secrets cannot be undone")}>
                        <Lock size={11} /> {t("Redacted")}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="mb-empty-note">{t("No memory edits recorded yet.")}</p>
            )}
          </div>
        </section>

        {/* 5. SIDE CHAT (/btw) TAB */}
        <section
          className="mb-surface-pane mb-side-chat-pane"
          hidden={activeTab !== "side_chat"}
          data-testid="mb-pane-side-chat"
        >
          <div className="mb-pane-toolbar">
            <span className="mb-pane-title">{t("Side Chat (/btw)")}</span>
            <span className="mb-muted">{t("Isolated from main context")}</span>
          </div>
          <div className="mb-side-messages">
            {sideMessages.length ? (
              sideMessages.map((msg) => (
                <article key={msg.id} className={`mb-side-msg role-${msg.role}`}>
                  <div className="mb-side-msg-head">
                    <span>{msg.role === "user" ? t("You") : t("Agent · /btw")}</span>
                    {msg.role === "assistant" && msg.content.trim() && (
                      <button
                        type="button"
                        className="mb-btn-ghost mb-btn-sm"
                        data-testid="mb-side-add-to-chat-btn"
                        onClick={() => onAddSideReplyToMain(msg.content)}
                      >
                        <ArrowUpRight size={12} /> {t("Add to Chat")}
                      </button>
                    )}
                  </div>
                  <div className="mb-side-msg-body">{msg.content || (msg.status === "streaming" ? "Thinking…" : "")}</div>
                </article>
              ))
            ) : (
              <div className="mb-surface-empty">
                <MessageSquareDashed size={20} strokeWidth={1.6} />
                <p>{t("Ask a quick side question")}</p>
                <span className="mb-muted">
                  {t("Use /btw in the main composer or ask here without polluting the active thread's context window.")}
                </span>
              </div>
            )}
          </div>
          <div className="mb-side-input-row">
            <input
              type="text"
              className="mb-inline-input"
              data-testid="mb-side-chat-input"
              placeholder={t("Ask a side question…")}
              value={sideInput}
              disabled={sideBusy}
              onChange={(e) => setSideInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void submitSidePrompt();
                }
              }}
            />
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-side-chat-send-btn"
              disabled={sideBusy || !sideInput.trim()}
              onClick={() => void submitSidePrompt()}
            >
              <Send size={12} />
            </button>
          </div>
        </section>

        {/* 6. SAFE HTML PREVIEW TAB */}
        <section
          className="mb-surface-pane mb-preview-pane"
          hidden={activeTab !== "preview"}
          data-testid="mb-pane-preview"
        >
          <div className="mb-pane-toolbar">
            <span className="mb-pane-title">{t("Prologue-CSP HTML Preview")}</span>
            {previewCsp && <span className="mb-guard-pill">sandbox=allow-scripts</span>}
          </div>
          {previewError && (
            <div className="mb-notice-strip tone-err" role="alert">
              {previewError}
            </div>
          )}
          <details className="mb-preview-source-details">
            <summary>
              <Code2 size={12} /> {t("Edit HTML source")}
            </summary>
            <textarea
              className="mb-memory-editor mono"
              data-testid="mb-html-preview-source"
              rows={5}
              placeholder="<div style='padding:16px;font-family:sans-serif'>Hello Preview</div>"
              value={previewSourceHtml}
              onChange={(e) => onChangePreviewSourceHtml(e.target.value)}
            />
          </details>
          {previewBusy ? (
            <p className="mb-empty-note">{t("Applying Prologue CSP…")}</p>
          ) : sanitizedHtml ? (
            <HtmlPreviewFrame html={sanitizedHtml} title={t("Sanitized HTML Preview")} />
          ) : (
            <div className="mb-surface-empty">
              <Eye size={20} strokeWidth={1.6} />
              <p>{t("No HTML preview active")}</p>
              <span className="mb-muted">
                {t("Click “Preview HTML” on any HTML code block in the chat, or paste HTML above to inspect safely under strict Prologue CSP.")}
              </span>
            </div>
          )}
        </section>

        <section
          className={`mb-surface-pane ${activeTab === "prd" ? "is-active" : ""}`}
          hidden={activeTab !== "prd"}
          data-testid="mb-pane-prd"
        >
          {activeTab === "prd" && (
            <MainBotPrdPanel
              key={JSON.stringify([projectId, conversationId, threadId, userActionRevision])}
              initialRevision={prdRevision}
              initialReply={prdReply}
              observedList={prdList}
              onClose={onClose}
              onListUpdated={onPrdListUpdated}
              projectId={projectId}
              conversationId={conversationId}
              threadId={threadId}
              onPrdApproved={onPrdApproved}
              onRequestRevision={onRequestPrdRevision}
            />
          )}
        </section>

        <section
          className={`mb-surface-pane ${activeTab === "workflow" ? "is-active" : ""}`}
          hidden={activeTab !== "workflow"}
          data-testid="mb-pane-workflow"
        >
          {activeTab === "workflow" && (
            <MainBotWorkflowPreviewPanel
              key={JSON.stringify([projectId, conversationId, threadId, workflowPreviewTarget])}
              projectId={projectId}
              conversationId={conversationId}
              threadId={threadId}
              target={workflowPreviewTarget}
              workflowHistory={workflowHistory}
              events={events}
              onTargetChange={onChangeWorkflowPreviewTarget}
              onApproveProposal={onApproveProposal}
              proposalBusy={proposalBusy}
              onQuoteStage={onQuoteStage}
              onSelectRoute={onSelectRoute}
              onWorkflowSubmitted={onWorkflowSubmitted}
              onOpenPage={onOpenPage}
            />
          )}
        </section>
      </div>
    </aside>
  );
}
