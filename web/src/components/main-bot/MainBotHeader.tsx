import { ChatToolsMenu } from "./ChatToolsMenu";
import "./threadUnread.css";
import type { MainBotSurfaceTab } from "./types";
import { chatTitle } from "./types";
import { useUiPreferences } from "../../app/UiPreferences";
import { useState } from "react";
import {
  Check,
  Edit3,
  FileDiff,
  PanelLeft,
  Minimize2,
  PanelRight,
  Sparkles,
  Users, Orbit,
} from "lucide-react";
import type { MainBotDiffResponse, MainBotThreadSummary } from "../../api/mainBotClient";

interface MainBotHeaderProps {
  workspaceTools?: React.ReactNode;
  sidebarOpen: boolean;
  hasUnread: boolean;
  needsCount: number;
  teamCount: number;
  onSwarm?: ()=>void;
  swarmLabel?: string;
  newChatActions?: React.ReactNode;
  rightOpen: boolean;
  activeThread: MainBotThreadSummary | null;
  effectiveThreadId: string;
  statusBanner: string;
  diff: MainBotDiffResponse | null;
  compact: boolean;
  focused: boolean;
  onToggleFocus: () => void;
  onToggleSidebar: () => void;
  onToggleRight: () => void;
  onRenameThread: (threadId: string, title: string) => Promise<void>;
  onPromoteScratch: (thread: MainBotThreadSummary) => Promise<void>;
  onOpenDiff: () => void;
  activity?: { label: string; tone: "active" | "attention"; open: () => void };
  onSelectTool: (tab: MainBotSurfaceTab) => void;
  canResume: boolean;
  onOpenTerminal: () => void;
}

export function MainBotHeader({
  workspaceTools,
  sidebarOpen,
  hasUnread,
  needsCount, teamCount, onSwarm, swarmLabel,
  newChatActions,
  rightOpen,
  activeThread,
  effectiveThreadId,
  statusBanner,
  diff,
  onToggleSidebar, compact, focused, onToggleFocus,
  onToggleRight,
  onRenameThread,
  onPromoteScratch,
  onOpenDiff,
  activity,
  onSelectTool,
  canResume,
  onOpenTerminal,
}: MainBotHeaderProps) {
  const { t, text } = useUiPreferences();
  const title = chatTitle(activeThread?.title, effectiveThreadId, activeThread?.project_id || "", t);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");

  const sidebarLabel = t(sidebarOpen ? "Hide thread sidebar" : "Show thread sidebar");
  const unreadHint = !sidebarOpen && hasUnread ? t("Unread updates") : "";
  const needsHint = !sidebarOpen && needsCount > 0 ? `${t("Needs You")} · ${needsCount}` : "";
  const hint = [unreadHint, needsHint].filter(Boolean).join(" · ");
  const diffAdded = diff?.additions ?? diff?.insertions ?? 0;
  const diffRemoved = diff?.deletions ?? 0;
  const hasDiff = diffAdded > 0 || diffRemoved > 0;

  return (
    <>
    <header className="mb-thread-header" data-testid="mb-thread-header">
      <div className="mb-thread-actions">
        <button
          type="button"
          className="mb-icon-btn mb-thread-toggle"
          aria-label={sidebarLabel}
          aria-description={hint || undefined}
          aria-expanded={sidebarOpen}
          data-testid="mb-thread-toggle"
          data-unread={!!unreadHint}
          title={hint ? `${sidebarLabel} · ${hint}` : sidebarLabel}
          onClick={onToggleSidebar}
        >
          <PanelLeft size={16} />
          {needsHint && <span className="mb-thread-needs-count" data-testid="mb-thread-needs-count" aria-hidden="true">
            {needsCount > 99 ? "99+" : needsCount}
          </span>}
        </button>
        {newChatActions}
      </div>
      <div className="mb-header-left">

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
            <button type="button" className="mb-icon-btn" aria-label={t("Confirm title")}>
              <Check size={14} />
            </button>
          </div>
        ) : (
          <h1 className="mb-thread-heading">
            <button
              type="button"
              className="mb-header-title-btn"
              title={t("Click to rename thread")}
              onClick={() => {
                setTitleDraft(title);
                setEditingTitle(true);
              }}
            >
              <span className="mb-header-title">{title}</span>
              <Edit3 size={12} className="mb-title-edit-cue" />
            </button>
          </h1>
        )}

        <span
          className={`mb-scope-pill scope-${activeThread?.scope_kind || "project"}`}
          data-testid="mb-header-scope-badge"
        >
          {activeThread?.scope_kind === "scratch"
            ? t("Scratch")
            : activeThread?.scope_kind === "task"
              ? t("Task")
              : t("Project")}
        </span>

        {activeThread?.scope_kind === "scratch" && (
          <button
            type="button"
            className="mb-btn-ghost mb-btn-xs"
            data-testid="mb-header-promote-btn"
            onClick={() => void onPromoteScratch(activeThread)}
          >
            <Sparkles size={12} /> {t("Promote")}
          </button>
        )}
      </div>

      <div className="mb-header-right">
        {!focused && workspaceTools}
        {focused && <button type="button" className="mb-icon-btn is-active" data-testid="mb-exit-focus"
          title={text("chat.exitFocus")} aria-label={text("chat.exitFocus")} onClick={onToggleFocus}>
          <Minimize2 size={16} />
        </button>}
        {onSwarm && <button type="button" className="mb-icon-btn zt-trigger zs-trigger" data-testid="swarm-open-draft"
          title={swarmLabel} aria-label={swarmLabel} onClick={onSwarm}><Orbit size={16}/>{!compact && <span>Swarm</span>}</button>}
        <button type="button" className="mb-icon-btn zt-trigger" data-testid="team-open" title="Team" aria-label="Team"
          onClick={() => onSelectTool("team")}><Users size={16}/>{!compact && <span>Team</span>}{teamCount > 0 && <b>{teamCount}</b>}</button>
        {activity && (
          <button type="button" data-testid="mb-thread-activity"
            className={`mb-header-status is-${activity.tone}`}
            title={t(activity.label)} onClick={activity.open}>
            {t(activity.label)}
          </button>
        )}

        <button
          type="button"
          className={`mb-diff-pill ${hasDiff ? "has-changes" : ""}`}
          data-testid="mb-header-diff-pill"
          aria-label={t("Open Workspace Diff") + " · " + (hasDiff ? `+${diffAdded} −${diffRemoved}` : t("clean"))}
          title={`${t("Open Workspace Diff")} (${diff?.branch || t("Workspace")})`}
          onClick={onOpenDiff}
        >
          <FileDiff size={15} aria-hidden />
          {hasDiff ? (
            <>
              <span className="mb-stat-add">+{diffAdded}</span>
              <span className="mb-stat-del">-{diffRemoved}</span>
            </>
          ) : (
            <span className="mb-muted">{t("clean")}</span>
          )}
        </button>

        <button
          type="button"
          className={`mb-icon-btn ${rightOpen ? "is-active" : ""}`}
          aria-label={t(rightOpen ? "Close context panel" : "Open context panel")}
          data-testid="mb-toggle-right-btn"
          title={t(rightOpen ? "Close context panel" : "Open context panel")}
          onClick={onToggleRight}
        >
          <PanelRight size={16} />
        </button>
        <ChatToolsMenu key={effectiveThreadId} onSelect={onSelectTool} focus={{ active: focused, toggle: onToggleFocus }}
          terminal={{ resume: canResume, open: onOpenTerminal }} />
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
