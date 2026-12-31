import { asRecordArray, recordString } from "../../app/shared";
import { useTeamText } from "../main-bot/useAgentTeam";
import "./ChannelRecipients.css";

export function ChannelRecipients({messages, thread, canDraft, onMention}: {
  messages: readonly unknown[];
  thread: string;
  canDraft: boolean;
  onMention: (id: string) => void;
}) {
  const l = useTeamText();
  const seen = asRecordArray(messages).filter(m =>
    (recordString(m, "thread_id") || "main") === (thread || "main")
    && asRecordArray(m.recipient_status).length > 0).reverse();
  if (!seen.length) return null;
  const labels: Record<string, string> = {
    pending:l("待处理","Pending"), queued:l("已排队","Queued"), running:l("处理中","Running"),
    started:l("已启动","Started"), completed:l("已回答","Answered"), failed:l("失败","Failed"),
    cancelled:l("已取消","Cancelled"), skipped:l("未唤醒","Skipped"), unconfirmed:l("未确认","Unconfirmed"),
    timed_out:l("超时","Timed out"), superseded:l("已替代","Replaced"),
  };
  const latest = asRecordArray(seen[0].recipient_status);
  return <details className="channel-recipients" data-testid="channel-recipients">
    <summary>{l("送达记录","Recipients")} · {recordString(seen[0], "member_id")} → {latest.map(r =>
      "@"+recordString(r,"target")+" "+(labels[recordString(r,"status")] ?? recordString(r,"status"))).join(" · ")}</summary>
    <div>{seen.map(m => <section key={recordString(m, "message_id")}>
      <strong>{recordString(m, "member_id")} · {recordString(m, "text").slice(0,64)}</strong>
      {asRecordArray(m.recipient_status).map(r => {
        const id = recordString(r,"target"), status = recordString(r,"status");
        return <div key={id} data-target={id} data-status={status}>
          <b>@{id}</b> {labels[status] ?? status} {recordString(r,"reason")}
          {["failed","cancelled","timed_out","unconfirmed"].includes(status) &&
            <button type="button" disabled={!canDraft} title={canDraft ? l("仅起草，不自动发送","Draft only") :
              l("请先处理当前草稿","Finish the current draft first")} onClick={()=>onMention(id)}>{l("单独点名","Mention only")}</button>}
          <small>{recordString(r,"request_id")}</small>
        </div>;
      })}
    </section>)}</div>
  </details>;
}
