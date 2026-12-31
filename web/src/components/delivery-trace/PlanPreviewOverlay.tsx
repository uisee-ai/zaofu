import { useUiPreferences } from "../../app/UiPreferences";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Check, X, MessageSquare } from "lucide-react";
import "./planOwnerResponse.css";
import type { PlanPreview } from "../../api/types";
import { planEvidenceIncomplete } from "./planReviewModel";
import { usePlanReviewBody } from "./usePlanReviewBody";
import { MarkdownText } from "../agent-session/MarkdownText";
const PlanReviewReader = lazy(() => import("./PlanReviewReader"));
const PlanArtifactChat = lazy(() => import("../workflow/PlanArtifactChat"));

export function PlanPreviewOverlay({
  projectId,
  preview: envelope,
  actionError,
  loading,
  busy,
  rejectReason,
  onRejectReason,
  editing,
  onRead,
  reviewBusy,
  onReviewBusy,
  onApplied,
  onClose,
  onApprove,
  onReject,
  onRepair,
  ownerDecision,
  decisionReady,
  actionKey,
  readOnly = false,
}: {
  readOnly?: boolean;
  projectId?: string;
  preview: PlanPreview | null;
  actionError?: string;
  loading: boolean;
  busy: string;
  rejectReason: string;
  onRejectReason: (value: string) => void;
  editing: boolean;
  onRead: () => void;
  reviewBusy: boolean;
  onReviewBusy: (value: boolean) => void;
  onApplied: () => Promise<void>;
  onClose: () => void;
  onApprove: () => void;
  onReject: () => void;
  onRepair: () => void;
  ownerDecision: boolean;
  decisionReady: boolean;
  actionKey: string;
}) {
  const { t: uiText } = useUiPreferences();
  const modal = useRef<HTMLDialogElement>(null);
  const [showContext, setShowContext] = useState(false);
  const [bodyRequested, setBodyRequested] = useState(false);
  const { preview, loading: bodyLoading, error: bodyError } = usePlanReviewBody(envelope, projectId, editing || showContext || bodyRequested);
  const [focused, setFocused] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("reader") === "focus");
  const toggleFocus = () => {
    const next = !focused;
    setFocused(next);
    const url = new URL(window.location.href);
    const params = new URLSearchParams(url.hash.slice(1));
    if (next) { params.set("reader", "focus"); params.set("view", "original"); } else params.delete("reader");
    if (preview?.plan_id) params.set("plan", preview.plan_id);
    url.hash = params.toString();
    window.history.replaceState(window.history.state, "", url);
    window.dispatchEvent(new Event("hashchange"));
  };
  useEffect(() => { const element = modal.current; element?.showModal(); return () => element?.close(); }, []);
  const planId = preview?.plan_id || "";
  const disabled = readOnly || Boolean((actionKey && busy.endsWith(`:${actionKey}`)) || (planId && busy.endsWith(`:${planId}`)));
  const isPrdPlan = preview?.stage_id === "prd-plan"
    || preview?.pdd_id?.startsWith("TASK-")
    || preview?.trace_id?.includes("-prd-");
  const status = preview?.status;
  const statusText = status === "pending" ? uiText("Pending approval")
    : status === "approved" ? uiText("Approved")
    : status === "rejected" ? uiText("Rejected") : status || "加载中";
  const incomplete = Boolean(bodyError || (preview && planEvidenceIncomplete(preview)));
  return (
    <dialog ref={modal} className={`plan-preview-overlay${focused ? " is-focused" : ""}`} aria-label={uiText("Plan preview")} onCancel={(event) => { event.preventDefault(); if (!reviewBusy) onClose(); }}>
      <div className="plan-preview-toolbar">
        <div>
          <strong>{preview?.content_profile === "derived_plan_full" ? uiText("Full PRD preview") : isPrdPlan ? uiText("PRD execution plan") : uiText("Plan preview")}</strong>
          <span className="mono">{planId || "loading"}</span>
          <span className="plan-decision-state" data-status={status} aria-live="polite">
            {readOnly && <>{uiText("Read only")} · </>}{statusText}
          </span>
          {preview?.content_profile === "derived_plan_full" && preview.markdown ? (
            <span className="muted">{uiText("Document")} {preview.markdown.length.toLocaleString()} 字符 · Task Map 为辅助拆分</span>
          ) : null}
        </div>
        <div className="plan-preview-toolbar-actions">
          <button type="button" className="delivery-action-button" data-reading-mode aria-pressed={focused} disabled={editing || loading || !preview} onClick={toggleFocus}>
            {focused ? uiText("Return to review") : uiText("Focus reading")}
          </button>
          <button type="button" className="delivery-action-button" aria-expanded={showContext} onClick={() => setShowContext(!showContext)}>{uiText("Engineering context")}</button>
          {!readOnly && !ownerDecision && <button type="button" className="delivery-action-button plan-confirm" onClick={onApprove} disabled={!preview || preview.status !== "pending" || !decisionReady || disabled || reviewBusy || loading || incomplete}>
            <Check size={14} /> {uiText("Approve")}
          </button>
          }
          {!readOnly && !ownerDecision && <>
          <input
            value={rejectReason}
            placeholder={uiText("reject reason")}
            onChange={(event) => onRejectReason(event.target.value)}
            disabled={status !== "pending" || disabled || reviewBusy}
          />
          <button type="button" className="delivery-action-button" onClick={onReject} disabled={!preview || preview.status !== "pending" || !decisionReady || disabled || reviewBusy || !rejectReason.trim()}>
            <X size={14} /> {uiText("Reject")}
          </button>
          </>}
          {!readOnly && <button type="button" className="delivery-action-button" onClick={editing ? onRead : onRepair} disabled={!preview || disabled || reviewBusy}>
            <MessageSquare size={14} /> {editing ? uiText("Return to review") : uiText("Quote to edit")}
          </button>}
          <button type="button" className="icon-button" data-close-preview title={uiText("Close preview")} onClick={onClose} disabled={reviewBusy}>
            <X size={16} />
          </button>
        </div>
        {actionError && <p className="plan-review-notice" role="alert">{actionError}</p>}
      </div>
      <div className={`plan-preview-body${showContext ? "" : " plan-context-collapsed"}`}>
        <main className={`plan-preview-reader${editing ? " plan-preview-editing" : ""}`}>
          {ownerDecision && preview && <section aria-label="Owner 答复" className="plan-owner-response">
            <strong>候选计划待澄清，尚未通过 Critic</strong>
            <p>请逐项回答下列问题。提交后在当前 Run 重新规划，之后仍需审批新版 Plan 才能实施。</p>
            <ol>{preview.owner_decision_items?.map((item) => <li key={item.decision_id || item.question}>
              <strong>{item.decision_id}</strong>：{item.question}
            </li>)}</ol>
            <textarea aria-label="Owner 答复内容" rows={4} value={rejectReason}
              placeholder="按问题编号填写选择、理由和适用范围；保留仍未授权的操作。"
              onChange={(event) => onRejectReason(event.target.value)} disabled={preview.status !== "pending" || disabled || reviewBusy} />
            <button type="button" className="delivery-action-button" onClick={onReject}
              disabled={preview.status !== "pending" || !decisionReady || disabled || reviewBusy || loading || !rejectReason.trim()}>
              提交答复并重新规划
            </button>
          </section>}
          {!loading && preview?.artifacts_error && <p className="plan-review-notice" role="alert">
            暂不能批准。当前计划的材料未通过校验，请检查工程上下文并重新打开预览。{preview.artifacts_error}
          </p>}
          {!loading && !preview?.artifacts_error && preview?.content_kind === "digest_only" && <p className="plan-review-notice" role="status">
            {incomplete ? "仅有计划摘要，尚未绑定完整 Plan 正文。任务图未通过完整性检查，暂不能批准。"
              : "当前为任务图规划，未附独立计划正文。请核对任务、验收条件和材料后再决定。"}
          </p>}
          {!loading && preview?.content_kind === "unavailable" && <p role="alert">完整计划不可用：{preview.content_error || "未找到可读正文"}</p>}
          {bodyError && <p role="alert">审阅正文读取失败：{bodyError}</p>}
          {bodyLoading && <p role="status">正在读取审阅正文，其他视图仍可使用…</p>}
          {loading ? <p className="muted">{uiText("Loading...")}</p> : <Suspense fallback={<p className="muted">{uiText("Loading...")}</p>}>
            {preview && (editing
              ? (preview.content_state === "deferred" ? <p>正在加载可引用的同版正文…</p> : <PlanArtifactChat key={`${projectId}:${planId}`} preview={preview} projectId={projectId || "default"} disabled={disabled} onBusy={onReviewBusy} onApplied={onApplied} />)
              : <PlanReviewReader key={`${projectId}:${planId}`} preview={preview} projectId={projectId || "default"} onBodyRequested={setBodyRequested} />)}
          </Suspense>}
        </main>
        <aside className="plan-preview-context" hidden={!showContext}>
          {!readOnly && <p className="muted">{editing ? "选中文字，点击「引用到 Agent」说明修改要求，检查 Diff 后 Apply。" : "点击上方「引用编辑」，可选段并通过 Agent 修改。"}</p>}
          <dl className="plan-approval-meta">
            <div><dt>{uiText("Document")}</dt><dd>{planContentKindLabel(preview)}</dd></div>
            <div><dt>内容契约</dt><dd>{planContentProfileLabel(preview?.content_profile)}</dd></div>
            <div><dt>{uiText("Version")}</dt><dd className="mono">{planId || "-"}</dd></div>
            <div><dt>{uiText("status")}</dt><dd>{preview?.status || "-"}</dd></div>
            <div><dt>{uiText("stage")}</dt><dd>{preview?.stage_id || "-"}</dd></div>
            <div><dt>{uiText("tasks")}</dt><dd>{preview?.task_count ?? preview?.task_map_summary?.task_count ?? "-"}</dd></div>
            <div><dt>本次审批问题</dt><dd>{preview?.decision_count ?? preview?.owner_decision_items?.length ?? 0}</dd></div>
            <div><dt>全部决定登记</dt><dd>{preview?.decision_review?.available ? preview.decision_review.counts.total : "未绑定"}</dd></div>
            <div><dt>待决定 / 明确阻塞</dt><dd>{preview?.decision_review?.available ? `${preview.decision_review.counts.pending} / ${preview.decision_review.counts.blocking}` : "未声明"}</dd></div>
            <div><dt>已授权待落实</dt><dd>{preview?.decision_review?.available ? preview.decision_review.counts.follow_up : "未声明"}</dd></div>
            <div><dt>{uiText("trace")}</dt><dd>{preview?.trace_id || "-"}</dd></div>
          </dl>
          {preview?.decision_review?.error && <p role="alert">{preview.decision_review.error}</p>}
          {preview?.review_packet && <details open>
            <summary>SDD/TDD 审核包 · {preview.review_packet.status}</summary>
            <ul>
              {preview.review_packet.sections.map((section) => <li key={section.id}>
                <strong>{section.title}</strong> <span className="muted">· {section.status}</span>
                {section.notes?.map((note, index) => <div className="muted" key={index}>{note}</div>)}
              </li>)}
            </ul>
            {(preview.review_packet.diagnostics?.length ?? 0) > 0 && <div role="alert">
              <strong>需要处理的诊断</strong>
              <ul>
                {preview.review_packet.diagnostics?.map((diagnostic) => <li key={diagnostic.code}>
                  <span className="mono">{diagnostic.code}</span> · {diagnostic.message}
                </li>)}
              </ul>
            </div>}
          </details>}
          {preview?.digest_markdown && preview.content_kind !== "digest_only" && <details>
            <summary>计划摘要（机械检查）</summary>
            <MarkdownText content={preview.digest_markdown} />
          </details>}
          {(preview?.owner_decision_items?.length ?? 0) > 0 && <details open>
            <summary>Owner decisions ({preview?.owner_decision_items?.length})</summary>
            <ol>
              {preview?.owner_decision_items?.map((item) => <li key={item.decision_id || item.question}>
                <strong>{item.decision_id || "Decision"}</strong>: {item.question || "Owner decision required"}
              </li>)}
            </ol>
          </details>}
          {(preview?.requirement_artifacts?.length ?? 0) > 0 && <details open>
            <summary>需求原文 ({preview?.requirement_artifacts?.length})</summary>
            <p className="muted">打开原始需求文档核对范围、章节和未决项。</p>
            <ul>
              {preview?.requirement_artifacts?.map((artifact) => <li key={artifact.name}>
                <a href={`/api/projects/${encodeURIComponent(projectId || "default")}/plans/${encodeURIComponent(planId)}/artifacts/${encodeURIComponent(artifact.name)}`} target="_blank" rel="noreferrer">{artifact.name}</a>
              </li>)}
            </ul>
          </details>}
          {(preview?.task_map_summary?.tasks?.length ?? 0) > 0 && <details>
            <summary>任务图 ({preview?.task_map_summary?.task_count ?? 0})</summary>
            <ul>
              {preview?.task_map_summary?.tasks?.map((task) => <li key={task.task_id || task.title}>
                <strong>{task.task_id}</strong> {task.title}
                {task.blocked_by ? <span className="muted"> · blocked by {task.blocked_by}</span> : null}
              </li>)}
            </ul>
          </details>}
          {preview?.task_map_markdown && <details>
            <summary>完整 Task Map 详情</summary>
            <MarkdownText content={preview.task_map_markdown} />
          </details>}
          {(preview?.artifacts?.length ?? 0) > 0 && <nav aria-label={uiText("Plan artifacts")}>
            <h3>工程附件（同版）</h3>
            {preview?.artifacts?.map((artifact) => <p key={artifact.name}>
              <a href={`/api/projects/${encodeURIComponent(projectId || "default")}/plans/${encodeURIComponent(planId)}/artifacts/${encodeURIComponent(artifact.name)}`} target="_blank" rel="noreferrer">{artifact.name}</a>
            </p>)}
          </nav>}
          <details><summary>版本与来源引用</summary>
            <pre className="delivery-raw-block">{JSON.stringify(preview?.refs ?? {}, null, 2)}</pre>
          </details>
        </aside>
      </div>
    </dialog>
  );
}

function planContentProfileLabel(profile?: string): string {
  switch (profile) {
    case "derived_plan_full": return "完整派生 Plan";
    case "summary_only": return "仅摘要";
    case "derived_plan": return "派生 Plan（需核对完整性）";
    default: return "未声明";
  }
}

function planContentKindLabel(preview: PlanPreview | null): string {
  if (!preview || preview.content_kind === "unavailable") return "不可用";
  if (preview.content_profile === "summary_only" || preview.content_kind === "digest_only") return "仅摘要";
  if (preview.content_profile === "derived_plan_full") return "完整 Plan";
  return "Plan 正文（完整性未声明）";
}
