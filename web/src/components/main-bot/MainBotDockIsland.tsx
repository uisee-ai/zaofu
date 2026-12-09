import { useState } from "react";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronDown,
  ChevronUp,
  Edit3,
  ShieldAlert,
  Sparkles,
  Target,
  Trash2,
  X,
} from "lucide-react";
import type { WebChatInteraction, WebChatQueueItem } from "../../api/types";
import {
  leaseMainBotQueueItem,
  patchMainBotQueueItem,
  reorderMainBotQueue,
} from "../../api/mainBotClient";

interface MainBotDockIslandProps {
  projectId: string;
  threadId: string;
  goalText: string;
  onClearGoal: () => Promise<void>;
  childActivities: Array<Record<string, unknown>>;
  pendingInteractions: WebChatInteraction[];
  onAnswerInteraction: (
    interaction: WebChatInteraction,
    decision: "allow_once" | "allow_session" | "decline",
    declineWords?: string,
  ) => Promise<void>;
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
  pendingInteractions,
  onAnswerInteraction,
  queue,
  onCancelQueueItem,
  onRefreshRuntime,
  onFlashToast,
}: MainBotDockIslandProps) {
  const [childDrawerOpen, setChildDrawerOpen] = useState(false);
  const [declineWordsMap, setDeclineWordsMap] = useState<Record<string, string>>({});
  const [answeringId, setAnsweringId] = useState<string | null>(null);
  const [editingQueueId, setEditingQueueId] = useState<string | null>(null);
  const [queueDraft, setQueueDraft] = useState("");

  const activeChildActivities = childActivities.filter(
    (c) => String(c.status || "").toLowerCase() !== "completed",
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

  if (!goalText && !childActivities.length && !pendingInteractions.length && !queue.length) {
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
              {childActivities.slice(0, 6).map((item, idx) => (
                <div key={String(item.id || idx)} className="mb-child-activity-row">
                  <span className="mono">{String(item.role || item.kind || "worker")}</span>
                  <span>{String(item.title || item.summary || item.task_id || "Running")}</span>
                  <span className="mb-muted">{String(item.status || "active")}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {pendingInteractions.map((inter) => {
        const req = (inter.request || {}) as Record<string, unknown>;
        const toolName = String(req.tool || inter.kind || "tool_approval");
        const command = String(req.command || req.summary || req.question || "");
        const declineWords = declineWordsMap[inter.interaction_id] ?? "";
        const busy = answeringId === inter.interaction_id;
        return (
          <div
            key={inter.interaction_id}
            className="mb-approval-card"
            role="region"
            aria-label="Approval required"
            data-testid={`mb-approval-card-${inter.interaction_id}`}
          >
            <div className="mb-approval-head">
              <span className="mb-approval-badge">
                <ShieldAlert size={14} /> Approval required
              </span>
              <span className="mono mb-approval-tool">{toolName}</span>
            </div>
            {command && <pre className="mb-approval-cmd mono">{command}</pre>}
            <div className="mb-approval-actions">
              <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid="mb-approve-once-btn"
                disabled={busy}
                onClick={() => {
                  setAnsweringId(inter.interaction_id);
                  void onAnswerInteraction(inter, "allow_once").finally(() => setAnsweringId(null));
                }}
              >
                <Check size={12} /> Allow once
              </button>
              <button
                type="button"
                className="mb-btn-ghost mb-btn-sm"
                data-testid="mb-approve-session-btn"
                disabled={busy}
                onClick={() => {
                  setAnsweringId(inter.interaction_id);
                  void onAnswerInteraction(inter, "allow_session").finally(() => setAnsweringId(null));
                }}
              >
                <Sparkles size={12} /> Allow session
              </button>
              <div className="mb-decline-inline">
                <input
                  type="text"
                  className="mb-inline-input"
                  data-testid="mb-decline-words-input"
                  placeholder="Decline with instructions (optional)…"
                  value={declineWords}
                  onChange={(e) =>
                    setDeclineWordsMap((prev) => ({
                      ...prev,
                      [inter.interaction_id]: e.target.value,
                    }))
                  }
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      setAnsweringId(inter.interaction_id);
                      void onAnswerInteraction(inter, "decline", declineWords).finally(() =>
                        setAnsweringId(null),
                      );
                    }
                  }}
                />
                <button
                  type="button"
                  className="mb-btn-danger-ghost mb-btn-sm"
                  data-testid="mb-decline-btn"
                  disabled={busy}
                  onClick={() => {
                    setAnsweringId(inter.interaction_id);
                    void onAnswerInteraction(inter, "decline", declineWords).finally(() =>
                      setAnsweringId(null),
                    );
                  }}
                >
                  Decline
                </button>
              </div>
            </div>
          </div>
        );
      })}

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
