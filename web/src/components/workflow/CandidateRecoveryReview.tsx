import { useRef, useState } from "react";
import { ArrowRight, CheckCircle2, CircleAlert, RotateCcw, X } from "lucide-react";
import type { ActionResponse, CandidateRecovery } from "../../api/types";
import { usePlanText } from "./WorkflowExecutionPlan";
import "./candidateRecovery.css";

type Props = {
  plan: CandidateRecovery;
  disabled: boolean;
  onAction: (action: string, body: Record<string, unknown>) => Promise<ActionResponse>;
  onRefresh: () => Promise<void>;
};

export default function CandidateRecoveryReview({plan, disabled, onAction, onRefresh}: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [selected, select] = useState(plan.selected_task_ids?.length ? plan.selected_task_ids : plan.task_ids || []);
  const [note, edit] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const t = usePlanText();
  const reviewOnly = plan.mode === "review_only";
  const labels: Record<string, string> = {
    waiting_human: t("等待审批", "Awaiting review"), pause: t("暂缓恢复", "On hold"),
    decline: t("已拒绝，保留阻塞", "Declined, still blocked"), rediagnose: t("已重新核对证据", "Evidence refreshed"),
    approved: t("审批已保存，等待内核执行", "Approved, awaiting execution"),
    executing: reviewOnly ? t("正在重新审阅验收证据", "Reviewing the original evidence")
      : t("正在请求重新规划", "Requesting a new plan"),
    verifying: t("正在核对后继任务图", "Verifying the successor plan"),
    recovered: t("新任务图已准入", "Successor admitted"), failed: t("恢复失败", "Recovery failed"),
    superseded: t("原恢复方案已失效", "Superseded"), unavailable: t("恢复条件不满足", "Recovery unavailable"),
  };
  const notices: Record<string, string> = {
    rejected_review: t("原决策未生效，重新审阅原验收证据", "Reassess the rejected decision on its original evidence"),
    plan_failure: t("用新范围重新规划", "Replan with the reviewed scope"),
    reverify: t("保留待补证据，要求重新验收", "Retain missing evidence for fresh verification"),
    anchor_timeout: t("解除同一父任务的超时告警", "Retire the matching parent timeout"),
  };
  const status = labels[plan.status] || plan.status;
  const stages = ["waiting_human", "approved", "executing", "verifying", "recovered"];
  const index = Math.max(0, stages.indexOf(plan.status));
  const requiresNote = !note.trim();
  const unknown = plan.findings?.filter(x => x.classification === "execution_unknown").length;
  async function decide(decision: string) {
    if (busy || disabled) return;
    setBusy(true);
    setError("");
    try {
      const result = await onAction("candidate-recovery-decision", {
        workflow_run_id: plan.workflow_run_id, plan_id: plan.plan_id, revision: plan.revision,
        reason: note.trim() || "Recompute evidence and scope without dispatch.",
        decision, task_ids: decision === "approve" ? [...selected].sort() : [],
      });
      if (!result.ok) throw new Error(result.reason || result.status);
      dialog.current?.close();
    } catch (reason) {
      setError(String(reason));
    } finally {
      await onRefresh();
      setBusy(false);
    }
  }

  return <section className="cr-banner" aria-label={t("候选恢复", "Candidate recovery")}>
    {plan.status === "recovered" ? <CheckCircle2 size={16}/> : <CircleAlert size={16}/>}
    <strong>{t("规划恢复", "Plan recovery")}</strong>
    <span role="status">{status}</span>
    {plan.source_commit && <code>{plan.source_commit.slice(0, 10)}</code>}
    <button type="button" onClick={() => dialog.current?.showModal()}>
      {plan.can_decide ? t("审阅恢复方案", "Review recovery") : t("查看详情", "View details")} <ArrowRight size={14}/>
    </button>
    <dialog ref={dialog} className="cr-panel" aria-label={t("审阅恢复方案", "Review recovery")}>
      <header>
        <div><strong>{t("规划恢复", "Plan recovery")}</strong> · {status}</div>
        <button type="button" onClick={() => dialog.current?.close()} aria-label={t("关闭", "Close")}><X size={16}/></button>
      </header>
      <div className="cr-content">
        <ol>{[t("审阅","Review"), t("批准","Approval"), t("执行","Execution"),
          t("核验","Verification"), t("恢复","Recovery")].map((text, i) =>
          <li key={text} data-active={i <= index}>{text}</li>)}</ol>
        {plan.blocker && <p role="alert">{plan.blocker} {plan.blocking_event_ids?.join(" · ")}</p>}
        {plan.plan_id && <>
          {reviewOnly ? <details><summary>{t("原决策被拒原因", "Original rejection")}</summary>
            <p>{plan.reason}</p></details> : <p>{plan.reason}</p>}
          <div className="cr-facts">
            <span>{t("冻结版本", "Frozen commit")} <code title={plan.source_commit}>{plan.source_commit.slice(0,12)}</code></span>
            <span>{t("原任务图", "Task map")} <code title={plan.task_map_generation}>{plan.task_map_generation.slice(0,12)}</code></span>
            <span>{t("第", "Attempt")} {plan.attempt} {reviewOnly ? t("次重新审阅", "") : t("轮规划", "")}</span>
          </div>
          <h3>{t("本次一并处理", "Included decisions")}</h3>
          {plan.gates.map(g => <div key={g.event_id} className="cr-gate">
            {notices[g.kind]} <code>{g.event_id}</code>
          </div>)}
          {reviewOnly ? <p>{t("由编排 Agent 重新审阅冻结版本的验收记录，并提出新的计划。原决策不会重放。",
            "The orchestrator will review the frozen evidence and propose a new plan. The old decision stays rejected.")}</p> : <>
          <h3>{t("返工范围", "Rework scope")} · {plan.previous_task_ids.length} → {selected.length}</h3>
          <p>{t("保留已完成工作。产品缺陷对应的任务必选，新增范围仅限有证据的负责人。",
            "Preserve completed work. Product owners are required. Add only owners supported by evidence.")}</p>
          <div className="cr-tasks">{plan.task_ids.map(id =>
            <label key={id}><input type="checkbox" checked={selected.includes(id)}
              disabled={!plan.can_decide || busy || plan.required_task_ids.includes(id)}
              onChange={e => select(e.target.checked ? [...selected, id] : selected.filter(x => x !== id))}/>
              {id}</label>)}</div></>}
          {plan.unassigned_paths.map(path => <p key={path}>{t("归属待规划确认，未授权写入", "Unassigned, no write grant")} · <code>{path}</code></p>)}
          <details><summary>{plan.findings.length} {t("条验收义务", "verification obligations")} · {unknown} {t("条执行结果未确认", "inconclusive")}</summary>
            {Object.entries(plan.path_owners).map(([path, id]) => <p key={path}><code>{id} · {path}</code></p>)}
            {plan.findings.map(f => <p key={f.finding_id}><code title={f.finding_id}>{f.finding_id.slice(0,16)} · {f.classification}</code> {f.task_ids.join(" ")}</p>)}
          </details>
          <details><summary>{t("事件与证据", "Events and evidence")}</summary>
            {[plan.workflow_run_id, plan.candidate_failure_id, plan.plan_failure_id, plan.decision_id, plan.trigger_id,
              plan.started_event_id, plan.outcome_id, plan.successor_generation].filter(Boolean).map(id => <p key={id}><code>{id}</code></p>)}
          </details>
          {plan.note && <p>{t("上次决策", "Last decision")} · {plan.note}</p>}
          {plan.can_decide && <label className="cr-reason">{t("决策说明", "Decision rationale")}
            <textarea value={note} maxLength={2000} rows={3} onChange={e=>edit(e.target.value)}
              placeholder={t("填写原因或给 Planner 的补充要求", "Explain your decision or add planning instructions")}/>
          </label>}
          <p><strong>{reviewOnly ? t("仅授权一次重新审阅。代码修改、合并和交付仍需单独授权。",
            "One review only. Code changes, merge and delivery require separate authorization.")
            : t("仅批准重新规划。仍需独立验收和源码合并审批。",
            "Planning approval only. Verification and source merge approval remain separate.")}</strong></p>
        </>}
        {error && <p role="alert">{error}</p>}
      </div>
      {plan.can_decide && <footer>
        <button disabled={busy || disabled} onClick={() => void decide("rediagnose")}><RotateCcw size={14}/>{t("重新核对", "Recheck")}</button>
        <button disabled={busy || disabled || requiresNote} onClick={() => void decide("pause")}>{t("暂缓", "Hold")}</button>
        <button disabled={busy || disabled || requiresNote} onClick={() => void decide("decline")}>{t("拒绝", "Decline")}</button>
        <button className="cr-approve" disabled={busy || disabled || requiresNote || !!plan.blocker ||
          (!reviewOnly && !selected.some(id => !plan.previous_task_ids.includes(id)))}
          onClick={() => void decide("approve")}>{reviewOnly ? t("批准重新审阅", "Approve re-review") : t("批准并恢复", "Approve and resume")}</button>
      </footer>}
    </dialog>
  </section>;
}
