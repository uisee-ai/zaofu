import { useRef, useState } from "react";
import { CircleAlert, RotateCcw } from "lucide-react";
import { getWorkflowRequestDetail } from "../../api/client";
import type { ActionResponse, CandidateReaderRetry } from "../../api/types";
import { usePlanText } from "./WorkflowExecutionPlan";
import { reviewedRetryPayload } from "./candidateReaderRetryModel";
import "./candidateRecovery.css";

type Props = {
  projectId: string;
  requestId: string;
  retry: CandidateReaderRetry;
  disabled: boolean;
  onAction: (action: string, body: Record<string, unknown>) => Promise<ActionResponse>;
  onRefresh: () => Promise<void>;
};

export default function CandidateReaderRetryReview({ projectId, requestId, retry, disabled, onAction, onRefresh }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const t = usePlanText();
  const title = t("重试候选验证", "Retry candidate verification");

  async function confirm() {
    if (disabled || submitting.current || !reason.trim()) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      const current = await getWorkflowRequestDetail(requestId, projectId, new AbortController().signal);
      if (!dialog.current?.open) return;
      const payload = reviewedRetryPayload(requestId, retry, current, reason);
      if (!payload) throw new Error(t("运行状态已变化，请重新核对。", "Run changed. Review the latest status."));
      const result = await onAction("stage-replan-new-generation", payload);
      if (!result.ok || result.status !== "applied") throw new Error(result.reason || result.status);
      dialog.current?.close();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      if (dialog.current) await onRefresh();
      submitting.current = false;
      setBusy(false);
    }
  }

  return <section className="cr-banner" aria-label={t("候选验证受阻", "Candidate verification blocked")}>
    <CircleAlert size={16}/>
    <strong>{t("验证环境异常", "Verification environment issue")}</strong>
    <code title={retry.target_commit}>{retry.target_commit.slice(0, 12)}</code>
    <button type="button" disabled={busy || disabled} onClick={() => dialog.current?.showModal()}>
      <RotateCcw size={14}/>{title}
    </button>
    <dialog ref={dialog} className="cr-panel" aria-label={title} onCancel={e => { if (busy) e.preventDefault(); }}>
      <header><strong>{title}</strong></header>
      <div className="cr-content">
        <div className="cr-facts">{t("失败阶段", "Failed stage")}<code>{retry.stage_id}</code></div>
        <div className="cr-facts">{t("失败事件", "Failure event")}<code>{retry.failure_event_id}</code></div>
        <div className="cr-facts">{t("冻结提交", "Frozen commit")}<code>{retry.target_commit}</code></div>
        {retry.reason && <p>{retry.reason}</p>}
        <p>{t("确认环境已修复后，将在原提交上重新验证并采集新证据。保留原失败记录，验收条件不变。",
          "After the environment is repaired, rerun verification on this commit with fresh evidence. The original failure and acceptance criteria are retained.")}</p>
        <label className="cr-reason">{t("已修复的环境问题", "What was repaired?")}
          <textarea rows={3} required value={reason} disabled={busy} onChange={e => setReason(e.target.value)} />
        </label>
        {error && <p role="alert">{error}</p>}
      </div>
      <footer>
        <button type="button" disabled={busy} onClick={() => dialog.current?.close()}>{t("取消", "Cancel")}</button>
        <button type="button" className="cr-approve" disabled={disabled || busy || !reason.trim()} onClick={() => void confirm()}>
          {busy ? t("正在提交…", "Submitting…") : t("确认重试", "Confirm retry")}
        </button>
      </footer>
    </dialog>
  </section>;
}
