import { useEffect, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { DecisionAdvice } from "../webchat/DecisionReview";
import { normalizeWebChatQuestions } from "../webchat/webChatInteractionModel";
import { decisionChange } from "./mainBotRecovery";
import { useTeamText } from "./useAgentTeam";

interface Receipt {
  id: string; revision: number; digest: string; created_at: string; question: string;
  subject_type?: string; resolution_event_id?: string;
  answer: string; custom: boolean; skipped: boolean; questions: unknown[];
}

export function DecisionReceipts({ project, thread }: { project: string; thread: string }) {
  const l = useTeamText();
  const q = new URLSearchParams(window.location.search);
  const exact = q.get("project") === project && q.get("focusThread") === thread ? q.get("decision") || "" : "";
  const query = exact ? "?" + new URLSearchParams({ decision: exact, rev: q.get("rev") || "", proof: q.get("proof") || "" }) : "";
  const [rows, setRows] = useState<Receipt[]>([]);
  useEffect(() => {
    let controller: AbortController;
    function refresh() {
      controller?.abort();
      const next = new AbortController();
      controller = next;
      mbFetch<{ receipts: Receipt[] }>(project, "/threads/" + encodeURIComponent(thread) + "/decision-receipts" + query, { signal: next.signal })
        .then(result => { if (!next.signal.aborted) setRows(result.receipts ?? []); })
        .catch(() => { if (!next.signal.aborted) setRows([]); });
    }
    setRows([]);
    refresh();
    window.addEventListener(decisionChange, refresh);
    return () => { controller.abort(); window.removeEventListener(decisionChange, refresh); };
  }, [project, thread, query]);
  if (!rows.length) return null;
  return <details className="decision-review" open={exact ? true : undefined}>
    <summary>{l("已记录的决定", "Recorded decisions")} · {rows.length}</summary>
    {rows.map(row => <article key={row.id + ":" + row.revision} data-recovery-id={row.id}
      data-recovery-revision={row.revision} data-recovery-digest={row.digest} className="decision-receipt" data-decision-receipt>
      <strong>{row.subject_type === "channel-profile-register"
        ? l("登记决定已记录", "Registration decision recorded")
        : row.custom ? l("自定义方向已记录", "Custom direction recorded") : l("答案已记录", "Answer recorded")}
        {" · v" + row.revision}</strong> <time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString()}</time>
      <p>{row.question}</p><blockquote>{row.skipped ? l("已跳过", "Skipped") : row.answer}</blockquote>
      {row.resolution_event_id && <small>{l("回执", "Receipt")} · {row.resolution_event_id}</small>}
      {row.custom && <p>{l("提交范围：请求 Agent 澄清或拟案。", "Submitted scope: request clarification or a draft.")}</p>}
      {normalizeWebChatQuestions({ request: { questions: row.questions } }).map(q =>
        <DecisionAdvice key={q.id} question={q} />)}
    </article>)}
  </details>;
}
