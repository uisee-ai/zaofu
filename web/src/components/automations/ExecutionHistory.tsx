import { Activity, Bell, ChevronRight, CircleCheck, Coins, History, RotateCcw, Search, Timer } from "lucide-react";
import "./execution-history.css";
import { ReportHistory } from "./ReportHistory";
import { executionWindow, label, when, type Occurrence, type Overview } from "./scheduleModel";

const states = [
  "claimed", "approved", "dispatched", "running", "retry", "completed", "failed", "waiting",
  "needs_owner", "check_dispatch", "blocked", "rejected", "cancelled", "superseded", "mixed",
];

function duration(ms: number | null) {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return Math.round(ms) + " ms";
  return ms < 60000 ? (ms / 1000).toFixed(1) + " s" : Math.floor(ms / 60000) + " min " + Math.floor(ms / 1000) % 60 + " s";
}

function Metrics({ data, zh }: { data: Overview; zh: boolean }) {
  const tr = (cn: string, en: string) => zh ? cn : en;
  const s = data.execution_summary;
  if (!s) return null;
  const decided = s.completed + s.failed;
  const cards = [
    { icon: Activity, title: tr("执行次数", "Executions"), value: data.run_count.toLocaleString(),
      hint: tr("全部匹配记录", "All matching records") },
    { icon: CircleCheck, title: tr("成功率", "Success rate"),
      value: decided ? Math.round(s.completed * 1000 / decided) / 10 + "%" : "—",
      hint: tr(`完成 ${s.completed} · 失败 ${s.failed}`, `${s.completed} completed · ${s.failed} failed`) },
    { icon: Timer, title: tr("平均耗时", "Avg. duration"), value: duration(s.average_ms),
      hint: tr(`${s.timed} 次有起止时间`, `${s.timed} timed executions`) },
    { icon: Coins, title: tr("Token 用量", "Token usage"), value: s.tokens?.toLocaleString() ?? "—",
      hint: tr(`${s.metered} 次已上报`, `${s.metered} reported`) },
  ];
  return (
    <section className="sc-metrics" aria-label={tr("执行概览", "Execution overview")}>
      <div className="sc-measures">
        {cards.map(({ icon: Icon, title, value, hint }) => (
          <div key={title}>
            <i><Icon size={16} /></i>
            <span>{title}</span>
            <strong>{value}</strong>
            <small>{hint}</small>
          </div>
        ))}
      </div>
      <div className="sc-outcomes">
        <b>{tr("工作流", "Workflow")}</b>
        <span>{tr("待批提案", "Pending proposals")} <b>{s.pending_approvals}</b></span>
        <span>{tr("派发任务", "Tasks dispatched")} <b>{s.dispatched}</b></span>
        <span>{tr("完成但未派发", "Finished without dispatch")} <b>{s.no_dispatch}</b></span>
      </div>
    </section>
  );
}

type Props = {
  data: Overview;
  project: string;
  zh: boolean;
  write: boolean;
  pending: boolean;
  offline: boolean;
  search: string;
  status: string;
  day: string;
  jobId: string;
  query: (value: string) => void;
  select: (value: string) => void;
  setDay: (value: string) => void;
  setJobId: (value: string) => void;
  reset: () => void;
  details: (row: Occurrence) => void;
};

