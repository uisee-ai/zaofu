import { useEffect, useState } from "react";
import { LoadingStatus } from "../common/LoadingStatus";
import { ArrowUpRight, MessageSquare, X } from "lucide-react";
import type { Task, TaskDetail } from "../../api/types";
import { getTaskDetail } from "../../api/client";
import { providers, useTr, type RemoteItem } from "./api";
import { taskDelivery, type WorkRow } from "./workItemsModel";
import { Counts, NextStep, WorkProgress } from "./WorkProgress";

export type DetailProps = {
  row: WorkRow;
  project: string;
  close: () => void;
  openGoal?: () => void;
  onDiscuss: (text: string) => void;
  onTask: (id: string) => void;
  openIssue: (item: RemoteItem) => void;
};
export function DetailHeader({
  row,
  close,
  onDiscuss,
  openGoal,
}: Pick<DetailProps, "row" | "close" | "onDiscuss" | "openGoal">) {
  const t = useTr();
  const { item } = row;
  return (
    <>
      <div className="ix-row">
        <span className="ix-tag">
          {item ? providers[item.provider] : row.type === "project" ? t("外部项目", "External project") : "ZaoFu"}
        </span>
        <b>{row.id}</b>
        {item?.url && (
          <a href={item.url} target="_blank" rel="noreferrer">
            {t("原文", "Original")} <ArrowUpRight size={13} />
          </a>
        )}
        <button className="ix-end" aria-label={t("关闭", "Close")} onClick={close}>
          <X size={15} />
        </button>
      </div>
      <h3>{row.title}</h3>
      <WorkProgress row={row} />
      <div className="ix-row">
        <button onClick={() => onDiscuss([row.id, row.title, item?.url].filter(Boolean).join("\n"))}>
          <MessageSquare size={14} />
          {t("与 AI 讨论", "Discuss with AI")}
        </button>
        {row.parentId && openGoal && <button onClick={openGoal}>
          {t("所属功能", "Feature")} · {row.parentId} <ArrowUpRight size={13} />
        </button>}
        {item?.link.feature_id &&
          (openGoal ? (
            <button onClick={openGoal}>
              {t("所属功能", "Feature")} · {item.link.feature_id}
              <ArrowUpRight size={13} />
            </button>
          ) : (
            <small>
              {t("所属功能", "Feature")} · {item.link.feature_id}
            </small>
          ))}
      </div>
    </>
  );
}

export function IssueLinks({ items, openIssue }: { items: RemoteItem[]; openIssue: DetailProps["openIssue"] }) {
  return (
    <div className="wi-related">
      {items.map((item) => (
        <button key={item.key} onClick={() => openIssue(item)}>
          <span>
            {item.title}
            <small>
              {providers[item.provider]} · {item.qualified}
            </small>
          </span>
          <small>{item.status}</small>
        </button>
      ))}
    </div>
  );
}

export function TaskLinks({ tasks, onTask }: { tasks: Task[]; onTask: DetailProps["onTask"] }) {
  const t = useTr();
  return (
    <div>
      <strong>
        {t("关联任务", "Linked tasks")} · {tasks.length}
      </strong>
      <div className="wi-related">
        {tasks.map((task) => (
          <button key={task.id} onClick={() => onTask(task.id)}>
            <span>
              {task.title}
              <small>{task.id}</small>
            </span>
            <NextStep delivery={taskDelivery(task)} />
          </button>
        ))}
      </div>
    </div>
  );
}

