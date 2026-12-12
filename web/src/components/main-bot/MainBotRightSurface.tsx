import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Brain,
  Check,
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
  RefreshCw,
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
  rewindMainBotThread,
  undoMainBotMemory,
  type MainBotCheckpoint,
  type MainBotDiffResponse,
  type MainBotMemoryResponse,
  type MainBotPrdApproveResult,
} from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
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
  checkoutId?: string;
  projectId: string;
  conversationId: string;
  threadId: string;
  events: RecentEvent[];
  activeTab: MainBotSurfaceTab;
  userActionRevision: number;
  onSelectTab: (tab: MainBotSurfaceTab) => void;
  onClose: () => void;
  diff: MainBotDiffResponse | null;
  onRefreshDiff: () => Promise<void>;
  checkpoints: MainBotCheckpoint[];
  onRefreshCheckpoints: () => Promise<void>;
  onAfterRewind: (info: { checkpointId: string; restoreFiles: boolean }) => Promise<void>;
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
  onRequestPrdRevision: (title: string, revision: number, sourcePath: string) => void;
  onWorkflowSubmitted: (info: { requestId?: string; runId?: string; routeId?: string }) => Promise<void>;
  onOpenPage?: (page: string) => void;
}

interface ParsedDiffLine {
  key: string;
  file: string;
  lineNumber: number;
  kind: "header" | "hunk" | "add" | "del" | "context";
  text: string;
}

function parseUnifiedDiff(raw: string): ParsedDiffLine[] {
  const rows: ParsedDiffLine[] = [];
  let currentFile = "";
  let lineNo = 0;
  const lines = raw.split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith("diff --git ")) {
      const m = line.match(/ b\/(.+)$/);
      currentFile = m ? m[1] : currentFile;
      rows.push({ key: `h-${i}`, file: currentFile, lineNumber: 0, kind: "header", text: currentFile || line });
      continue;
    }
    if (line.startsWith("+++ ") || line.startsWith("--- ") || line.startsWith("index ")) {
      continue;
    }
    if (line.startsWith("@@ ")) {
      const m = line.match(/\+(\d+)/);
      lineNo = m ? Math.max(0, Number(m[1]) - 1) : 0;
      rows.push({ key: `k-${i}`, file: currentFile, lineNumber: lineNo, kind: "hunk", text: line });
      continue;
    }
    if (line.startsWith("+")) {
      lineNo += 1;
      rows.push({ key: `a-${i}`, file: currentFile, lineNumber: lineNo, kind: "add", text: line });
    } else if (line.startsWith("-")) {
      rows.push({ key: `d-${i}`, file: currentFile, lineNumber: Math.max(1, lineNo), kind: "del", text: line });
    } else {
      lineNo += 1;
      rows.push({ key: `c-${i}`, file: currentFile, lineNumber: lineNo, kind: "context", text: line });
    }
  }
  return rows;
}

const SURFACE_TABS: Array<{ id: MainBotSurfaceTab; label: string; title: string; icon: typeof GitBranch }> = [
  { id: "diff", label: "Diff", title: "Workspace Git Diff & Review Notes", icon: GitBranch },
  { id: "prd", label: "PRD", title: "PRD Preview, Diff & Approval", icon: FileText },
  { id: "workflow", label: "Workflow", title: "Workflow Preview & Graph", icon: Layers },
  { id: "files", label: "Files", title: "Project Files Explorer", icon: FolderSearch },
  { id: "checkpoints", label: "Saved", title: "Git Ref Checkpoints & Rewind", icon: History },
  { id: "memory", label: "Memory", title: "operator/MEMORY.md & Audit", icon: Brain },
  { id: "side_chat", label: "/btw", title: "Isolated Side Chat (/btw)", icon: MessageSquareDashed },
  { id: "preview", label: "HTML", title: "Safe Prologue-CSP HTML Preview", icon: Eye },
];

