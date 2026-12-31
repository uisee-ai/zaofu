import { webActionAuthHeaders } from "../../api/dashboardLaunch.js";

export type Kind = "report" | "prompt" | "workflow";
export type Rule = "interval" | "manual" | "cron";
export type TaskAgent = {
  provider: string;
  model: string;
  effort: string;
  max_runs: number;
  expires_at: string;
};
export type Job = {
  id?: string;
  name: string;
  revision?: number;
  owner?: string;
  kind: Kind;
  enabled: boolean;
  mode: Rule;
  timezone: string;
  cron: string;
  interval: number;
  overlap: string;
  catchup: number;
  retries: number;
  notify: string;
  notify_on: string;
  format: string;
  template?: string;
  version?: string;
  report?: string;
  prompt?: string;
  profile?: string;
  agent?: TaskAgent;
  remaining_runs?: number;
  permission?: string;
  session?: string;
  assets?: string[];
  max_tokens?: number;
  timeout?: number;
  strategy?: string;
  route?: string;
  statuses?: string[];
  target?: string;
  preferred?: boolean;
  source?: string;
  limit?: number;
  next?: string[];
  error?: string;
  effective_at?: string;
};
export interface Occurrence {
  id: string;
  occurrence: string;
  revision: number;
  trace_id: string;
  name: string;
  kind: Kind;
  scheduled_at: string;
  started_at?: string;
  finished_at?: string;
  status: string;
  trigger: string;
  reason?: string;
  attempt?: number;
  delivery?: string;
  delivery_error?: string;
  skipped_window?: string[];
  receipt_id?: string;
  dispatched?: number;
  downstream?: string;
  downstream_refs?: string[];
  run_ids?: string[];
  proposed?: number;
  historical_status?: string;
  historical_proposed?: number;
  submitting_task?: string;
  accepted?: boolean;
  retry_at?: string;
  usage?: Record<string, number>;
}
export type Profile = {
  id: string;
  provider: string;
  model: string;
  effort: string;
  expires_at: string;
  max_runs: number;
  timeout: number;
  max_tokens: number;
  assets: string[];
  cost_limit?: number;
  cost_per_run?: number;
};
export type Template = Pick<Job, "kind" | "prompt" | "report" | "strategy"> & { id: string; version: string; name?: string };
export type Candidate = {
  task_id: string;
  title: string;
  route: string;
  status: string;
  reason: string;
  run_id?: string;
  downstream?: string;
  proposal_digest?: string;
  decision?: string;
  decision_occurrence?: string;
  request_id?: string;
  invoke_id?: string;
  downstream_event_id?: string;
  blockers?: { kind?: string; title?: string; fix_it?: string }[];
};
export interface Follow {
  id: string;
  binding: string;
  task_id: string;
  source_task_id: string;
  workflow_run_id: string;
  deadline: string;
  status: string;
  follow_mode: "notify" | "resume";
  evidence_event_id?: string;
}
export type Preview = { agent_digest?: string; job: Job; next: string[]; candidates?: Candidate[] };
export interface Overview {
  jobs: Job[];
  task_grants?: boolean;
  attention_ids?: string[];
  follows?: Follow[];
  runs: Occurrence[];
  run_count: number;
  execution_summary?: {
    completed: number;
    failed: number;
    pending_approvals: number;
    dispatched: number;
    no_dispatch: number;
    timed: number;
    average_ms: number | null;
    metered: number;
    tokens: number | null;
  };
  hours: number[];
  errors: Record<string, string>;
  bound: {
    id: string;
    owner: string;
    revision: string;
    action: string;
    deadline?: string;
    cron?: string;
    workflow_run_id: string;
  }[];
  profiles: Profile[];
  routes: string[];
  templates: Template[];
  as_of: string;
  writable: boolean;
  policy: string;
  scheduler: { available: boolean; at?: string; errors?: Record<string, string> };
  enabled: boolean;
  feishu: boolean;
  draft_profile?: string;
}
export interface Evidence {
  job: Job;
  run: Occurrence;
  result: Record<string, unknown> & {
    candidates?: Candidate[];
    owner_review?: { decision: string; reason: string };
    outputs?: {
      summary?: string;
      window?: string;
      insights?: { id: string; title: string; summary: string; suggested_action?: string }[];
    }[];
  };
}

