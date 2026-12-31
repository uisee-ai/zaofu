import { ChevronDown } from "lucide-react";
import type { WorkflowWait } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { resolvedLanguage } from "../../lib/uiPreferences";
import { ProviderRecoveryCard, providerLabel } from "./ProviderRecoveryCard";
import "./workflowWaits.css";

interface Props {
  projectId: string;
  waits?: WorkflowWait[];
  inline?: boolean;
}

export function WorkflowWaits({ projectId, waits, inline }: Props) {
  const { preferences } = useUiPreferences();
  const zh = resolvedLanguage(preferences) === "zh-CN";
  const text = (cn: string, en: string) => zh ? cn : en;
  if (!waits?.length) return null;
  const label = waits.every(w => w.provider) ? text("执行器状态", "Worker status") : text("运行阻塞", "Workflow blockers");
  const heading = <>{label} · {waits.length}</>;
  const entries = waits.map(wait => <article key={wait.event_id}>
      {wait.provider ? <ProviderRecoveryCard wait={wait} projectId={projectId} zh={zh} /> : <>
      <strong>{wait.owner === "run_manager" ? "Run Manager" : text("工作流负责人", "Workflow owner")}</strong>
      <small>{wait.task_id || wait.run_id}</small>
      {wait.created_at && Number.isFinite(Date.parse(wait.created_at)) && <small>
        {text("开始等待", "Waiting since")} <time dateTime={wait.created_at}>
          {new Date(wait.created_at).toLocaleString(zh ? "zh-CN" : "en-US")}
        </time>
      </small>}
      <p>{wait.reason || text("等待负责人核对本次运行", "Waiting for the owner to review this run")}</p>
      {wait.reject_reason && <p><b>{text("退回理由", "Reason for return")}</b>　{wait.reject_reason}</p>}
      <p>{wait.next_step === "inspect_evidence"
        ? text("核对采集环境和已有回执，确认执行结果后再决定是否重新授权。", "Check the environment and prior receipts before authorizing another probe.")
        : wait.next_step === "review_request"
          ? text("核对原始请求，使用当前可用的审批入口。", "Check the original request for available review actions.")
          : text("核对失败记录，补齐所需输入。此记录未附审批操作。", "Check the failed step and supply missing inputs. This notice carries no approval action.")}</p>
      {wait.resume_condition && <small>{wait.resume_condition}</small>}
      </>}
      {inline ? <small>{wait.event_id}</small> : wait.request_id && <a href={`/?${new URLSearchParams({
        project: projectId, page: "workflows", request: wait.request_id, expected_run: wait.run_id,
      })}`}>{text("查看待决工作流", "Review pending workflow")} ↗</a>}
    </article>);
  const first = waits[0];
  const preview = first.provider ? `${first.provider.backend} · ${providerLabel(first.provider, zh)}`
    : first.reject_reason || first.reason || first.task_id || first.run_id;
  return <section className="wf-holds" aria-label={label} data-testid="workflow-waits">
    {inline ? <details key={first.event_id}>
      <summary>
        <span>{heading}</span>
        <span className="wf-hold-toggle">
          <span className="wf-hold-open">{text("展开详情", "Show details")}</span>
          <span className="wf-hold-close">{text("收起详情", "Hide details")}</span>
          <ChevronDown size={14} aria-hidden />
        </span>
        <span className="wf-hold-preview">{preview}</span>
      </summary>
      {entries}
    </details> : <><header>{heading}</header>{entries}</>}
  </section>;
}
