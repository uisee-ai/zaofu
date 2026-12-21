import { Activity, RefreshCw, Search, Terminal, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ProjectHealthSummary } from "../../api/client";
import type { connectionStatusView, toolbarMode } from "./workspaceToolbarModel";

const railQuery = "(max-width: 980px)";

export function useCompactRail() {
  const [compact, setCompact] = useState(() => window.matchMedia(railQuery).matches);
  useEffect(() => {
    const media = window.matchMedia(railQuery);
    const update = () => setCompact(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  return compact;
}

interface Connection {
  status: ReturnType<typeof connectionStatusView>;
  refreshing: boolean;
  onRefresh?: () => Promise<void>;
}

export function WorkspaceConnection({ status, health, updatedAt, refreshing, onRefresh }: Connection & {
  health: ProjectHealthSummary | null;
  updatedAt?: string;
}) {
  const { t } = useUiPreferences();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const id = useId();
  const warning = status.className === "status-degraded" || status.className === "status-reconnecting";
  const label = t(status.label === "synced" ? "Workspace connected" : status.label);
  const date = updatedAt ? new Date(updatedAt) : null;
  function dismiss() {
    setOpen(false);
    trigger.current?.focus();
  }
  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => {
      if (e.target instanceof Node && !root.current?.contains(e.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);
  return <div className="workspace-connection" ref={root} onKeyDown={e => {
    if (e.key === "Escape" && open) { e.stopPropagation(); e.preventDefault(); dismiss(); }
  }}>
    <button ref={trigger} type="button" className="connection-trigger"
      aria-label={t("Workspace connection") + " · " + label} title={label}
      aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen(!open)}>
      <span className={`status-pill ${status.className}`} aria-hidden="true">
        <span className="connection-dot" />
        <span className={warning ? "connection-warning" : "connection-caption"}>{t(status.label)}</span>
      </span>
    </button>
    <span className="connection-caption" role="status">{warning ? label : ""}</span>
    {open && <section className="connection-popover" id={id} aria-label={t("Dashboard data status")}>
      <div className="connection-heading">
        <Activity size={16} aria-hidden />
        <strong>{label}</strong>
        <button type="button" aria-label={t("Close")} onClick={dismiss}><X size={15} /></button>
      </div>
      <p>{t(status.title)}</p>
      {date && Number.isFinite(date.getTime()) && <div className="connection-fact">
        <span>{t("Snapshot updated")}</span>
        <time dateTime={updatedAt} title={date.toLocaleString()}>{date.toLocaleTimeString()}</time>
      </div>}
      {health && <div className="connection-fact">
        <span>{t("Snapshot")} #{health.seq}</span>
        <span>{t("{count} active · {queued} queued · {blocked} blocked")
          .replace("{count}", String(health.active ?? 0)).replace("{queued}", String(health.queued ?? 0))
          .replace("{blocked}", String(health.blocked ?? 0))}</span>
      </div>}
      {onRefresh && <button type="button" className="connection-refresh" disabled={refreshing}
        onClick={() => void onRefresh()}>
        <RefreshCw aria-hidden size={14} />{t(refreshing ? "Refreshing…" : warning ? "Retry connection" : "Refresh workspace")}
      </button>}
    </section>}
  </div>;
}

export function WorkspaceTools({ mode, status, refreshing, onRefresh, onSearch, terminalOpen, onTerminal }: Connection & {
  mode: ReturnType<typeof toolbarMode>;
  onSearch: () => void;
  terminalOpen: boolean;
  onTerminal: () => void;
}) {
  const { t } = useUiPreferences();
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘ K" : "Ctrl K";
  const searchLabel = t("Search workspace");
  return <div className="workspace-tools">
    <button type="button" className="workspace-search-launch" aria-label={searchLabel}
      title={searchLabel + " · " + shortcut} aria-keyshortcuts="Control+k Meta+k" aria-haspopup="dialog" onClick={onSearch}>
      <Search size={15} aria-hidden />
      <span>{searchLabel}</span>
      <kbd aria-hidden>{shortcut}</kbd>
    </button>
    {mode !== "quiet" && onRefresh && <div className="topbar-runtime-cluster">
      {mode === "monitor" && <span className="monitor-connection" title={t(status.title)}>{t(status.label)}</span>}
      <button className="topbar-tool-button topbar-refresh-button" type="button" disabled={refreshing}
        aria-label={t("Refresh")} title={t("Refresh workspace")} onClick={() => void onRefresh()}>
        <RefreshCw size={16} strokeWidth={1.9} aria-hidden />
      </button>
    </div>}
    <span className="topbar-tool-separator" aria-hidden />
    <button type="button" className="topbar-tool-button topbar-terminal-button topbar-terminal-launch"
      aria-label={t("Toggle Terminal")} aria-pressed={terminalOpen}
      title={t(terminalOpen ? "Close terminal" : "Open terminal")} onClick={onTerminal}>
      <Terminal size={16} strokeWidth={1.9} aria-hidden />
    </button>
  </div>;
}
