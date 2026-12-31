import { useImperativeHandle, useLayoutEffect, useRef, useState, type MutableRefObject, type PointerEvent } from "react";
import { Check, CornerUpRight, Edit3, GripVertical, Paperclip, Trash2, X } from "lucide-react";
import type { WebChatQueueItem, WebChatTurn } from "../../api/types";
import { leaseMainBotQueueItem, patchMainBotQueueItem, reorderMainBotQueue } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import "./MainBotQueue.css";

export interface MainBotQueueProps {
  projectId: string;
  threadId: string;
  queue: WebChatQueueItem[];
  activeTurn?: WebChatTurn | null;
  leasedQueueIds?: string[];
  queueBusy?: boolean;
  sendQueueHeadRef?: MutableRefObject<(() => void) | null>;
  onPromoteQueueItem?: (item: WebChatQueueItem) => Promise<void>;
  onCancelQueueItem: (queueId: string) => Promise<void>;
  onRefreshRuntime: () => Promise<void>;
  onFlashToast: (msg: string) => void;
}

function hasAttachments({ request }: WebChatQueueItem) {
  return [request?.attachments, request?.attachment_refs, request?.image_inputs].some((value) =>
    Array.isArray(value) ? value.length > 0 : Boolean(value));
}

function dragTarget(event: PointerEvent<HTMLButtonElement>) {
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest<HTMLElement>("[data-queue-id]");
  if (!target || !event.currentTarget.closest(".mb-queue-track")?.contains(target)) return;
  return target.dataset.queueId;
}