export function MainBotRightSurface({
  checkoutId,
  projectId,
  conversationId,
  threadId,
  events,
  activeTab,
  onSelectTab,
  onClose,
  diff,
  onRefreshDiff,
  checkpoints,
  onRefreshCheckpoints,
  onAfterRewind,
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
  onRequestPrdRevision,
  onWorkflowSubmitted,
  onOpenPage,
}: MainBotRightSurfaceProps) {
  // Diff review note inline editor state
  const [selectedDiffLine, setSelectedDiffLine] = useState<ParsedDiffLine | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [diffRefreshing, setDiffRefreshing] = useState(false);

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

  const parsedDiff = useMemo(() => parseUnifiedDiff(diff?.diff || ""), [diff?.diff]);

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
      await createMainBotCheckpoint(projectId, threadId, "Manual snapshot", checkoutId);
      await onRefreshCheckpoints();
      setCheckpointNotice("Snapshot captured under hidden refs/zf-checkpoints.");
    } catch (err) {
      setCheckpointNotice(err instanceof Error ? err.message : "Failed to snapshot");
    } finally {
      setCheckpointBusy(null);
    }
  };

  const handleRewind = async (checkpointId: string, restoreFiles: boolean) => {
    setCheckpointBusy(`${checkpointId}:${restoreFiles ? "files" : "chat"}`);
    setCheckpointNotice("");
    try {
      await rewindMainBotThread(projectId, threadId, checkpointId, restoreFiles, checkoutId);
      await onAfterRewind({ checkpointId, restoreFiles });
      setCheckpointNotice(
        restoreFiles
          ? "Rewound conversation & restored workspace files from checkpoint."
          : "Rewound conversation context (workspace files untouched).",
      );
    } catch (err) {
      setCheckpointNotice(err instanceof Error ? err.message : "Rewind failed");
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
      aria-label="Workspace Context Surface"
      data-testid="mb-right-surface"
    >
      <header className="mb-surface-header">
        <div className="mb-surface-tabs" role="tablist" aria-label="Context tabs">
          {SURFACE_TABS.map((tab) => {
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
                title={tab.title}
                aria-selected={isSelected}
                data-testid={`mb-surface-tab-${tab.id}`}
                className={`mb-surface-tab ${isSelected ? "is-active" : ""}`}
                onClick={() => onSelectTab(tab.id)}
              >
                <Icon size={13} strokeWidth={1.9} />
                <span>{tab.label}</span>
                {badge !== null && <span className="mb-tab-badge">{badge}</span>}
              </button>
            );
          })}
        </div>
        <button
          type="button"
          className="mb-icon-btn"
          aria-label="Close context panel"
          title="Close panel"
          onClick={onClose}
        >
          <X size={15} />
        </button>
      </header>

      <div className="mb-surface-body">
        {/* 1. DIFF TAB (Zero-unmount preserved via hidden) */}
        <section
          className="mb-surface-pane"
          hidden={activeTab !== "diff"}
          data-testid="mb-pane-diff"
        >
          <div className="mb-pane-toolbar">
            <div className="mb-diff-summary-meta">
              <span className="mono mb-branch-chip">
                <GitBranch size={12} /> {diff?.branch || "workspace"}
              </span>
              <span className="mb-stat-add">+{diff?.additions ?? diff?.insertions ?? 0}</span>
              <span className="mb-stat-del">-{diff?.deletions ?? 0}</span>
            </div>
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              disabled={diffRefreshing}
              onClick={() => {
                setDiffRefreshing(true);
                void onRefreshDiff().finally(() => setDiffRefreshing(false));
              }}
            >
              <RefreshCw size={12} className={diffRefreshing ? "mb-spin" : ""} />
              <span>Refresh</span>
            </button>
          </div>

          {reviewNotes.length > 0 && (
            <div className="mb-review-notes-banner" data-testid="mb-review-notes-banner">
              <div className="mb-review-notes-head">
                <span>
                  {reviewNotes.length} Review {reviewNotes.length === 1 ? "Note" : "Notes"} ready
                </span>
                <button
                  type="button"
                  className="mb-btn-primary mb-btn-sm"
                  data-testid="mb-send-review-notes-btn"
                  onClick={onSendReviewNotesToComposer}
                >
                  <Send size={12} />
                  <span>Send {reviewNotes.length} to chat</span>
                </button>
              </div>
              <div className="mb-review-notes-list">
                {reviewNotes.map((rn) => (
                  <div key={rn.id} className="mb-review-note-chip">
                    <span className="mono">{rn.file}:{rn.lineNumber}</span>
                    <span className="mb-review-note-text">{rn.note}</span>
                    <button
                      type="button"
                      className="mb-icon-btn"
                      aria-label="Remove review note"
                      onClick={() => onRemoveReviewNote(rn.id)}
                    >
                      <X size={11} />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {diff?.files?.length ? (
            <div className="mb-diff-files-strip">
              {diff.files.map((f) => (
                <button
                  key={f.path}
                  type="button"
                  className="mb-diff-file-pill"
                  onClick={() => onAttachFileToComposer(f.path)}
                  title="Click to attach @file to Composer"
                >
                  <FileCode2 size={12} />
                  <span className="mono">{f.path}</span>
                  <span className="mb-stat-add">+{f.additions ?? f.insertions ?? 0}</span>
                  <span className="mb-stat-del">-{f.deletions}</span>
                </button>
              ))}
            </div>
          ) : null}

          {parsedDiff.length ? (
            <div className="mb-diff-code" data-testid="mb-diff-viewer">
              <p className="mb-pane-hint">Click any code line to attach an inline review note.</p>
              {parsedDiff.map((row) => {
                if (row.kind === "header") {
                  return (
                    <div key={row.key} className="mb-diff-file-header mono">
                      {row.text}
                    </div>
                  );
                }
                if (row.kind === "hunk") {
                  return (
                    <div key={row.key} className="mb-diff-hunk mono">
                      {row.text}
                    </div>
                  );
                }
                const isCommenting = selectedDiffLine?.key === row.key;
                return (
                  <div key={row.key}>
                    <button
                      type="button"
                      className={`mb-diff-line kind-${row.kind} ${isCommenting ? "is-selected" : ""}`}
                      data-testid={`mb-diff-line-${row.kind}`}
                      onClick={() => {
                        setSelectedDiffLine(isCommenting ? null : row);
                        setNoteDraft("");
                      }}
                    >
                      <span className="mb-diff-ln mono">{row.lineNumber}</span>
                      <span className="mb-diff-txt mono">{row.text || " "}</span>
                    </button>
                    {isCommenting && (
                      <div className="mb-diff-note-editor">
                        <input
                          type="text"
                          autoFocus
                          className="mb-inline-input"
                          data-testid="mb-diff-note-input"
                          placeholder={`Review note on ${row.file}:${row.lineNumber}…`}
                          value={noteDraft}
                          onChange={(e) => setNoteDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && noteDraft.trim()) {
                              e.preventDefault();
                              onAddReviewNote({
                                file: row.file || "workspace",
                                lineNumber: row.lineNumber,
                                lineText: row.text,
                                note: noteDraft.trim(),
                              });
                              setSelectedDiffLine(null);
                              setNoteDraft("");
                            } else if (e.key === "Escape") {
                              setSelectedDiffLine(null);
                            }
                          }}
                        />
                        <button
                          type="button"
                          className="mb-btn-primary mb-btn-sm"
                          data-testid="mb-diff-note-save-btn"
                          disabled={!noteDraft.trim()}
                          onClick={() => {
                            if (!noteDraft.trim()) return;
                            onAddReviewNote({
                              file: row.file || "workspace",
                              lineNumber: row.lineNumber,
                              lineText: row.text,
                              note: noteDraft.trim(),
                            });
                            setSelectedDiffLine(null);
                            setNoteDraft("");
                          }}
                        >
                          <Check size={12} /> Add
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="mb-surface-empty">
              <GitBranch size={20} strokeWidth={1.6} />
              <p>Working tree is clean.</p>
              <span className="mb-muted">Uncommitted edits will appear here with line-level review notes.</span>
            </div>
          )}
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
              placeholder="Filter workspace files…"
              value={fileQuery}
              onChange={(e) => setFileQuery(e.target.value)}
            />
          </div>
          {filePreview ? (
            <div className="mb-file-preview-box">
              <div className="mb-file-preview-head">
                <span className="mono">{filePreview.path}</span>
                <div className="mb-row-actions">
                  <button
                    type="button"
                    className="mb-btn-primary mb-btn-sm"
                    onClick={() => onAttachFileToComposer(filePreview.path)}
                  >
                    <Plus size={12} /> Attach @{filePreview.path.split("/").pop()}
                  </button>
                  <button
                    type="button"
                    className="mb-btn-ghost mb-btn-sm"
                    onClick={() => setFilePreview(null)}
                  >
                    Back
                  </button>
                </div>
              </div>
              <pre className="mb-code-block mono">{filePreview.content}</pre>
            </div>
          ) : (
            <div className="mb-file-list">
              {filesLoading && !fileList.length ? (
                <p className="mb-empty-note">Scanning project files…</p>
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
                    <button
                      type="button"
                      className="mb-icon-btn"
                      title="Attach @file to Composer"
                      aria-label={`Attach ${f.path}`}
                      onClick={() => onAttachFileToComposer(f.path)}
                    >
                      <Plus size={13} />
                    </button>
                  </div>
                ))
              ) : (
                <p className="mb-empty-note">No files match filter.</p>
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
            <span className="mb-pane-title">Git Ref Checkpoints</span>
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-create-checkpoint-btn"
              disabled={checkpointBusy !== null}
              onClick={() => void handleCreateCheckpoint()}
            >
              <Plus size={12} />
              <span>Snapshot now</span>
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
                      {chk.prompt_preview || "Turn checkpoint"}
                    </span>
                    <span className="mb-muted">{relativeTimeShort(chk.created_at)}</span>
                  </div>
                  <div className="mb-checkpoint-meta mono">
                    <span>tree {chk.tree_sha.slice(0, 8)}</span>
                    <span>·</span>
                    <span>{chk.branch || "HEAD"}</span>
                  </div>
                  <div className="mb-checkpoint-actions">
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-sm"
                      data-testid={`mb-rewind-chat-${chk.checkpoint_id}`}
                      disabled={checkpointBusy !== null}
                      onClick={() => void handleRewind(chk.checkpoint_id, false)}
                    >
                      <RotateCcw size={12} /> Rewind Chat
                    </button>
                    <button
                      type="button"
                      className="mb-btn-danger-ghost mb-btn-sm"
                      data-testid={`mb-rewind-files-${chk.checkpoint_id}`}
                      disabled={checkpointBusy !== null}
                      onClick={() => void handleRewind(chk.checkpoint_id, true)}
                    >
                      <AlertTriangle size={12} /> Chat + Files
                    </button>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <div className="mb-surface-empty">
              <History size={20} strokeWidth={1.6} />
              <p>No checkpoints yet.</p>
              <span className="mb-muted">
                Every writable turn automatically snapshots your working tree under hidden refs/zf-checkpoints without polluting git branches.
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
              <span className="mb-guard-pill" title="Deleted lines cannot be silently re-added by agents for 14 days">
                <ShieldAlert size={11} /> 14d Zombie Guard ({memory?.recent_deleted_count ?? 0})
              </span>
            </div>
            <button
              type="button"
              className={memoryDirty ? "mb-btn-primary mb-btn-sm" : "mb-btn-ghost mb-btn-sm"}
              data-testid="mb-memory-save-btn"
              disabled={memorySaving || !memoryDirty}
              onClick={() => void handleSaveMemory()}
            >
              <Save size={12} /> {memoryDirty ? "Save" : "Saved"}
            </button>
          </div>
          {memoryNotice && (
            <div className={`mb-notice-strip tone-${memoryNotice.tone}`} role="status">
              {memoryNotice.text}
            </div>
          )}
          <textarea
            className="mb-memory-editor mono"
            aria-label="Project MEMORY.md"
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
            <h4 className="mb-subhead">Audit History</h4>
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
                        <RotateCcw size={11} /> Undo
                      </button>
                    ) : (
                      <span className="mb-redacted-badge" title="Redacted secrets cannot be undone">
                        <Lock size={11} /> Redacted
                      </span>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <p className="mb-empty-note">No memory edits recorded yet.</p>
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
            <span className="mb-pane-title">Side Chat (/btw)</span>
            <span className="mb-muted">Isolated from main context</span>
          </div>
          <div className="mb-side-messages">
            {sideMessages.length ? (
              sideMessages.map((msg) => (
                <article key={msg.id} className={`mb-side-msg role-${msg.role}`}>
                  <div className="mb-side-msg-head">
                    <span>{msg.role === "user" ? "You" : "Agent · /btw"}</span>
                    {msg.role === "assistant" && msg.content.trim() && (
                      <button
                        type="button"
                        className="mb-btn-ghost mb-btn-sm"
                        data-testid="mb-side-add-to-chat-btn"
                        onClick={() => onAddSideReplyToMain(msg.content)}
                      >
                        <ArrowUpRight size={12} /> Add to Chat
                      </button>
                    )}
                  </div>
                  <div className="mb-side-msg-body">{msg.content || (msg.status === "streaming" ? "Thinking…" : "")}</div>
                </article>
              ))
            ) : (
              <div className="mb-surface-empty">
                <MessageSquareDashed size={20} strokeWidth={1.6} />
                <p>Ask a quick side question</p>
                <span className="mb-muted">
                  Use /btw in the main composer or ask here without polluting the active thread&apos;s context window.
                </span>
              </div>
            )}
          </div>
          <div className="mb-side-input-row">
            <input
              type="text"
              className="mb-inline-input"
              data-testid="mb-side-chat-input"
              placeholder="Ask a side question…"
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
            <span className="mb-pane-title">Prologue-CSP HTML Preview</span>
            {previewCsp && <span className="mb-guard-pill">sandbox=allow-scripts</span>}
          </div>
          {previewError && (
            <div className="mb-notice-strip tone-err" role="alert">
              {previewError}
            </div>
          )}
          <details className="mb-preview-source-details">
            <summary>
              <Code2 size={12} /> Edit HTML source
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
            <p className="mb-empty-note">Applying Prologue CSP…</p>
          ) : sanitizedHtml ? (
            <iframe
              className="mb-preview-iframe"
              title="Sanitized HTML Preview"
              data-testid="mb-html-preview-iframe"
              sandbox="allow-scripts"
              srcDoc={sanitizedHtml}
            />
          ) : (
            <div className="mb-surface-empty">
              <Eye size={20} strokeWidth={1.6} />
              <p>No HTML preview active</p>
              <span className="mb-muted">
                Click &ldquo;Preview HTML&rdquo; on any HTML code block in the chat, or paste HTML above to inspect safely under strict Prologue CSP.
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
              projectId={projectId}
              conversationId={conversationId}
              threadId={threadId}
              target={workflowPreviewTarget}
              events={events}
              onTargetChange={onChangeWorkflowPreviewTarget}
              onWorkflowSubmitted={onWorkflowSubmitted}
              onOpenPage={onOpenPage}
            />
          )}
        </section>
      </div>
    </aside>
  );
}
