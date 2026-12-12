import { chatTitle } from "./types";
import { useUiPreferences } from "../../app/UiPreferences";
import { useState } from "react";
import {
  Check,
  Edit3,
  FileText,
  GitBranch,
  Layers,
  PanelLeft,
  PanelRight,
  Sparkles,
  Terminal,
} from "lucide-react";
import type { MainBotDiffResponse, MainBotThreadSummary } from "../../api/mainBotClient";

interface MainBotHeaderProps {
  sidebarOpen: boolean;
  rightOpen: boolean;
  activeThread: MainBotThreadSummary | null;
  effectiveThreadId: string;
  statusBanner: string;
  diff: MainBotDiffResponse | null;
  onToggleSidebar: () => void;
  onToggleRight: () => void;
  onRenameThread: (threadId: string, title: string) => Promise<void>;
  onPromoteScratch: (thread: MainBotThreadSummary) => Promise<void>;
  onOpenDiff: () => void;
  onOpenPrd?: () => void;
  onOpenWorkflow: () => void;
  onOpenTerminal: () => void;
}

export function MainBotHeader({
  sidebarOpen,
  rightOpen,
  activeThread,
  effectiveThreadId,
  statusBanner,
  diff,
  onToggleSidebar,
  onToggleRight,
  onRenameThread,
  onPromoteScratch,
  onOpenDiff,
  onOpenPrd,
  onOpenWorkflow,
  onOpenTerminal,
}: MainBotHeaderProps) {
  const { t } = useUiPreferences();
  const title = chatTitle(activeThread?.title, effectiveThreadId, activeThread?.project_id || "", t);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");

  const diffAdded = diff?.additions ?? diff?.insertions ?? 0;
  const diffRemoved = diff?.deletions ?? 0;
  const hasDiff = diffAdded > 0 || diffRemoved > 0;

  return (
    <>
    <header className="mb-thread-header" data-testid="mb-thread-header">
      <div className="mb-header-left">
        <button
          type="button"
          className="mb-icon-btn"
          aria-label={sidebarOpen ? "Hide thread sidebar" : "Show thread sidebar"}
          title={sidebarOpen ? "Hide threads" : "Show threads"}
          onClick={onToggleSidebar}
        >
          <PanelLeft size={16} />
        </button>

        {editingTitle ? (
          <div className="mb-header-title-edit">
            <input
              type="text"
              autoFocus
              className="mb-inline-input"
              value={titleDraft}
              onChange={(e) => setTitleDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && titleDraft.trim()) {
                  setEditingTitle(false);
                  void onRenameThread(effectiveThreadId, titleDraft.trim());
                } else if (e.key === "Escape") {
                  setEditingTitle(false);
                }
              }}
              onBlur={() => {
                setEditingTitle(false);
                if (titleDraft.trim() && titleDraft.trim() !== activeThread?.title) {
                  void onRenameThread(effectiveThreadId, titleDraft.trim());
                }
              }}
            />
            <button type="button" className="mb-icon-btn" aria-label="Confirm title">
              <Check size={14} />
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="mb-header-title-btn"
            title="Click to rename thread"
            onClick={() => {
              setTitleDraft(title);
              setEditingTitle(true);
            }}
          >
            <h2 className="mb-header-title">{title}</h2>
            <Edit3 size={12} className="mb-title-edit-cue" />
          </button>
        )}

        <span
          className={`mb-scope-pill scope-${activeThread?.scope_kind || "project"}`}
          data-testid="mb-header-scope-badge"
        >
          {activeThread?.scope_kind === "scratch"
            ? "Scratch"
            : activeThread?.scope_kind === "task"
              ? "Task"
              : "Project"}
        </span>

        {activeThread?.scope_kind === "scratch" && (
          <button
            type="button"
            className="mb-btn-ghost mb-btn-xs"
            data-testid="mb-header-promote-btn"
            onClick={() => void onPromoteScratch(activeThread)}
          >
            <Sparkles size={12} /> Promote
          </button>
        )}
      </div>

      <div className="mb-header-right">
        {onOpenPrd && (
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            data-testid="mb-header-prd-btn"
            title="Open PRD Preview & Approve"
            onClick={onOpenPrd}
          >
            <FileText size={13} />
            <span>PRD</span>
          </button>
        )}

        <button
          type="button"
          className="mb-icon-btn"
          aria-label={t("Thread workflows")}
          title={t("Preview and track workflows in this chat")}
          onClick={onOpenWorkflow}
        >
          <Layers size={15} />
        </button>

        <button
          type="button"
          className={`mb-diff-pill ${hasDiff ? "has-changes" : ""}`}
          data-testid="mb-header-diff-pill"
          title={`Open Workspace Diff (${diff?.branch || "workspace"})`}
          onClick={onOpenDiff}
        >
          <GitBranch size={13} />
          <span className="mono mb-diff-branch-label">{diff?.branch || "workspace"}</span>
          {hasDiff ? (
            <>
              <span className="mb-stat-add">+{diffAdded}</span>
              <span className="mb-stat-del">-{diffRemoved}</span>
            </>
          ) : (
            <span className="mb-muted">clean</span>
          )}
        </button>

        <button
          type="button"
          className="mb-btn-ghost mb-btn-sm mb-terminal-launch-btn"
          data-testid="mb-continue-terminal-btn"
          title="Continue in Terminal"
          aria-label="Continue in Terminal"
          onClick={onOpenTerminal}
        >
          <Terminal size={13} />
          <span className="mb-terminal-label">Continue in Terminal</span>
        </button>

        <button
          type="button"
          className={`mb-icon-btn ${rightOpen ? "is-active" : ""}`}
          aria-label={rightOpen ? "Close context panel" : "Open context panel"}
          data-testid="mb-toggle-right-btn"
          title={rightOpen ? "Hide context panel" : "Show Diff, Files, Checkpoints & Memory"}
          onClick={onToggleRight}
        >
          <PanelRight size={16} />
        </button>
      </div>
    </header>
    {statusBanner && (
      <div className="mb-floating-toast" role="status" data-testid="mb-status-banner">
        {statusBanner}
      </div>
    )}
    </>
  );
}
