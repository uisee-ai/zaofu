import type { Snapshot } from "../../api/types";
import { asRecord, asStringArray, textValue } from "../../app/shared";
import type { WorkflowRequest } from "./workflowProposalModel";

type Text = (cn: string, en: string) => string;

export const defaultQuery = { search: "", filter: "all", order: "recent", scroll: 0 };

const number = (n: unknown) => typeof n === "number" && Number.isFinite(n) && n >= 0 ? n : undefined;
const date = (s: unknown) => Date.parse(textValue(s)) || 0;

export function metrics(request?: WorkflowRequest) {
  const facts = asRecord(request?.observations);
  const start = date(facts.started_at);
  const end = ["running", "paused"].includes(textValue(request?.status)) ? Date.now() : date(facts.ended_at);
  return {
    recent: Math.max(date(facts.last_event_at), date(request?.updated_at), date(request?.created_at)),
    agents: number(facts.agents), tokens: number(facts.tokens),
    elapsed: start && end >= start ? Math.floor((end - start) / 1000) : undefined,
    stages: asStringArray(facts.stages), stage: textValue(facts.last_stage),
    stageTokens: asRecord(facts.stage_tokens), operationTokens: asRecord(facts.operation_tokens),
  };
}

export type Observations = ReturnType<typeof metrics>;

export function duration(seconds?: number) {
  if (seconds == null) return "—";
  const mins = Math.floor(seconds / 60);
  return mins > 59 ? Math.floor(mins / 60) + "h " + mins % 60 + "m"
    : mins ? mins + "m " + seconds % 60 + "s" : seconds + "s";
}

export function statusInfo(status: string, t: Text) {
  const labels: Record<string, string> = {
    checking: t("核实中", "Checking"), linked_task: t("关联任务", "Linked task"),
    proposed: t("待审批", "Awaiting approval"), clarifying: t("待澄清", "Clarification"),
    ready: t("待准备", "Ready"), draft: t("草稿", "Draft"),
    preparation_failed: t("准备失败", "Preparation failed"), preparation_blocked: t("准备受阻", "Preparation blocked"),
    synthesis_queued: t("等待生成", "Waiting for plan"), synthesis_running: t("生成方案中", "Preparing plan"),
    requested: t("已请求", "Requested"), submitted: t("已提交", "Submitted"), approved: t("已批准", "Approved"),
    waiting_human: t("等待人工处理", "Waiting for input"), recovering: t("恢复中", "Recovering"),
    waiting: t("等待调度", "Waiting"), queued: t("排队中", "Queued"), running: t("运行中", "Running"), paused: t("已暂停", "Paused"),
    blocked: t("已阻塞", "Blocked"), failed: t("失败", "Failed"), completed: t("已完成", "Completed"),
    done: t("已完成", "Completed"), rejected: t("已拒绝", "Rejected"), cancelled: t("已取消", "Cancelled"),
    abandoned: t("已终止", "Abandoned"), archived: t("已归档", "Archived"),
  };
  const group = ["waiting_human", "proposed", "clarifying", "blocked", "failed", "ready", "draft", "preparation_failed", "preparation_blocked"].includes(status)
    ? "attention" : ["completed", "done"].includes(status) ? "completed"
    : status === "recovering" ? "running" : ["paused", "running"].includes(status) ? status : "other";
  return { label: labels[status] ?? (status || "—"), group,
    tone: ["preparation_failed", "failed", "blocked", "preparation_blocked"].includes(status) ? "failed" : group };
}

function origin(item: WorkflowRequest, t: Text) {
  const binding = asRecord(item.origin_binding);
  const surface = textValue(binding.surface);
  const source = surface === "kanban_agent" ? t("对话", "Chat")
    : surface === "channel" ? t("频道", "Channel") : surface === "cli" ? "CLI" : "";
  const kind = textValue(item.selected_flow_family) || textValue(item.kind);
  const types: Record<string, string> = { prd: "PRD", issue: t("工单", "Issue"), refactor: t("重构", "Refactor") };
  return [source, types[kind] || kind].filter(Boolean).join(" · ");
}

export function workflowRows(requests: WorkflowRequest[], snapshot: Pick<Snapshot, "project" | "tasks" | "archive_tasks"> | null, project: string, t: Text) {
  const tasks = !snapshot || snapshot.project?.project_id !== project
    ? [] : [...(snapshot.tasks ?? []), ...(snapshot.archive_tasks ?? [])];
  const byTask = new Map(tasks.map(task => [task.id, task]));
  const seen = new Set<string>();
  const rows = requests.flatMap(item => {
    const request = textValue(item.request_id);
    const run = textValue(item.run_id);
    if (!request) return [];
    seen.add("request:" + request);
    if (run) seen.add("run:" + run);
    const task = textValue(item.task_id);
    return [{ request, run, task, fallback: false, status: textValue(item.activity_phase) || textValue(item.status),
      title: textValue(item.objective) || byTask.get(task)?.title || request,
      source: origin(item, t), ...metrics(item) }];
  });
  // Keep historical root tasks reachable even after their Request was archived.
  for (const task of tasks) {
    if (task.parent_task_id || task.contract?.parent_task_id || task.fanout?.child_id) continue;
    const binding = task.task_card?.execution;
    const request = binding?.request_id || "";
    const run = binding?.workflow_run_id || "";
    if (!request && !run || (run ? seen.has("run:" + run) : seen.has("request:" + request))) continue;
    if (run) seen.add("run:" + run);
    if (request) seen.add("request:" + request);
    rows.push({ request, run, task: task.id, title: task.title, fallback: true,
      status: "linked_task", source: "ZaoFu", ...metrics() });
  }
  return rows;
}
