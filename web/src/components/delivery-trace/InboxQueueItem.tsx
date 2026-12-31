import { Bell, FileCheck2, MailOpen, MessageSquare } from "lucide-react";
import type { OperatorInboxItem } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { formatDateTime } from "../../lib/uiPreferences";
import { inboxStatusLabel } from "./inboxViewModel";

export function InboxQueueItem({ item, selected, kind, primaryRef, onSelect, onRead, disabled }: { item: OperatorInboxItem; selected: boolean; kind: string; primaryRef: string; onSelect: () => void; onRead: () => void; disabled: boolean }) {
  const { t, preferences } = useUiPreferences();
  const timestamp = item.resolved_ts || item.created_ts;
  const Icon = item.kind.includes("approval") ? FileCheck2 : item.kind.includes("decision") || item.kind.includes("question") ? MessageSquare : Bell;
  return <div role="listitem" className="inbox-queue-row"><button type="button" className={`inbox-queue-item ${selected ? "selected" : ""}`} aria-pressed={selected} data-testid="inbox-queue-item" data-inbox-id={item.id} onClick={onSelect}>
    <i className={`inbox-pending-dot ${item.status === "pending" ? "pending" : ""}`} aria-label={t(item.status)} />
    <span className="inbox-queue-avatar" title={t(kind)}><Icon size={14} aria-hidden="true" />{item.unread === true && <span className="operator-inbox-unread-dot" aria-label="Unread" />}</span>
    <span className="inbox-queue-copy"><strong>{item.kind === "plan_approval" && item.title === "Plan Ready" ? kind : item.title || t(kind)}</strong><span>{t(inboxStatusLabel(item))}</span><span className="inbox-queue-summary">{item.summary || primaryRef}</span>
      <span className="inbox-queue-bottom"><span title={primaryRef}>{primaryRef || t(kind)}</span><span aria-hidden="true">·</span><time dateTime={timestamp} title={formatDateTime(timestamp, preferences)}>{formatDateTime(timestamp, preferences, true)}</time></span>
    </span>
  </button>{item.unread && <button type="button" className="inbox-item-read" aria-label={`Mark read: ${item.title || kind}`} title="Mark as read" disabled={disabled} onClick={onRead}><MailOpen size={14} aria-hidden="true" /></button>}</div>;
}
