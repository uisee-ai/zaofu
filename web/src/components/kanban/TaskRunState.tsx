import { Activity, CircleAlert, CircleCheck, CirclePause, GitBranch, RotateCw } from "lucide-react";
import { statusInfo } from "../workflow/workflowIndexModel";
import type { matchingWorkflow } from "./taskWorkflow";
import "./taskRunState.css";

type Props = {
  workflow: NonNullable<ReturnType<typeof matchingWorkflow>>;
  t: (cn: string, en: string) => string;
  attention?: boolean;
};

export function TaskRunState({ workflow, t, attention }: Props) {
  const { label, tone: statusTone } = statusInfo(workflow.status, t);
  const tone = attention && statusTone !== "failed" ? "attention" : statusTone;
  const Icon = workflow.status === "recovering" ? RotateCw : tone === "running" ? Activity
    : tone === "completed" ? CircleCheck : tone === "paused" ? CirclePause
    : tone === "attention" || tone === "failed" ? CircleAlert : GitBranch;
  return <span className="task-run-state" data-tone={tone}>
    <Icon size={15} aria-hidden />
    <span>{t("工作流" + label, "Workflow " + label.toLowerCase())}</span>
    {workflow.revision != null && <span className="task-run-revision" title={t("版本 ", "Revision ") + workflow.revision}>
      R{workflow.revision}
    </span>}
  </span>;
}
