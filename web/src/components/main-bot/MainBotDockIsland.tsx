import { useUiPreferences } from "../../app/UiPreferences";
import { useState } from "react";
import { Activity, ChevronDown, ChevronUp, Target, X } from "lucide-react";
import { MainBotQueue, type MainBotQueueProps } from "./MainBotQueue";
import { MainBotInteractionCards } from "./MainBotInteractionCards";
import { MainBotWorkerReport, type WorkerContext } from "./MainBotWorkerReport";
import type { MainBotInteractionController } from "./useMainBotInteractions";

interface MainBotDockIslandProps extends MainBotQueueProps {
  goalText: string;
  onClearGoal: () => Promise<void>;
  childActivities: Array<Record<string, unknown>>;
  workerContext: WorkerContext;
  interactionController: MainBotInteractionController;
  hasPendingInteractions: boolean;
}

export function MainBotDockIsland({
  goalText,
  onClearGoal,
  childActivities,
  workerContext,
  interactionController,
  hasPendingInteractions,
  ...queueProps
}: MainBotDockIslandProps) {
  const { t: uiText } = useUiPreferences();
  const { projectId, threadId, onRefreshRuntime } = queueProps;
  const queue = queueProps.queue.filter((item) =>
    item.project_id === projectId && item.thread_id === threadId &&
    (item.state === "queued" || (item.state === "claimed" &&
      (item.steer_status === "pending" || item.steer_status === "unknown"))),
  );
  const [childDrawerOpen, setChildDrawerOpen] = useState(false);
  const activeChildActivities = childActivities.filter(
    (c) => ["active", "running"].includes(String(c.status || "").toLowerCase()),
  );

  if (!goalText && !childActivities.length && !hasPendingInteractions && !queue.length) {
    return null;
  }

  return (
    <div className="mb-dock-island">
      {goalText && (
        <div className="mb-goal-banner" data-testid="mb-goal-banner">
          <Target size={13} />
          <span className="mb-goal-text">
            <strong>{uiText("Goal:")}</strong> {goalText}
          </span>
          <button
            type="button"
            className="mb-icon-btn"
            title={uiText("Clear goal")}
            aria-label={uiText("Clear goal")}
            onClick={() => void onClearGoal()}
          >
            <X size={12} />
          </button>
        </div>
      )}

      {childActivities.length > 0 && (
        <div className="mb-child-activity-bar" data-testid="mb-child-activity-pill">
          <button
            type="button"
            className="mb-child-activity-toggle"
            onClick={() => setChildDrawerOpen((v) => !v)}
          >
            <Activity size={13} />
            <span>
              {uiText("Background activity ·")} {activeChildActivities.length} {uiText("active /")} {childActivities.length} {uiText("total")}
            </span>
            {childDrawerOpen ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
          </button>
          {childDrawerOpen && (
            <div className="mb-child-activity-list">
              {childActivities.map((item, idx) => item.report_id ? (
                <MainBotWorkerReport
                  key={String(item.report_id)} report={item} context={workerContext}
                  projectId={projectId} threadId={threadId} refresh={onRefreshRuntime}
                />
              ) : (
                <ChildActivity key={String(item.activity_id || item.id || idx)} item={item} />
              ))}
            </div>
          )}
        </div>
      )}

      <MainBotInteractionCards projectId={projectId} controller={interactionController} />

      {queue.length > 0 && (
        <MainBotQueue key={JSON.stringify([projectId, threadId])} {...queueProps} queue={queue} />
      )}
    </div>
  );
}

function ChildActivity({ item }: { item: Record<string, unknown> }) {
  const { t } = useUiPreferences();
  const evidence = Array.isArray(item.terminal_evidence) ? item.terminal_evidence : [];
  const parent = String(item.parent_turn_id || "");
  const reason = String(item.why_not_done || "");
  return (
    <section className="mb-worker-report">
      <div className="mb-child-activity-row">
        <strong>{String(item.role || item.kind || "worker")}</strong>
        <span>{String(item.title || item.summary || item.task_id || "")}</span>
        <span className="mb-muted">{String(item.status || "active")}</span>
      </div>
      {parent && <span className="mb-muted">{t("Parent turn")} · <code>{parent}</code></span>}
      {reason && <span>{reason}</span>}
      {evidence.length > 0 && <details>
        <summary>{t("Terminal evidence")}</summary>
        {evidence.map((entry, index) => (
          <div key={String(entry?.event_id || index)}>
            {String(entry?.event_type || "Event")} · <code>{String(entry?.ref || entry?.event_id || "")}</code>
          </div>
        ))}
      </details>}
    </section>
  );
}