export function ExecutionHistory({
  data, project, zh, write, search, status, day, jobId, query, select, setDay, setJobId, reset, details, pending, offline,
}: Props) {
  const tr = (cn: string, en: string) => zh ? cn : en;
  const l = (key: string) => label(key, zh);
  const filters = !!(search || status || day || jobId);
  const custom = day.includes("-") || day === "custom";
  const message = day === "custom" ? tr("请先选择日期", "Choose a date to see results")
    : pending && offline ? tr("未能加载所选记录", "Could not load the selected records")
    : pending ? tr("正在筛选执行记录…", "Filtering executions…") : "";
  return (
    <>
      <div className="sc-tools sc-history-tools">
        <label>
          <Search size={15} />
          <input type="search" aria-label={tr("搜索执行记录", "Search executions")}
            placeholder={tr("任务名或追踪号", "Task or trace ID")} value={search} onChange={e => query(e.target.value)} />
        </label>
        <select aria-label={tr("时间范围", "Time range")} value={custom ? "custom" : day} onChange={e => setDay(e.target.value)}>
          <option value="">{tr("全部时间", "All time")}</option>
          <option value="today">{tr("今天", "Today")}</option>
          <option value="7d">{tr("最近 7 天", "Last 7 days")}</option>
          <option value="30d">{tr("最近 30 天", "Last 30 days")}</option>
          <option value="custom">{tr("指定日期", "Specific day")}</option>
        </select>
        {custom && <input type="date" value={day === "custom" ? "" : day} aria-label={tr("计划日期", "Date")}
          onChange={e => setDay(e.target.value || "custom")} />}
        <select aria-label={tr("筛选任务", "Filter by task")} value={jobId} onChange={e => setJobId(e.target.value)}>
          <option value="">{l("all")}</option>
          {data.jobs.map(j => <option key={j.id} value={j.id}>{j.name}</option>)}
          {jobId && !data.jobs.some(j => j.id === jobId) && <option value={jobId}>{jobId}</option>}
        </select>
        <select aria-label={tr("状态", "Status")} value={status} onChange={e => select(e.target.value)}>
          <option value="">{tr("全部状态", "All states")}</option>
          {states.map(s => <option key={s} value={s}>{l(s)}</option>)}
        </select>
        <button disabled={!filters} onClick={reset}><RotateCcw size={14} />{tr("重置", "Reset")}</button>
      </div>
      {message ? <div className="sc-empty" role="status">{message}</div> :
        <Results data={data} zh={zh} write={write} filters={filters} reset={reset} details={details} />}
      {!jobId && day !== "custom" &&
        <ReportHistory project={project} zh={zh} search={search} window={executionWindow(day)} status={status} />}
    </>
  );
}

function Results({ data, zh, write, filters, reset, details }: Pick<Props, "data" | "zh" | "write" | "reset" | "details"> & { filters: boolean }) {
  const tr = (cn: string, en: string) => zh ? cn : en;
  const l = (key: string) => label(key, zh);
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return (
    <>
      <Metrics data={data} zh={zh} />
      <div className="sc-list">
        <div className="sc-list-heading">
          <h3>{l("history")} <span>{data.run_count.toLocaleString()}</span></h3>
          <small>{data.run_count > data.runs.length &&
            tr(`仅显示最新 ${data.runs.length} 条 · `, `Latest ${data.runs.length} shown · `)}{tz}</small>
        </div>
        {!!data.runs.length && <div className="sc-columns sc-run-columns">
          <span>{tr("任务与追踪号", "Task and trace")}</span><span>{tr("计划时间", "Scheduled time")}</span>
          <span>{tr("执行状态", "Status")}</span><span>{tr("耗时 / Token", "Duration / tokens")}</span>
          <span>{tr("通知", "Delivery")}</span>
        </div>}
        {data.runs.map(r => (
          <button className="sc-row sc-run" disabled={!write} key={r.occurrence} onClick={() => details(r)}>
            <span>
              <strong>{r.name}</strong> <small title={r.trace_id}>v{r.revision} · {r.trace_id.slice(0, 14)}</small>
            </span>
            <span>{when(r.scheduled_at)}<small>{l(r.trigger)} · {l(r.kind)}</small></span>
            <span>
              <span className="sc-badge" data-status={r.status}>{l(r.status)}</span>
              {r.downstream && <small>{tr("下游", "Downstream")} · {l(r.downstream)}</small>}
              {!!r.proposed && <small>{l("approval_required")} · {r.proposed}</small>}
              {r.dispatched != null && <small>{l("dispatched")} · {r.dispatched}</small>}
              {r.reason && <small>{l(r.reason)}</small>}
            </span>
            <span className="sc-runtime">
              {duration(r.started_at && r.finished_at ? Date.parse(r.finished_at) - Date.parse(r.started_at) : null)}
              <small>{r.usage?.total_tokens?.toLocaleString() ?? "—"} tokens</small>
            </span>
            <span className="sc-delivery">{r.delivery ? <><Bell size={13} /> {l(r.delivery)}</> : "—"}</span>
            <ChevronRight size={16} />
          </button>
        ))}
        {!data.runs.length && <div className="sc-empty">
          <History size={24} />
          <strong>{filters ? tr("没有符合条件的执行记录", "No matching executions") : tr("还没有执行记录", "No executions yet")}</strong>
          {filters ? <button onClick={reset}>{tr("清空筛选", "Clear filters")}</button>
            : <small>{tr("手动和定时触发的结果会显示在这里。", "Manual and scheduled runs will appear here.")}</small>}
        </div>}
      </div>
    </>
  );
}
