import { Check, Copy, FileText, GitCommitHorizontal, History } from "lucide-react";
import { formatDateTime } from "../../lib/uiPreferences";
import { useState } from "react";
import type { WorkflowRequestDetail } from "../../api/types";
import { asRecord, asRecordArray, textValue } from "../../app/shared";
import { usePlanText } from "./WorkflowExecutionPlan";

export function WorkflowRunPanels({ detail, activity, onRaw, onOpenRun }: {
  detail: WorkflowRequestDetail;
  activity: boolean;
  onRaw: () => void;
  onOpenRun: (run: string) => void;
}) {
  const t = usePlanText();
  const [notice, setNotice] = useState("");
  const [copied, setCopied] = useState("");
  const events = asRecordArray(detail.lifecycle.activity);
  const run = textValue(detail.links.run_id);
  const types: Record<string, string> = {
    "workflow.submit.accepted": t("已提交方案", "Plan submitted"),
    "workflow.config.change.applied": t("已应用配置", "Configuration applied"),
    "workflow.invoke.requested": t("已请求启动", "Start requested"),
    "workflow.invoke.accepted": t("已接受启动请求", "Start accepted"),
    "run.admission.admitted": t("开始运行", "Run admitted"),
    "run.admission.queued": t("进入队列", "Queued"),
    "workflow.operation.requested": t("已分配操作", "Operation requested"),
    "workflow.operation.started": t("开始执行", "Operation started"),
    "workflow.operation.settled": t("执行结束", "Operation settled"),
    "workflow.operation.failed": t("执行失败", "Operation failed"),
    "task.attempt.started": t("任务开始", "Task started"),
    "task.attempt.succeeded": t("任务通过", "Task succeeded"),
    "run.goal.completed": t("目标完成", "Goal completed"),
    "run.completed": t("运行完成", "Run completed"),
    "run.failed": t("运行失败", "Run failed"),
    "run.cancelled": t("已取消", "Cancelled"),
  };
  if (activity) return <section className="wfr" data-testid="workflow-activity">
    <header><History size={17}/><h3>{t("运行记录", "Activity")}</h3>
      <small>{t("最近 100 条以内", "Up to 100 recent events")}</small>
      {run && <button onClick={() => onOpenRun(run)}>{t("查看运行详情", "Open run")}</button>}
    </header>
    {!events.length && <p>{t("该工作流暂无运行记录。", "No activity yet for this workflow.")}</p>}
    {events.map(event => {
      const type = textValue(event.type);
      const stamp = textValue(event.ts);
      const label = types[type] || type;
      return <article key={textValue(event.id)} className="wfr-event" data-failed={type.endsWith(".failed")}>
        <time dateTime={stamp} title={stamp}>{formatDateTime(stamp)}</time>
        <div><strong>{label}</strong>
          <small>{[event.stage, event.operation, event.task, label !== type ? type : ""].filter(Boolean).join(" · ")}</small>
        </div>
      </article>;
    })}
  </section>;

  const refs = asRecord(detail.lifecycle.refs);
  const shipped = asRecord(detail.lifecycle.shipped);
  const names: Record<string, string> = {
    completion_receipt_ref: t("完成凭据", "Completion receipt"),
    goal_dossier_ref: t("目标档案", "Goal dossier"),
    task_map_ref: t("任务映射", "Task map"),
    plan_artifact_package_ref: t("方案产物包", "Plan artifacts"),
    plan_package_ref: t("方案包", "Plan package"),
    run_contract_ref: t("运行契约", "Run contract"),
    workflow_proposal_ref: t("工作流方案", "Workflow proposal"),
    effective_config_ref: t("生效配置", "Effective configuration"),
  };
  const files = Object.entries(names).map(([key, label]) => {
    const value = refs[key] || detail.links[key];
    return { key, label, ref: typeof value === "string" ? value : textValue(asRecord(value).ref) };
  }).filter(item => item.ref);
  if (shipped.final_commit) files.unshift({ key: "commit", label: [t("合入提交", "Shipped commit"), shipped.target_branch]
    .filter(Boolean).join(" · "), ref: textValue(shipped.final_commit) });
  async function copy(key: string, ref: string) {
    try {
      await navigator.clipboard.writeText(ref);
      setCopied(key); setNotice(t("已复制", "Copied"));
    } catch {
      setCopied(""); setNotice(t("请选中引用手动复制。", "Select the reference to copy it manually."));
    }
  }
  return <section className="wfr" data-testid="workflow-artifacts">
    <header><FileText size={17}/><h3>{t("产物", "Artifacts")} · {files.length}</h3><small role="status">{notice}</small>
      {textValue(asRecord(detail.artifacts.effective_config).yaml) &&
        <button onClick={onRaw}>{t("查看配置", "View configuration")}</button>}
    </header>
    {!files.length && <p>{t("尚无已绑定的产物或提交凭据。", "No recorded artifacts or commit receipts yet.")}</p>}
    {files.map(({ key, label, ref }) =>
      <article key={key}>
        {key === "commit" ? <GitCommitHorizontal size={18} /> : <FileText size={18} />}
        <div><strong>{label}</strong><code>{ref}</code></div>
        <button aria-label={t("复制引用", "Copy reference") + " · " + label} onClick={() => void copy(key, ref)}>
          {copied === key ? <Check size={15}/> : <Copy size={15}/>}</button>
      </article>)}
  </section>;
}
