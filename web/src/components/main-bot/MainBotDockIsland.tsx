import { useState } from "react";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronUp,
  Edit3,
  Target,
  Trash2,
  X,
} from "lucide-react";
import type { WebChatQueueItem } from "../../api/types";
import {
  leaseMainBotQueueItem,
  patchMainBotQueueItem,
  reorderMainBotQueue,
} from "../../api/mainBotClient";
import { MainBotInteractionCards } from "./MainBotInteractionCards";
import { MainBotWorkerReport, type WorkerContext } from "./MainBotWorkerReport";
import type { MainBotInteractionController } from "./useMainBotInteractions";

interface MainBotDockIslandProps {
  projectId: string;
  threadId: string;
  goalText: string;
  onClearGoal: () => Promise<void>;
  childActivities: Array<Record<string, unknown>>;
  workerContext: WorkerContext;
  interactionController: MainBotInteractionController;
  hasPendingInteractions: boolean;
  queue: WebChatQueueItem[];
  onCancelQueueItem: (queueId: string) => Promise<void>;
  onRefreshRuntime: () => Promise<void>;
  onFlashToast: (msg: string) => void;
}

export function MainBotDockIsland({
  projectId,
  threadId,
  goalText,
  onClearGoal,
  childActivities,
  workerContext,
  interactionController,
  hasPendingInteractions,
  queue,
  onCancelQueueItem,
  onRefreshRuntime,
  onFlashToast,
}: MainBotDockIslandProps) {
  const [childDrawerOpen, setChildDrawerOpen] = useState(false);
  const [editingQueueId, setEditingQueueId] = useState<string | null>(null);
  const [queueDraft, setQueueDraft] = useState("");

  const activeChildActivities = childActivities.filter(
    (c) => ["active", "running"].includes(String(c.status || "").toLowerCase()),
  );

  const startEditQueue = async (item: WebChatQueueItem) => {
    try {
      await leaseMainBotQueueItem(projectId, item.queue_id, false);
      setEditingQueueId(item.queue_id);
      setQueueDraft(item.message);
    } catch (err) {
      onFlashToast(err instanceof Error ? err.message : "Failed to lease queued item");
    }
  };

  const saveEditQueue = async (queueId: string) => {
    try {
      await patchMainBotQueueItem(projectId, queueId, queueDraft.trim());
      await leaseMainBotQueueItem(projectId, queueId, true);
      setEditingQueueId(null);
      await onRefreshRuntime();
      onFlashToast("Queued message updated");
    } catch (err) {
      onFlashToast(err instanceof Error ? err.message : "Failed to update queued item");
    }
  };

  const cancelEditQueue = async (queueId: string) => {
    setEditingQueueId(null);
    await leaseMainBotQueueItem(projectId, queueId, true).catch(() => undefined);
  };

  const moveQueueItem = async (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= queue.length) return;
    const ids = queue.map((q) => q.queue_id);
    const [moved] = ids.splice(index, 1);
    ids.splice(target, 0, moved);
    await reorderMainBotQueue(projectId, threadId, ids);
    await onRefreshRuntime();
  };

  if (!goalText && !childActivities.length && !hasPendingInteractions && !queue.length) {
    return null;
  }

  return (
    <div className="mb-dock-island">
      {goalText && (
        <div className="mb-goal-banner" data-testid="mb-goal-banner">
          <Target size={13} />
          <span className="mb-goal-text">
            <strong>Goal:</strong> {goalText}
          </span>
          <button
            type="button"
            className="mb-icon-btn"
            title="Clear goal"
            aria-label="Clear goal"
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
              Background activity · {activeChildActivities.length} active / {childActivities.length} total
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
                <div key={String(item.activity_id || item.id || idx)} className="mb-child-activity-row">
                  <span className="mono">{String(item.role || item.kind || "worker")}</span>
                  <span>{String(item.title || item.summary || item.task_id || "Running")}</span>
                  <span className="mb-muted">{String(item.status || "active")}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      <MainBotInteractionCards controller={interactionController} />

      {queue.length > 0 && (
        <div className="mb-queue-track" data-testid="mb-queue-track" title="Editing a queued item automatically pauses auto-dispatch via edit-lease">
          <div className="mb-queue-head">
            <span>Queued ({queue.length})</span>
            <span className="mb-muted">Edit-lease protected</span>
          </div>
          {queue.map((item, idx) => {
            const isEditing = editingQueueId === item.queue_id;
            return (
              <div key={item.queue_id} className="mb-queue-item" data-testid={`mb-queue-item-${item.queue_id}`}>
                {isEditing ? (
                  <div className="mb-queue-edit-row">
                    <input
                      type="text"
                      autoFocus
                      className="mb-inline-input"
                      value={queueDraft}
                      onChange={(e) => setQueueDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          void saveEditQueue(item.queue_id);
                        } else if (e.key === "Escape") {
                          void cancelEditQueue(item.queue_id);
                        }
                      }}
                    />
                    <button
                      type="button"
                      className="mb-btn-primary mb-btn-xs"
                      onClick={() => void saveEditQueue(item.queue_id)}
                    >
                      Save
                    </button>
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-xs"
                      onClick={() => void cancelEditQueue(item.queue_id)}
                    >
                      Cancel
                    </button>
                  </div>
                ) : (
                  <>
                    <span className="mb-queue-pos mono">#{idx + 1}</span>
                    <span className="mb-queue-msg">{item.message}</span>
                    <div className="mb-queue-actions">
                      <button
                        type="button"
                        className="mb-icon-btn"
                        title="Move up"
                        disabled={idx === 0}
                        onClick={() => void moveQueueItem(idx, -1)}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="mb-icon-btn"
                        title="Move down"
                        disabled={idx === queue.length - 1}
                        onClick={() => void moveQueueItem(idx, 1)}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="mb-icon-btn"
                        title="Edit queued message"
                        onClick={() => void startEditQueue(item)}
                      >
                        <Edit3 size={12} />
                      </button>
                      <button
                        type="button"
                        className="mb-icon-btn"
                        title="Remove from queue"
                        onClick={() => void onCancelQueueItem(item.queue_id)}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
