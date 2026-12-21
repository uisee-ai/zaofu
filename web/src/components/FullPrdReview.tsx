import { useEffect, useState } from "react";
import { getPrdAdmission, postAction, type PrdAdmission } from "../api/client";
import { useUiPreferences } from "../app/UiPreferences";
import { resolvedLanguage } from "../lib/uiPreferences";

type Counts = Pick<PrdAdmission, "criteria_count" | "scope_count" | "max_scope_files" | "max_acceptance_criteria">;

export function lightLimitMessage(review: Counts, zh: boolean) {
  const { criteria_count: criteria, scope_count: files, max_acceptance_criteria: maxCriteria, max_scope_files: maxFiles } = review;
  const items = [
    maxCriteria && criteria > maxCriteria && (zh
      ? `${criteria} 条验收条件（上限 ${maxCriteria} 条）`
      : `${criteria} acceptance criteria (limit ${maxCriteria})`),
    maxFiles && files > maxFiles && (zh
      ? `${files} 个文件（上限 ${maxFiles} 个）`
      : `${files} files (limit ${maxFiles})`),
  ].filter(Boolean).join(zh ? "、" : " and ");
  return zh ? `超出 Light 单任务限制，当前有 ${items}。` : `Exceeds Light limits per task with ${items}.`;
}

export function FullPrdReview({ projectId, taskId, enabled }: {
  projectId: string; taskId: string; enabled: boolean;
}) {
  const { preferences } = useUiPreferences();
  const zh = resolvedLanguage(preferences) === "zh-CN";
  const [review, setReview] = useState<PrdAdmission>();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setReview(undefined);
    getPrdAdmission(projectId, taskId, controller.signal).then(({ review }) => {
      if (!controller.signal.aborted && review?.task_id === taskId) setReview(review);
    }).catch(() => {
      if (!controller.signal.aborted) setError(zh ? "无法获取 PRD 准入条件，请刷新重试。" : "Refresh to retry the PRD eligibility check.");
    });
    return () => controller.abort();
  }, [projectId, taskId, zh]);

  async function prepare() {
    if (!review || pending || !enabled) return;
    setPending(true);
    setError("");
    try {
      const result = await postAction("workflow-request", {
        task_id: taskId, prepare_workflow: true, prepare_full_prd: true,
        task_contract_digest: review.task_contract_digest,
        prior_terminal_event_id: review.prior_terminal_event_id,
      }, projectId);
      if (result.ok && result.request_id === review.request_id) setReview({ ...review, prepared: true });
      else setError(result.reason || result.status);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPending(false);
    }
  }

  if (!review || review.task_id !== taskId) return error ? <small role="alert">{error}</small> : null;
  const recovery = !!review.prior_terminal_event_id;
  return <div className="reader-followup" data-testid="full-prd-review">
    <strong>{zh ? "建议使用完整 PRD 工作流" : "Full PRD workflow recommended"}</strong>
    <p>{lightLimitMessage(review, zh)} {zh
      ? "完整工作流会保留原需求并拆分任务。审阅并批准配置后才会启动。"
      : "Keep all requirements and split the work. Starting requires configuration approval."}</p>
    {review.prepared
      ? <a href={"?page=workflows&" + new URLSearchParams({ project: projectId, request: review.request_id })}>
        {zh ? "审阅完整方案" : "Review full plan"}</a>
      : <button type="button" className="mb-btn-primary" disabled={!enabled || pending} onClick={() => void prepare()}>
        {pending ? zh ? "正在准备…" : "Preparing…" : recovery
          ? zh ? "从原任务重新规划" : "Replan original task"
          : zh ? "准备完整方案" : "Prepare full plan"}
      </button>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
