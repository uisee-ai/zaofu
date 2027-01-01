import { useEffect, useState } from "react";
import { ClipboardCheck } from "lucide-react";
import { applyDeliveryReview, getDeliveryReview, type DeliveryCheckpoint } from "../../api/client";
import { usePlanText } from "./WorkflowExecutionPlan";
import "./workflowDeliveryReview.css";

type Props = {
  projectId: string;
  runId: string;
  actionReady: boolean;
  checkpointKey?: string;
  onStatus: (status: string) => void;
};

export function WorkflowDeliveryReview({ projectId, runId, actionReady, checkpointKey, onStatus }: Props) {
  const t = usePlanText();
  const [view, setView] = useState<DeliveryCheckpoint>({});
  const [revision, refresh] = useState(0);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await getDeliveryReview(projectId, runId, controller.signal);
        if (!controller.signal.aborted) { setView(data); setFailed(false); }
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(poll, 20000);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [projectId, runId, revision, checkpointKey]);
  const waiting = view.owner === "judge";
  const approval = view.reason === "pre_delivery_human_approval";
  const human = view.reason === "post_delivery_human_review";
  const submitted = view.phase?.startsWith("run.delivery") || view.reason?.startsWith("delivery_");
  const title = waiting ? t("已申请重新评审", "Re-review requested")
    : view.action === "reconcile_delivery" ? t("合并已落地，待核对回执", "Merge found · receipt review pending")
    : approval ? t("验收通过，待批准合并", "Verified · merge approval pending")
    : human ? t("已交付，待人工核验", "Delivered · sign-off pending")
    : submitted ? t("交付受阻", "Delivery blocked") : t("最终评审受阻", "Final review blocked");
  const status = !failed && view.phase && view.run_id === runId ? title : "";
  useEffect(() => {
    onStatus(status);
    return () => onStatus("");
  }, [onStatus, status]);
  if (failed) return <div className="wf-delivery" role="alert">{t("暂时无法读取评审状态，将自动重试。", "Review status unavailable. Retrying automatically.")}</div>;
  if (!status) return null;
  const checks = Object.values(view.checks || {});
  const messages: Record<string, string> = {
    confirm_existing_merge: t("请核对原分支、候选和合并提交。确认后将补齐交付回执，不会再次合并。", "Check the original head, candidate and merge commit. Confirmation records the receipt without merging again."),
    delivery_reconciliation_unproven: t("无法核实原合并。请检查分支、审批、工作树及最终验证记录。已阻止重试。", "Cannot verify the original merge. Check refs, approval, worktree and final checks. Retry is blocked."),
    pre_delivery_human_approval: t("请核对候选提交和目标分支。批准后将执行本地合并。", "Review the candidate commit and target branch. Approval permits a local merge."),
    candidate_commit_mismatch: t("候选分支已变更，需重新验收。", "The candidate has changed and needs verification again."),
    delivery_commit_mismatch: t("目标分支与验收版本不一致，请重新核对交付回执。", "The target no longer matches the reviewed commit. Check the receipt."),
    post_delivery_requires_shipment: t("验收需要实际交付，请检查交付策略。", "Check the delivery policy. This review requires a shipment."),
    post_delivery_human_review: t("请对照以下要求核验真实交付结果。", "Verify the delivered result against these requirements."),
  };
  const reason = String(view.reason || "");
  return <section className="wf-delivery" aria-label={title}>
    <div className="wf-delivery-head"><ClipboardCheck size={16} /><strong>{title}</strong>
      <span>{waiting ? "Judge" : human ? t("验收人","Reviewer") : t("项目负责人","Project owner")}</span>
      {view.target_commit && <code title={view.target_commit}>{view.branch && view.branch + " · "}{view.target_commit.slice(0, 12)}</code>}
    </div>
    {!waiting && <p>{messages[reason] || reason}</p>}
    {checks.length > 0 && <ul>{Array.from(new Map(checks.map(c => [c.acceptance_id, c])).values()).map(c =>
      <li key={c.acceptance_id}><strong>{c.acceptance_id}</strong> · {c.statement}</li>)}</ul>}
    {view.original_head && <code>{t("合并前", "Before merge")} · {view.original_head}</code>}
    {view.delivered_commit && <code>{t("交付提交", "Delivered commit")} · {view.delivered_commit}</code>}
    {view.final_tag && <code>{view.tag_exists ? t("已核对标签", "Verified tag") : t("将补建标签", "Tag to restore")} · {view.final_tag}</code>}
    {view.unavailable && <p>{t("暂不可重审", "Re-review unavailable")} · {view.unavailable}</p>}
    {view.action && <ReviewForm key={[view.event_id, view.delivered_commit, view.tag_exists].join(":")} view={view} projectId={projectId} ready={actionReady}
      reload={() => refresh(value => value + 1)} />}
  </section>;
}