// The board deliberately omits large contracts. Load only the task being inspected.
function TaskArtifacts({ task, project }: { task: Task; project: string }) {
  const t = useTr();
  const [data, setData] = useState<TaskDetail>();
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError(false);
    getTaskDetail(task.id, project, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.task?.id === task.id) setData(result);
        else setError(true);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, [task.id, project, attempt]);
  const contract = data?.contract ?? task.contract;
  const criteria = Array.isArray(contract?.acceptance_criteria)
    ? contract.acceptance_criteria.filter((c) => typeof c === "string").join("\n")
    : "";
  const commit = data?.evidence?.commit;
  const verifiedCommit =
    data?.task.status === "done" && data.evidence?.verified_at && typeof commit === "string" && /^[a-f0-9]{40}([a-f0-9]{24})?$/.test(commit)
      ? commit
      : "";
  const refs = [
    ["PRD", contract?.prd_ref || contract?.product_contract_ref],
    ["Spec", contract?.spec_ref],
    [t("计划", "Plan"), contract?.plan_ref],
    ["TDD", contract?.tdd_ref],
    [t("验收条件", "Acceptance criteria"), criteria || contract?.acceptance],
    [t("验证方式", "Verification method"), contract?.verification],
    [t("验证状态", "Verification"), data?.task.verify_state || task.verify_state],
    [t("评审状态", "Judgment"), data?.task.judge_state || task.judge_state],
    [t("已验证提交", "Verified commit"), verifiedCommit],
    [t("落地提交", "Landed commit"), task.landing?.final_commit],
    ["Run", data?.execution?.workflow_run_id || task.task_card?.execution?.workflow_run_id],
    [t("工作流请求", "Workflow request"), data?.execution?.request_id || task.task_card?.execution?.request_id],
  ].filter(([, value]) => typeof value === "string" && value.trim());
  return (
    <div className="ix-stack">
      {error ? (
        <div role="alert">
          {t("任务详情暂不可用", "Task details unavailable")}{" "}
          <button onClick={() => retry((n) => n + 1)}>{t("重试", "Retry")}</button>
        </div>
      ) : (
        !data && <LoadingStatus />
      )}
      {refs.length > 0 && (
        <dl className="wi-facts">
          {refs.map(([key, value]) => (
            <div key={String(key)}>
              <dt>{String(key)}</dt>
              <dd>{String(value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {data?.deliverables?.map((file) => (
        <small key={file.name}>
          {file.name} · {file.sha256}
        </small>
      ))}
      {data && !refs.length && !data.deliverables?.length && (
        <small>{t("暂无设计或验收记录", "No design or verification records yet")}</small>
      )}
    </div>
  );
}
export function WorkEvidence({ tasks, project }: { tasks: Task[]; project: string }) {
  const t = useTr();
  const [id, select] = useState("");
  const current = tasks.find((task) => task.id === id) || tasks[0];
  if (!current) return <small>{t("暂无关联任务的验收记录", "No linked task evidence yet")}</small>;
  return (
    <div className="ix-stack">
      <strong>{t("设计与验收", "Design & verification")}</strong>
      {tasks.length > 1 ? (
        <select aria-label={t("任务证据", "Task evidence")} value={current.id} onChange={(e) => select(e.target.value)}>
          {tasks.map((task) => (
            <option key={task.id} value={task.id}>
              {task.id} · {task.title}
            </option>
          ))}
        </select>
      ) : (
        <small>
          {current.id} · {current.title}
        </small>
      )}
      <TaskArtifacts key={current.id} task={current} project={project} />
    </div>
  );
}

export function GoalDetail(props: DetailProps) {
  const { row, project, onTask, openIssue } = props;
  const t = useTr();
  const [evidence, show] = useState(false);
  const { runId: run, requestId: request } = row;
  return (
    <aside className="ix-box ix-stack ix-detail" aria-label={row.title}>
      <DetailHeader {...props} />
      <div className="ix-row">
        <Counts row={row} />
      </div>
      {row.goal && (
        <small>
          {t("本地功能状态", "Local feature state")} · {row.goal.status}
        </small>
      )}
      {(row.type === "project" || row.partial) && (
        <small>
          {t("仅统计当前可见的外部工单，覆盖范围可能不完整。", "Visible issues only. Coverage may be partial.")}
        </small>
      )}
      {row.type === "task" && <div className="ix-row">
        <button onClick={() => onTask(row.id)}>{t("打开任务", "Open task")}</button>
        {(run || request) && <a className="wi-run-link" href={"?" + new URLSearchParams({
          project, ...(request ? { page: "workflows", request } : { page: "behavior-loop", task: row.id }),
          ...(run ? { expected_run: run } : {}),
        })} title={run || request}>
          {run ? t("查看运行", "View run") : t("查看方案", "View plan")} <ArrowUpRight size={13} />
        </a>}
      </div>}
      {!!row.children.length && (
        <>
          <strong>
            {t("关联工单", "Linked issues")} · {row.children.length}
          </strong>
          <IssueLinks items={row.children} openIssue={openIssue} />
        </>
      )}
      {!!row.tasks.length && (
        <>
          {row.type !== "task" && <TaskLinks tasks={row.tasks} onTask={onTask} />}
          <details onToggle={(e) => show(e.currentTarget.open)}>
            <summary>{t("设计与验收", "Design & verification")}</summary>
            {evidence && <WorkEvidence tasks={row.tasks} project={project} />}
          </details>
        </>
      )}
    </aside>
  );
}