export function MainBotQueue({
  projectId, threadId, queue, activeTurn, leasedQueueIds = [], queueBusy, sendQueueHeadRef,
  onPromoteQueueItem, onCancelQueueItem, onRefreshRuntime, onFlashToast,
}: MainBotQueueProps) {
  const { t } = useUiPreferences();
  const [editing, setEditing] = useState<{ id: string; draft: string; expired?: boolean } | null>(null);
  const [dragOver, setDragOver] = useState<string>();
  const [saving, setSaving] = useState(false);
  const mounted = useRef(false);
  const inFlight = useRef(false);
  const lease = useRef<{ id: string; owner: string }>();
  const items = queue.filter((item) => item.state === "queued");
  const unconfirmed = queue.filter((item) => item.state === "claimed");
  const busy = queueBusy || saving;
  const locked = busy || Boolean(editing);
  const canSort = !locked && !unconfirmed.some(item => item.steer_status === "pending")
    && !items.some((item) => leasedQueueIds.includes(item.queue_id));

  function releaseOnExit() {
    if (lease.current) {
      void leaseMainBotQueueItem(projectId, lease.current.id, true, lease.current.owner).catch(() => undefined);
      lease.current = undefined;
    }
  }

  useLayoutEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (!inFlight.current) releaseOnExit();
    };
  }, [projectId, threadId]);

  useLayoutEffect(() => {
    // An expired lease can let another client consume this item while we edit.
    if (editing && !items.some((item) => item.queue_id === editing.id)) {
      lease.current = undefined;
      setEditing(null);
    }
  }, [items, editing]);

  async function run(action: () => Promise<void>) {
    if (inFlight.current || queueBusy) return;
    inFlight.current = true;
    setSaving(true);
    try {
      await action();
    } catch (error) {
      if (mounted.current) onFlashToast(error instanceof Error ? error.message : t("Could not update the queue."));
    } finally {
      inFlight.current = false;
      if (mounted.current) setSaving(false);
      else releaseOnExit();
    }
  }

  function edit(item: WebChatQueueItem, draft = item.message) {
    void run(async () => {
      const owner = "web-" + Array.from(crypto.getRandomValues(new Uint8Array(16)),
        (byte) => byte.toString(16).padStart(2, "0")).join("");
      await leaseMainBotQueueItem(projectId, item.queue_id, false, owner);
      lease.current = { id: item.queue_id, owner };
      if (mounted.current) setEditing({ id: item.queue_id, draft });
    });
  }

  function finishEdit(save: boolean) {
    if (!editing || (save && !editing.draft.trim())) return;
    const grant = lease.current;
    if (!grant) {
      if (!save) setEditing(null);
      return;
    }
    void run(async () => {
      let expired = false;
      try {
        // PATCH closes this lease. Only cancellation needs an explicit release.
        if (save) await patchMainBotQueueItem(projectId, grant.id, editing.draft.trim(), grant.owner);
        else await leaseMainBotQueueItem(projectId, grant.id, true, grant.owner);
      } catch (error) {
        if (!(error instanceof Error && "status" in error && error.status === 409)) throw error;
        expired = true;
      }
      lease.current = undefined;
      if (!mounted.current) return;
      setEditing(save && expired ? { ...editing, expired } : null);
      await onRefreshRuntime();
    });
  }

  function move(from: number, to: number) {
    if (!canSort || !items[to] || to === from) return;
    const ids = items.map((item) => item.queue_id);
    ids.splice(to, 0, ...ids.splice(from, 1));
    void run(async () => {
      await reorderMainBotQueue(projectId, threadId, ids, items[from].conversation_id);
      if (mounted.current) await onRefreshRuntime();
    });
  }

  function canPromote(item: WebChatQueueItem) {
    const queued = item.request;
    const active = activeTurn?.request?.payload ?? activeTurn?.request;
    return onPromoteQueueItem && activeTurn && item.conversation_id === activeTurn.conversation_id
      && (queued?.checkout_id || "") === (active?.checkout_id || "")
      && (!queued?.backend || queued.backend === activeTurn.backend)
      && (!queued?.permission_profile || queued.permission_profile === activeTurn.permission_profile)
      && !hasAttachments(item);
  }

  function promote(item: WebChatQueueItem) {
    if (!onPromoteQueueItem || locked || leasedQueueIds.includes(item.queue_id) || !canPromote(item)) return;
    void run(() => onPromoteQueueItem(item));
  }

  // A shortcut must never promote a different item past a blocked first row.
  const head = unconfirmed.length ? undefined : items[0];
  const shortcut = /mac/i.test(navigator.platform) ? "⌘⇧Enter" : "Ctrl+Shift+Enter";
  useImperativeHandle(sendQueueHeadRef, () => () => { if (head) promote(head); });

  return (
    <div className="mb-queue-track" data-testid="mb-queue-track" aria-busy={busy}>
      {unconfirmed.map((item) => (
        <div key={item.queue_id} className="mb-queue-item" data-testid={`mb-queue-item-${item.queue_id}`}>
          <span className="mb-queue-msg" title={item.message}>{item.message}</span>
          <span className="mb-queue-notice" role="status">{t("Delivery unconfirmed")}</span>
          {item.steer_status === "unknown" && (
            <button type="button" className="mb-icon-btn" disabled={locked}
              title={t("Dismiss after checking delivery")} aria-label={t("Dismiss after checking delivery")}
              onClick={() => void run(() => onCancelQueueItem(item.queue_id))}><X size={14} /></button>
          )}
        </div>
      ))}

      {items.length > 0 && <div className="mb-queue-head">{t("Queued")} ({items.length})</div>}
      {items.map((item, index) => {
        const id = item.queue_id;
        const leased = leasedQueueIds.includes(id);
        const attached = hasAttachments(item);
        return (
          <div key={id} data-queue-id={id} data-testid={`mb-queue-item-${id}`}
            className={`mb-queue-item${dragOver === id ? " is-drop-target" : ""}`}>
            {editing?.id === id && editing.expired && (
              <div className="mb-queue-expired" role="status">
                <span>{t("Edit expired. Reopen to keep editing.")}</span>
                <span className="mb-queue-msg" title={item.message}>{item.message}</span>
              </div>
            )}
            {editing?.id === id ? (
              <div className="mb-queue-edit-row">
                <textarea autoFocus className="mb-inline-input" aria-label={t("Edit queued message")}
                  value={editing.draft} readOnly={busy || editing.expired}
                  onChange={(e) => setEditing({ id, draft: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                    if (e.key !== "Escape" && (e.key !== "Enter" || e.shiftKey)) return;
                    e.preventDefault();
                    e.stopPropagation();
                    finishEdit(e.key === "Enter");
                  }} />
                {editing.expired ? (
                  <button type="button" className="mb-icon-btn" disabled={busy || leased}
                    title={t("Edit queued message")} aria-label={t("Edit queued message")}
                    onClick={() => edit(item, editing.draft)}><Edit3 size={14} /></button>
                ) : (
                  <button type="button" className="mb-icon-btn" title={t("Save")} aria-label={t("Save")}
                    disabled={busy || !editing.draft.trim()} onClick={() => finishEdit(true)}><Check size={15} /></button>
                )}
                <button type="button" className="mb-icon-btn" title={t("Cancel")} aria-label={t("Cancel")}
                  disabled={busy} onClick={() => finishEdit(false)}><X size={15} /></button>
              </div>
            ) : (
              <>
                {items.length > 1 && (
                  <button type="button" className="mb-icon-btn mb-queue-grip" data-testid={`mb-queue-drag-${id}`}
                    title={`${t("Drag to reorder")} · ↑ ${t("Move up")} / ↓ ${t("Move down")}`}
                    aria-label={t("Drag to reorder")} aria-keyshortcuts="ArrowUp ArrowDown" aria-disabled={!canSort}
                    onKeyDown={(e) => {
                      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
                      e.preventDefault();
                      move(index, index + (e.key === "ArrowUp" ? -1 : 1));
                    }}
                    onPointerDown={(e) => {
                      if (!canSort || e.button !== 0 || !e.isPrimary) return;
                      e.currentTarget.setPointerCapture(e.pointerId);
                    }}
                    onPointerMove={(e) => {
                      if (e.currentTarget.hasPointerCapture(e.pointerId)) setDragOver(dragTarget(e));
                    }}
                    onPointerUp={(e) => {
                      if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
                      const target = dragTarget(e);
                      move(index, items.findIndex((other) => other.queue_id === target));
                    }}
                    onLostPointerCapture={() => setDragOver(undefined)}
                  ><GripVertical size={15} /></button>
                )}
                {attached && <Paperclip size={13} className="mb-muted" />}
                <span className="mb-queue-msg" title={item.message}>{item.message}</span>
                {leased ? <span className="mb-muted">{t("Editing")}</span> : (
                  <div className="mb-queue-actions">
                    {canPromote(item) && (
                      <button type="button" className="mb-icon-btn" data-testid={`mb-queue-promote-${id}`}
                        title={head === item ? `${t("Send to current turn")} (${shortcut})` : t("Send to current turn")}
                        aria-label={t("Send to current turn")}
                        disabled={locked} onClick={(e) => { if (e.detail < 2) promote(item); }}><CornerUpRight size={15} /></button>
                    )}
                    <button type="button" className="mb-icon-btn" disabled={locked}
                      title={t("Edit queued message")} aria-label={t("Edit queued message")}
                      onClick={() => edit(item)}><Edit3 size={14} /></button>
                    <button type="button" className="mb-icon-btn" disabled={locked}
                      title={t("Remove from queue")} aria-label={t("Remove from queue")}
                      onClick={() => void run(() => onCancelQueueItem(id))}><Trash2 size={14} /></button>
                  </div>
                )}
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