export async function scheduleApi<T>(
  project: string,
  body?: object,
  occurrence = "",
  filters?: URLSearchParams,
  signal?: AbortSignal,
): Promise<T> {
  const url = "/api/projects/" + encodeURIComponent(project) + "/schedules";
  const response = await fetch(
    url + (occurrence ? "?occurrence=" + encodeURIComponent(occurrence) : filters ? "?" + filters : ""),
    {
      method: body ? "POST" : "GET",
      signal,
      body: body ? JSON.stringify(body) : undefined,
      headers: { ...webActionAuthHeaders(), ...(body ? { "Content-Type": "application/json" } : {}) },
      cache: "no-store",
    },
  );
  const data = await response.json();
  if (!response.ok) throw Error(data.reason || (typeof data.detail === "string" && data.detail) || response.statusText);
  if (!body && !occurrence && !filters?.has("follow_task") && !filters?.has("notices") && !Array.isArray(data.jobs)) throw Error("Automations unavailable");
  return data;
}

export const cadence = {
  daily: "0 9 * * *",
  weekdays: "0 9 * * 1-5",
  weekly: "0 17 * * 5",
};

export function draft(kind: Kind, timezone: string, template?: Template): Job {
  const report = kind === "report" ? template?.report : undefined;
  const cron = report === "daily-brief" ? cadence.daily : report === "weekly-review" ? cadence.weekly : undefined;
  return {
    name: template?.name || "",
    kind,
    mode: cron ? "cron" : "interval",
    interval: 60,
    cron: cron ?? cadence.weekdays,
    timezone,
    enabled: false,
    overlap: "latest",
    catchup: 1,
    retries: 0,
    notify: "none",
    notify_on: "attention",
    format: "summary",
    template: template?.id,
    version: template?.version,
    report,
    prompt: template?.prompt || "",
    session: "fresh",
    profile: undefined,
    agent: undefined,
    permission: kind === "workflow" ? "propose" : "read",
    assets: [],
    timeout: 300,
    max_tokens: 4096,
    strategy: template?.strategy || "scan",
    statuses: ["backlog", "ready", "todo"],
    preferred: true,
    limit: 1,
  };
}

/** Calendar boundaries in the viewer's local timezone, matching the displayed timestamps. */
export function executionWindow(day: string, now = new Date()) {
  if (!day || day === "custom") return {};
  const span = { today: 1, "7d": 7, "30d": 30 }[day];
  const start = span ? new Date(now) : new Date(day + "T00:00:00");
  start.setHours(0, 0, 0, 0);
  const end = new Date(start);
  end.setDate(end.getDate() + 1);
  if (span) start.setDate(start.getDate() - span + 1);
  return { since: start.toISOString(), until: end.toISOString() };
}

export const statusOf = (j: Job) =>
  j.error ? "invalid" : j.remaining_runs === 0 ? "exhausted" : j.mode === "manual" ? "manual" : j.enabled ? "enabled" : "paused";
export const matches = (q: string, ...parts: (string | undefined)[]) =>
  parts.join(" ").toLowerCase().includes(q.trim().toLowerCase());
export function when(iso?: string, timezone?: string) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
    timeZone: timezone,
    timeZoneName: timezone ? "longOffset" : undefined,
  });
}
export function scheduleRule(job: Job, zh: boolean) {
  if (job.mode === "manual") return zh ? "仅手动" : "Manual only";
  if (job.mode === "interval") return zh ? `每 ${job.interval} 分钟` : `Every ${job.interval} min`;
  const match = /^(\d+) (\d+) \* \* (\*|1-5|5)$/.exec(job.cron);
  if (!match) return job.cron;
  const day = match[3] === "5" ? (zh ? "每周五" : "Fridays") : match[3] === "*" ? (zh ? "每天" : "Daily") : zh ? "周一至周五" : "Mon–Fri";
  return day + " " + match[2].padStart(2, "0") + ":" + match[1].padStart(2, "0");
}

