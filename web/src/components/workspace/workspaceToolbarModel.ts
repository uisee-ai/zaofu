import type { LiveState, PageId } from "../../app/sharedTypes";
import type { Snapshot } from "../../api/types";

export function toolbarMode(page: PageId) {
  switch (page) {
    case "chat":
    case "channels":
    case "settings":
      return "quiet";
    case "behavior-loop":
    case "traces":
    case "observability":
    case "delivery-trace":
    case "delivery-graph":
    case "runtime":
    case "control-room":
    case "diagnostics":
    case "runs":
    case "events":
    case "fanouts":
      return "monitor";
    default:
      return "refresh";
  }
}

export function connectionStatusView({
  activeProjectId,
  error,
  liveState,
  snapshot,
  snapshotRequired,
  archived,
  setupRequired,
}: {
  activeProjectId: string;
  error: string | null;
  liveState: LiveState;
  snapshot: Snapshot | null;
  snapshotRequired: boolean;
  archived?: boolean;
  setupRequired?: boolean;
}) {
  if (!activeProjectId) {
    return { className: "status-idle", label: "no project", title: "No active workspace project." };
  }
  if (setupRequired) {
    return { className: "status-idle", label: "Project needs initialization", title: "Project needs initialization" };
  }
  if (archived || (snapshot?.runtime && "runtime_state" in snapshot.runtime && snapshot.runtime.runtime_state === "archived")) {
    return { className: "status-idle", label: "archived", title: "Archived project: historical record, no live runtime." };
  }
  if (error) return { className: "status-degraded", label: "degraded", title: error };
  if (liveState === "reconnecting" || liveState === "degraded") {
    return {
      className: liveState === "reconnecting" ? "status-reconnecting" : "status-degraded",
      label: liveState === "reconnecting" ? "Reconnecting" : "Interrupted",
      title: liveState === "reconnecting" ? "Reconnecting to workspace events." : "Workspace events are unavailable.",
    };
  }
  if (!snapshot && snapshotRequired) {
    return { className: "status-loading", label: "snapshot pending", title: "Project shell is rendered; waiting for the snapshot projection." };
  }
  if (liveState === "live") {
    return { className: "status-live", label: "synced", title: snapshot
      ? "Snapshot and project event stream are connected." : "Project slice and event stream are connected." };
  }
  return { className: "status-loading", label: "stream pending", title: snapshot
    ? "Snapshot is loaded; waiting for event stream connection." : "Project slice is rendered; waiting for event stream connection." };
}
