import {
  AlertCircle,
  CheckCircle2,
  Circle,
  CircleDashed,
  CircleDot,
  GitPullRequest,
  PencilRuler,
  Timer,
} from "lucide-react";
import { TaskRunState } from "../kanban/TaskRunState";
import { useTr } from "./api";
import { stages, successful, type Delivery, type Stage, type WorkRow } from "./workItemsModel";

type Tr = ReturnType<typeof useTr>;
const labels = {
  triage: ["分诊", "Triage"],
  ready: ["待开始", "Ready"],
  design: ["设计", "Design"],
  building: ["开发", "Build"],
  review: ["评审验收", "Review"],
  closed: ["已结束", "Closed"],
} as const;
const icons = {
  triage: CircleDashed,
  ready: Circle,
  design: PencilRuler,
  building: CircleDot,
  review: GitPullRequest,
  closed: CheckCircle2,
};

export const stageName = (stage: Stage, t: Tr) => t(labels[stage][0], labels[stage][1]);
export function kindName(kind: string, t: Tr) {
  const types: Record<string, string> = {
    bugfix: t("缺陷", "Bug"),
    feat: t("增强需求", "Enhancement"),
    group: t("外部父项", "Parent"),
    triage: t("待分类", "Unclassified"),
  };
  return types[kind] || kind;
}
export function StageLabel({ stage }: { stage: Stage }) {
  const t = useTr();
  const Icon = icons[stage];
  return (
    <span className="wi-stage" data-stage={stage}>
      <Icon size={14} />
      {stageName(stage, t)}
    </span>
  );
}
export function NextStep({ delivery }: { delivery: Delivery }) {
  const t = useTr();
  if (delivery.workflow) return <span className="wi-next" data-attention={Boolean(delivery.attention)}>
    <TaskRunState workflow={delivery.workflow} t={t} attention={delivery.attention} />
  </span>;
  const signals: Record<Delivery["signal"], string> = {
    workflow: t("工作流状态待核实", "Workflow status unconfirmed"),
    classify: t("待确认分类", "Classify issue"),
    unplanned: t("待安排", "Not scheduled"),
    submitted: t("已提交，等待执行状态", "Submitted · awaiting status"),
    starting: t("运行环境启动中", "Runtime starting"),
    startFailed: t("运行环境启动失败", "Runtime failed to start"),
    approve: t("待批准执行", "Awaiting approval"),
    changed: t("需求变更，待复核", "Review changes"),
    blocked: t("需要介入", "Needs attention"),
    waiting: t("等待依赖", "Waiting"),
    active: t("执行中", "Running"),
    assigned: t("已分配", "Assigned"),
    review: t("待核验", "Awaiting review"),
    verifiedOpen: t("本地已验证 · 外部未关闭", "Verified locally · Issue open"),
    done: t("已完成", "Completed"),
    cancelled: t("已终止", "Stopped"),
    remoteClosed: t("外部已关闭", "Closed externally"),
    accept: t("待核对功能交付", "Check delivery"),
    planning: t("规划中", "Planning"),
    unknown: t("暂无执行信息", "No execution data"),
  };
  return (
    <span className="wi-next" data-attention={Boolean(delivery.attention)}>
      {delivery.attention && <AlertCircle size={14} />}
      {delivery.signal === "waiting" && <Timer size={14} />}
      <span>
        {signals[delivery.signal]}
        {delivery.actor && " · " + delivery.actor}
      </span>
    </span>
  );
}

export function deliveryReason({ signal, reason }: Delivery, t: Tr) {
  if (signal === "startFailed") {
    if (reason === "environment_resource_busy")
      return t("运行环境资源被占用，请等占用结束后重试。", "Environment resource in use. Retry after it is released.");
    if (reason === "runtime_start_failed")
      return t(
        "请先检查项目的启动日志，修复环境后再重试。",
        "Check the project startup log and resolve the failure before retrying.",
      );
  }
  return reason;
}

export function WorkProgress({ row }: { row: WorkRow }) {
  const t = useTr();
  const { delivery } = row;
  return (
    <div className="wi-progress">
      <ol aria-label={t("交付阶段", "Delivery stage")}>
        {stages.map((stage) => (
          <li key={stage} aria-current={stage === delivery.stage ? "step" : undefined}>
            <span />
            {stageName(stage, t)}
          </li>
        ))}
      </ol>
      <div className="ix-row">
        <NextStep delivery={delivery} />
        {row.item?.link.route && <small className="ix-end">{row.item.link.route}</small>}
      </div>
      {delivery.reason && <small>{deliveryReason(delivery, t)}</small>}
    </div>
  );
}

export function Counts({ row }: { row: WorkRow }) {
  const t = useTr();
  const closed = row.children.filter((i) => i.state === "closed").length;
  const done = row.tasks.filter(successful).length;
  return (
    <span className="wi-counts">
      {!!row.children.length && (
        <span>
          {t("外部关闭", "Closed")} {closed}/{row.children.length}
        </span>
      )}
      {!!row.tasks.length && (
        <span>
          {t("任务成功", "Succeeded")} {done}/{row.tasks.length}
          <progress aria-label={t("任务成功", "Succeeded")} max={row.tasks.length} value={done} />
        </span>
      )}
      {!row.children.length && !row.tasks.length && <span>{t("暂无关联", "No links")}</span>}
    </span>
  );
}