function ReviewForm({ view, projectId, ready, reload }: {
  view: DeliveryCheckpoint; projectId: string; ready: boolean; reload: () => void;
}) {
  const t = usePlanText();
  const [evidence, setEvidence] = useState("");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const approve = view.action === "approve_delivery";
  const reconcile = view.action === "reconcile_delivery";
  const sign = view.action === "confirm_delivery";
  const correction = view.new_inputs?.claim_set_correction;
  const disabled = !ready || busy || !evidence.trim() || ((sign || approve || reconcile) && !ack);
  async function submit() {
    if (disabled) return;
    setBusy(true);
    setError("");
    try {
      const data = await applyDeliveryReview(projectId, {
        run_id: view.run_id, action: view.action, event_id: view.event_id, target_commit: view.target_commit,
        ...(approve && { branch: view.branch }),
        ...(reconcile && { branch: view.branch, original_head: view.original_head, final_tag: view.final_tag,
          delivered_commit: view.delivered_commit, delivery_operation_id: view.delivery_operation_id }),
        evidence: evidence.trim(), acknowledged: ack, delivery_event_id: view.delivery_event_id,
        reviewed_claim_ids: Object.keys(view.checks || {}).sort(),
      });
      if (!data.ok) setError(String(data.reason || data.status));
    } catch {
      setError(t("未确认提交结果，正在刷新状态。", "Could not confirm submission. Checking status."));
    } finally {
      setBusy(false);
      reload();
    }
  }
  const label = approve ? t("审批依据", "Approval evidence") : sign || reconcile ? t("核验证据或记录链接", "Evidence or audit record") : t("补充证据说明", "Supplemental evidence");
  return <>
    {sign || approve || reconcile ? <label><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} />
      {approve ? t("我批准将上述候选提交合并到指定的本地分支", "I approve merging this candidate into the specified local branch")
        : reconcile ? t("已核对原合并，确认补齐上述标签和回执", "I verified the existing merge and confirm the tag and receipt")
        : t("我已逐项核验上述提交和交付要求", "I verified the listed commit and every delivery requirement")}</label>
      : <p>{t("只重审当前候选版本。申请重审不会签认交付。", "Re-review only this candidate. Delivery sign-off is a separate action.")}</p>}
    {correction && <p>{t("按本轮审批更新验收清单", "Review against the approved claim set")} · <code>
      {correction.historical_digest.slice(0, 10)} → {correction.current_pin.goal_claim_set_digest.slice(0, 10)}</code></p>}
    {view.new_inputs?.candidate_reports?.map(r => <details key={r.ref}><summary>{t("新增 QA 报告", "Additional QA report")}</summary><code>{r.ref}</code></details>)}
    <div className="wf-delivery-actions">
      <input type="text" aria-label={label} placeholder={label} maxLength={2000} value={evidence} onChange={e => setEvidence(e.target.value)} />
      <button type="button" disabled={disabled} onClick={() => void submit()}>{busy ? t("提交中","Submitting")
        : approve ? t("批准本地合并", "Approve local merge")
        : reconcile ? t("补齐交付回执", "Restore delivery receipt")
        : sign ? t("签认交付","Confirm delivery") : t("申请重审","Request re-review")}</button>
    </div>
    {error && <span role="alert">{error}</span>}
  </>;
}