const labels: Record<string, [string, string]> = {
  backlog: ["Backlog", "待规划"],
  ready: ["Ready", "已就绪"],
  todo: ["To do", "待处理"],
  new: ["New", "新建"],
  assigned: ["Assigned", "已分配"],
  pending: ["Pending", "待定"],
  all: ["All tasks", "全部任务"],
  prompt: ["Agent tasks", "Agent 任务"],
  workflow: ["Workflow tasks", "Workflow 任务"],
  report: ["Report", "报告"],
  templates: ["Templates", "模板中心"],
  history: ["Executions", "执行记录"],
  "daily-brief": ["Daily brief", "项目日报"],
  "weekly-review": ["Weekly review", "每周复盘"],
  "project-monitor": ["Project monitor", "项目监控"],
  enabled: ["Enabled", "启用中"],
  paused: ["Paused", "已暂停"],
  invalid: ["Invalid", "配置异常"],
  manual: ["Manual", "手动"],
  timer: ["Scheduled", "定时"],
  completed: ["Completed", "已完成"],
  waiting: ["Waiting", "等待中"],
  needs_owner: ["Check receipt", "需核对"],
  failed: ["Failed", "失败"],
  retry: ["Retry pending", "等待重试"],
  running: ["Running", "运行中"],
  cancelled: ["Cancelled", "已取消"],
  claimed: ["Accepted · queued", "已受理 · 排队中"],
  submitted: ["Awaiting acceptance", "等待下游验收"],
  requested: ["Wake requested", "已请求接续"],
  sent: ["Wake delivered", "接续已送达"],
  notified: ["Notified", "已提醒"],
  stale: ["Binding changed", "原任务已变更"],
  sandbox_unsupported: ["Check the Codex sandbox and execution receipt.", "请核查 Codex 沙箱与执行回执。"],
  sandbox_preflight_failed: [
    "Codex could not start its read-only sandbox. No run was used. Check the host sandbox before retrying.",
    "Codex 只读沙箱无法启动，本次未扣减授权次数。请检查宿主机沙箱后重试。",
  ],
  "provider authorization expired": ["Agent authorization expired. Review and renew it.", "Agent 授权已过期，请复核并重新授权。"],
  expired: ["Expired", "已到期"],
  mixed: ["Mixed outcomes", "多项结果"],
  blocked: ["Blocked", "已阻塞"],
  rejected: ["Rejected", "已拒绝"],
  pending_receipt: ["Check prior receipt", "需核对之前的回执"],
  owner_closed_unknown: ["Closed by owner", "负责人已终止本次"],
  external_outcome_unknown: ["Outcome unknown", "外部结果未知"],
  proposal_changed: ["Proposal changed", "提案已变更"],
  authorization_changed: ["Authorization changed", "授权已变更"],
  candidate_changed: ["Candidate changed", "候选已变更"],
  delivered: ["Delivered", "已送达"],
  queued: ["Queued", "待投递"],
  sending: ["Sending", "投递中"],
  suppressed: ["Suppressed", "未推送"],
  none: ["None", "无"],
  matched: ["Matched", "匹配"],
  skipped: ["Skipped", "跳过"],
  dispatched: ["Dispatched", "已派发"],
  approved: ["Approved", "已批准"],
  check_dispatch: ["Check dispatch", "核对派发"],
  superseded: ["Superseded", "已失效"],
  proposal_evidence_unavailable: ["Proposal evidence unavailable", "提案依据不可用"],
  exhausted: ["Run limit reached", "次数已用完"],
  "task run budget exhausted": ["Run budget exhausted", "执行次数已用完"],
  dependencies: ["Dependencies", "依赖未满足"],
  active_or_bound: ["Already bound", "已有绑定"],
  approval_required: ["Approval needed", "等待批准"],
  missing_target: ["Target not found", "找不到目标"],
};
export function label(key: string, zh: boolean) {
  return labels[key]?.[zh ? 1 : 0] ?? key;
}
