import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  ArrowUpRight,
  Bell,
  CalendarClock,
  Check,
  ChevronRight,
  CircleAlert,
  Clock3,
  FileText,
  History,
  Network,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { ScheduleEditor } from "./ScheduleEditor";
import { FollowList } from "./ScheduleFollow";
import { EvidenceView } from "./ScheduleEvidence";
import {
  draft,
  label,
  matches,
  scheduleApi,
  scheduleRule,
  statusOf,
  when,
  type Evidence,
  type Job,
  type Occurrence,
  type Overview,
  type Template,
} from "./scheduleModel";
import "./schedules.css";

type Dialog =
  | { kind: "edit"; job: Job }
  | { kind: "evidence"; detail: Evidence }
  | { kind: "pause" | "resume" | "delete" | "run"; job: Job; next?: string }
  | { kind: "agent" };
const tabs = ["all", "prompt", "workflow", "report", "templates", "history", "reports"];
const icons = { prompt: Sparkles, report: FileText, workflow: Network };
const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

function Drawer({ name, close, children }: { name: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className="sc sc-drawer"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      aria-label={name}
    >
      <header>
        <h2>{name}</h2>
        <button aria-label="Close" onClick={close}>
          <X size={18} />
        </button>
      </header>
      {children}
    </dialog>
  );
}

export default function ScheduleCenter({
  project,
  children,
  actionReady,
}: {
  project: string;
  children: (schedule?: (id: string) => void) => ReactNode;
  actionReady: boolean;
}) {
  const zh = useUiPreferences().language === "zh-CN";
  const tr = (cn: string, en: string) => (zh ? cn : en);
  const l = (key: string) => label(key, zh);
  const focus = new URLSearchParams(window.location.search).get("occurrence") ?? "";
  const [tab, setTab] = useState(focus ? "history" : "all");
  const [search, query] = useState(focus);
  const [filter, select] = useState("");
  const [day, setDay] = useState("");
  const [data, set] = useState<Overview>();
  const [busy, wait] = useState(false);
  const [offline, stale] = useState("");
  const [msg, note] = useState("");
  const [dialog, open] = useState<Dialog>();
  const [problem, fail] = useState("");
  const [description, describe] = useState("");
  const last = useRef(0);
  const retry = useRef("");
  const refresh = useCallback(async () => {
    const seq = ++last.current;
    try {
      const filters = new URLSearchParams();
      if (tab === "history") {
        if (search) filters.set("q", search.trim());
        if (filter) filters.set("status", filter);
        if (day) {
          const start = new Date(day + "T00:00:00");
          filters.set("since", start.toISOString());
          start.setDate(start.getDate() + 1);
          filters.set("until", start.toISOString());
        }
      }
      const value = await scheduleApi<Overview>(project, undefined, "", filters);
      if (seq === last.current) {
        set(value);
        stale("");
        if (!value.writable) open(undefined);
      }
    } catch (e) {
      if (seq === last.current) stale(String(e));
    }
  }, [project, tab, day, filter, search]);
  const pendingRun = data?.runs.some(r => ["claimed", "running", "retry"].includes(r.status));
  useEffect(() => {
    const soon = window.setTimeout(() => void refresh(), tab === "history" ? 200 : 0);
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, pendingRun ? 2500 : 15000);
    return () => {
      window.clearTimeout(soon);
      window.clearInterval(timer);
      last.current++;
    };
  }, [refresh, actionReady, tab, pendingRun]);
  function go(t: string, q = "") {
    setTab(t);
    select("");
    query(q);
    setDay("");
  }
  function show(d?: Dialog) {
    open(d);
    fail("");
    note("");
    retry.current = "";
  }
  function edit(job: Job) {
    show({ kind: "edit", job });
  }
  const write = Boolean(data?.writable && !offline && !busy);
  const policy = useRef("");
  useEffect(() => {
    if (!dialog) policy.current = data?.policy || "";
  }, [dialog, data]);
  async function perform(fn: () => Promise<void>) {
    if (busy) return;
    wait(true);
    fail("");
    note("");
    try {
      await fn();
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  const send = <T,>(operation: string, fields: object) =>
    scheduleApi<T>(project, { operation, ...fields, policy: policy.current });
  async function apply(op: string, j: Job, run = false) {
    await perform(async () => {
      const ref = { id: j.id, revision: j.revision };
      if (op === "save") {
        const saved = await send<{ job: Job }>(op, { ...ref, job: j });
        j = saved.job;
        go("all");
        if (run) open({ kind: "run", job: j });
      } else if (op !== "run") await send(op, ref);
      if (run || op === "run") {
        retry.current ||= Date.now() + "-" + Math.random().toString(36).slice(2);
        const result = await send<{ run: Occurrence }>("run", { id: j.id, revision: j.revision, request_id: retry.current });
        if (result.run) go("history", result.run.occurrence);
      }
      show();
      note((run || op === "run" ? tr("操作已记录 · 已受理，请查看执行记录", "Action recorded · Accepted for processing") : tr("操作已记录", "Action recorded")) + " · " + j.name);
    });
    await refresh();
  }
  function details(r: Occurrence) {
    void perform(async () => {
      const detail = await scheduleApi<Evidence>(project, undefined, r.occurrence);
      show({ kind: "evidence", detail });
    });
  }
  async function ask(j: Job, op: "pause" | "resume" | "run" | "delete") {
    if (op === "resume") {
      await perform(async () => {
        const r = await send<{ next: string[] }>("preview", { job: { ...j, enabled: true } });
        show({ kind: op, job: j, next: r.next[0] });
      });
    } else show({ kind: op, job: j });
  }
  const title = tr("定时任务", "Schedules");
  const error = (reason: string) => (
    <div className="sc-alert" role="alert">
      <CircleAlert size={16} />
      {reason}
    </div>
  );
  const reload = (
    <button title={tr("重新读取", "Reload")} aria-label={tr("重新读取", "Reload")} onClick={() => void refresh()}>
      <RefreshCw size={15} />
    </button>
  );
  if (!data)
    return (
      <>
        <div className="sc">
          {offline ? (
            <>
              {error(offline)}
              {reload}
            </>
          ) : (
            <progress aria-label={title} />
          )}
        </div>
        {offline && children()}
      </>
    );
  const active = data.jobs.filter((j) => statusOf(j) === "enabled");
  const warming = active.some((j) => j.effective_at && Date.parse(data.as_of) - Date.parse(j.effective_at) < 15000);
  const health = data.scheduler;
  const attention = data.jobs.filter(
    (j) => j.error || ["failed", "waiting", "needs_owner"].includes(data.runs.find((r) => r.id === j.id)?.status || ""),
  );
  const visible = data.jobs.filter(
    (j) =>
      (tab === "all" || j.kind === tab) && (!filter || statusOf(j) === filter) && matches(search, j.name, j.id, j.owner),
  );
  const runs = data.runs.filter(
    (r) =>
      (!filter || r.status === filter) &&
      matches(search, r.name, r.trace_id, r.occurrence, r.id, r.receipt_id) &&
      (!day || new Date(r.scheduled_at).toLocaleDateString("sv-SE") === day),
  );
  const total = data.hours.reduce((a, b) => a + b, 0);
  const badge = (s: string) => (
    <span className="sc-badge" data-status={s}>
      {l(s)}
    </span>
  );
  const empty = (
    <div className="sc-empty">
      <CalendarClock size={31} />
      <strong>
        {search || filter || day ? tr("没有匹配结果", "No matches") : tr("还没有定时任务", "No schedules yet")}
      </strong>
      {!search && !filter && !day && (
        <>
          <small>
            {tr(
              "已有报告保持手动运行。可从模板选择报告，再设置周期。",
              "Your reports remain manual. Choose a template to schedule one.",
            )}
          </small>
          <button onClick={() => go("templates")}>
            {tr("浏览模板", "Browse templates")}
            <ChevronRight size={14} />
          </button>
        </>
      )}
    </div>
  );
  const history = tab === "history";
  const buttons: Record<string, string> = {
    edit: tr("配置任务", "Configure schedule"),
    delete: tr("删除任务", "Delete schedule"),
    pause: tr("暂停任务", "Pause schedule"),
    resume: tr("恢复任务", "Resume schedule"),
    run: tr("立即执行", "Run now"),
    evidence: tr("执行详情", "Execution details"),
    agent: tr("Main Agent 起草", "Draft with Main Agent"),
  };
  function fromTemplate(t: Template) {
    const original = data!.jobs.find((j) => j.template === t.id && j.kind === t.kind);
    const j = draft(t.kind, zone(), t);
    j.name ||= l(t.id);
    if (original && original.version !== t.version) {
      show({
        kind: "edit",
        job: {
          ...original,
          version: t.version,
          prompt: t.prompt,
          report: t.report,
          strategy: t.strategy,
          enabled: false,
          profile: "",
          assets: [],
          notify: "none",
          session: "fresh",
          permission: t.kind === "workflow" ? "propose" : "read",
        },
      });
    } else edit(j);
  }
  return (
    <>
      <div className="sc sc-center">
        <header>
          <div>
            <h2>{title}</h2>
            <small>
              {tr("按项目配置触发规则，追踪每次执行和投递。", "Manage triggers, executions and delivery for this project.")}
            </small>
          </div>
          <div className="sc-actions">
            {reload}
            <button
              disabled={!write}
              onClick={() => {
                describe("");
                show({ kind: "agent" });
              }}
            >
              <Sparkles size={15} />
              {tr("智能起草", "Draft")}
            </button>
            <button className="sc-main" disabled={!write || !data.enabled} onClick={() => edit(draft("report", zone()))}>
              <Plus size={16} />
              {tr("新建任务", "New schedule")}
            </button>
          </div>
        </header>
        {offline && error(offline + " · " + when(data.as_of))}
        {!data.writable && (
          <div className="sc-notice">
            {tr("只读模式。配置和原始证据需要操作权限。", "Read only. Changes and full evidence require operator access.")}
          </div>
        )}
        {!data.enabled && error(tr("项目策略已停用调度", "Disabled by project policy"))}
        {Object.entries({ ...data.errors, ...health.errors }).map(([k, v]) => (
          <div key={k}>{error(k + " · " + v)}</div>
        ))}
        {msg && (
          <div role="status" className="sc-notice">
            <Check size={15} />
            {msg}
          </div>
        )}
        {!dialog && problem && error(problem)}
        <div className="sc-stats">
          {[
            [l("all"), data.jobs.length, CalendarClock],
            [l("enabled"), active.length, Clock3],
            [tr("需关注", "Attention"), attention.length, CircleAlert],
          ].map(([name, n, Icon]) => {
            const Glyph = Icon as typeof Clock3;
            return (
              <div key={String(name)}>
                <small>
                  <Glyph size={15} />
                  {String(name)}
                </small>
                <strong>{String(n)}</strong>
              </div>
            );
          })}
          <div className="sc-chart">
            <small>
              {tr("未来 24 小时", "Next 24 hours")} · {total}
            </small>
            <div>
              {data.hours.map((n, i) => (
                <i
                  key={i}
                  data-empty={!n}
                  style={{ height: Math.max(8, (100 * n) / Math.max(...data.hours, 1)) + "%" }}
                  title={when(new Date(Date.parse(data.as_of) + 3600000 * i).toISOString()) + " · " + n}
                />
              ))}
            </div>
          </div>
        </div>
        <div className="sc-health">
          <i data-live={health.available} />
          {health.available
            ? tr("调度在线", "Timer online")
            : warming
              ? tr("正在确认调度服务", "Checking timer")
              : data.jobs.length
                ? tr("尚未观测到调度服务", "Timer not observed")
                : tr("等待首次配置", "Awaiting setup")}
          <span>{health.at ? when(health.at) : ""}</span>
          <span>{tr("执行时间以任务时区为准", "Times follow each schedule’s timezone")}</span>
        </div>
        {!health.available &&
          !warming &&
          !!active.length &&
          error(
            tr(
              "时间为估算，可能漏跑。请项目负责人检查 Dashboard 或 zf workflow schedule --serve。",
              "Times are estimates. The owner should check Dashboard or zf workflow schedule --serve.",
            ),
          )}
        <nav>
          {tabs.map((t) => (
            <button key={t} aria-pressed={t === tab} onClick={() => go(t)}>
              {l(t)}
            </button>
          ))}
        </nav>
        {tab === "all" && !!data.follows?.length && (
          <details open className="sc-handoff">
            <summary>{tr("原任务跟进", "Task follow-ups")} · {data.follows.length}</summary>
            <FollowList rows={data.follows} project={project} zh={zh} disabled={!write}
              cancel={f => void perform(async () => {
                await send("unfollow", { id: f.id, binding: f.binding });
                await refresh();
              })} />
          </details>
        )}
        {tab === "templates" ? (
          <div className="sc-cards">
            {data.templates.map((t) => {
              const Icon = icons[t.kind];
              const current = data.jobs.find((j) => j.template === t.id);
              return (
                <article key={t.id + t.version}>
                  <Icon size={21} />
                  <h3>{t.name || l(t.id)}</h3>
                  <small>
                    {l(t.kind)} · v{t.version} {current && " · " + tr("当前", "Current") + " v" + current.version}
                  </small>
                  <p>
                    {t.prompt ||
                      tr(
                        "使用项目现有统计口径，单独选择周期和权限。",
                        "Use project metrics. Select your own timing and permissions.",
                      )}
                  </p>
                  <button disabled={!write} onClick={() => fromTemplate(t)}>
                    {current && current.version !== t.version
                      ? tr("比较升级", "Compare update")
                      : tr("使用模板", "Use template")}
                    <ArrowUpRight size={14} />
                  </button>
                </article>
              );
            })}
          </div>
        ) : tab === "reports" ? null : (
          <>
            <div className="sc-tools">
              <label>
                <Search size={15} />
                <input
                  type="search"
                  placeholder={history ? tr("任务名或追踪号", "Task or trace ID") : tr("搜索任务", "Search schedules")}
                  value={search}
                  onChange={(e) => query(e.target.value)}
                />
              </label>
              {history && (
                <input
                  type="date"
                  value={day}
                  aria-label={tr("计划日期", "Date")}
                  onChange={(e) => setDay(e.target.value)}
                />
              )}
              <select aria-label={tr("状态", "Status")} value={filter} onChange={(e) => select(e.target.value)}>
                <option value="">{tr("全部状态", "All states")}</option>
                {(history
                  ? ["claimed", "running", "retry", "completed", "failed", "waiting", "needs_owner", "cancelled"]
                  : ["enabled", "paused", "manual", "invalid"]
                ).map((s) => (
                  <option key={s} value={s}>
                    {l(s)}
                  </option>
                ))}
              </select>
            </div>
            {history ? (
              <>
                <div className="sc-list">
                  {runs.length ? (
                    runs.map((r) => (
                      <button className="sc-row sc-run" disabled={!write} key={r.occurrence} onClick={() => details(r)}>
                        <span>
                          <strong>
                            {r.name} · v{r.revision}
                          </strong>
                          <small>
                            {l(r.trigger)} · {r.trace_id.slice(0, 14)}
                          </small>
                        </span>
                        <span>
                          {when(r.scheduled_at)}
                          <small>{l(r.kind)}</small>
                        </span>
                        <span>
                          {badge(r.status)}
                          {r.downstream && <small>{tr("下游", "Downstream")} · {l(r.downstream)}</small>}
                          {!!r.proposed && <small>{l("approval_required")} · {r.proposed}</small>}
                          {r.reason && <small>{l(r.reason)}</small>}
                        </span>
                        <span>
                          {r.delivery ? (
                            <>
                              <Bell size={13} /> {l(r.delivery)}
                            </>
                          ) : (
                            "—"
                          )}
                        </span>
                        <ChevronRight size={16} />
                      </button>
                    ))
                  ) : (
                    <div className="sc-empty">
                      <History size={23} />
                      {tr("没有符合条件的执行记录", "No matching executions")}
                    </div>
                  )}
                </div>
                <small>
                  {runs.length} / {data.run_count} · {zone()}
                </small>
              </>
            ) : (
              <>
                <div className="sc-list">
                  {!!visible.length && (
                    <div className="sc-columns">
                      <span>{tr("任务与负责人", "Task and owner")}</span>
                      <span>{tr("周期与时区", "Timing")}</span>
                      <span>{tr("下次触发", "Next trigger")}</span>
                      <span>{tr("状态", "State")}</span>
                      <span>{tr("操作", "Actions")}</span>
                    </div>
                  )}
                  {visible.length
                    ? visible.map((j) => {
                        const Icon = icons[j.kind];
                        const lastRun = data.runs.find((r) => r.id === j.id);
                        const next = j.next?.[0];
                        return (
                          <div className="sc-row" key={j.id}>
                            <div className="sc-id">
                              <i data-kind={j.kind}>
                                <Icon size={18} />
                              </i>
                              <div>
                                <strong>{j.name}</strong>
                                <small>
                                  {l(j.kind)} · {j.owner} · v{j.revision}
                                </small>
                              </div>
                            </div>
                            <div>
                              {scheduleRule(j, zh)}
                              <small>{j.timezone}</small>
                            </div>
                            <div>
                              {next ? when(next, j.timezone) : "—"}
                              <small className={j.error ? "" : "sc-mobile-label"}>
                                {j.error || tr("下次触发", "Next trigger")}
                              </small>
                            </div>
                            <div>
                              {badge(statusOf(j))}
                              {lastRun && (
                                <small>
                                  {tr("上次", "Last")} · {l(lastRun.status)}
                                  {lastRun.downstream && " · " + l(lastRun.downstream)}
                                </small>
                              )}
                            </div>
                            <div className="sc-actions">
                              {j.mode !== "manual" && (
                                <button
                                  role="switch"
                                  aria-checked={j.enabled}
                                  aria-label={j.enabled ? buttons.pause : buttons.resume}
                                  className="sc-switch"
                                  disabled={!write || (!j.enabled && !!j.error)}
                                  onClick={() => void ask(j, j.enabled ? "pause" : "resume")}
                                >
                                  <i />
                                </button>
                              )}
                              <button
                                title={buttons.run}
                                disabled={!write || !!j.error || statusOf(j) === "paused"}
                                onClick={() => void ask(j, "run")}
                              >
                                <Play size={15} />
                              </button>
                              <button title={buttons.edit} disabled={!write} onClick={() => edit(j)}>
                                <Pencil size={15} />
                              </button>
                              <button title={l("history")} onClick={() => go("history", j.id)}>
                                <History size={16} />
                              </button>
                              <button title={buttons.delete} disabled={!write} onClick={() => void ask(j, "delete")}>
                                <Trash2 size={15} />
                              </button>
                            </div>
                          </div>
                        );
                      })
                    : empty}
                </div>
                {!!data.bound.length && tab === "all" && (
                  <details>
                    <summary>
                      {tr("工作流绑定计划", "Workflow-bound schedules")} · {data.bound.length}
                    </summary>
                    {data.bound.map((b) => (
                      <p key={b.id}>
                        {b.id} · {b.owner} · {b.action} · {b.cron || b.deadline} · {b.workflow_run_id}
                      </p>
                    ))}
                  </details>
                )}
              </>
            )}
          </>
        )}
      </div>
      {(tab === "reports" || (tab === "all" && !data.jobs.length)) &&
        children(write ? (id) => edit({ ...draft("report", zone()), name: l(id), report: id }) : undefined)}
      {dialog && (
        <Drawer
          name={buttons[dialog.kind]}
          close={() => {
            if (!busy) show();
          }}
        >
          {problem && error(problem)}
          {dialog.kind === "edit" ? (
            <ScheduleEditor
              original={dialog.job}
              data={data}
              project={project}
              zh={zh}
              busy={!write}
              save={(j, run) => void apply("save", j, run)}
            />
          ) : dialog.kind === "evidence" ? (
            <EvidenceView
              detail={dialog.detail}
              project={project}
              zh={zh}
              busy={!write}
              act={(op, fields) =>
                void perform(async () => {
                  const result = await send<{ run?: Occurrence }>(op, { occurrence: dialog.detail.run.occurrence, ...fields });
                  show();
                  if (op === "approve" && result.run) {
                    go("history", result.run.occurrence);
                    note(tr("批准已登记，等待派发", "Approval recorded. Awaiting dispatch"));
                  }
                  await refresh();
                })
              }
            />
          ) : dialog.kind === "agent" ? (
            <div className="sc-editor">
              <p>
                {tr(
                  "描述目标和周期。Main Agent 仅生成待审草案，使用项目指定的执行身份。",
                  "Describe the goal and timing. Main Agent drafts a proposal using the project profile.",
                )}
              </p>
              {data.draft_profile ? (
                <small>
                  {tr("使用模型额度", "Uses model budget")} · {data.draft_profile}
                </small>
              ) : (
                error(
                  tr(
                    "尚未授权起草身份。请由负责人配置 workflow.schedule_policy.draft_profile。",
                    "Ask the owner to configure workflow.schedule_policy.draft_profile.",
                  ),
                )
              )}
              <textarea
                value={description}
                rows={6}
                disabled={!data.draft_profile}
                maxLength={2000}
                onChange={(e) => describe(e.target.value)}
              />
              <button
                className="sc-main"
                disabled={!write || !description.trim() || !data.draft_profile}
                onClick={() =>
                  void perform(async () => {
                    const r = await send<{ job: Job }>("draft", { description });
                    edit(r.job);
                  })
                }
              >
                {tr("生成草案", "Generate draft")}
              </button>
            </div>
          ) : (
            <div className="sc-editor">
              <h3>
                {dialog.job.name} · v{dialog.job.revision}
              </h3>
              <p>
                {dialog.kind === "delete"
                  ? tr(
                      "停止后续触发，保留历史与在途结果。删除后无法恢复此计划。",
                      "Stop future triggers. Keep execution history and in-flight results. Deletion is permanent.",
                    )
                  : dialog.kind === "pause"
                    ? tr("暂停后阻止新触发，保留在途执行。", "Pausing prevents new triggers. In-flight work continues.")
                    : dialog.kind === "resume"
                      ? tr("从当前时间恢复，不补跑暂停时段。首次预计 ", "Resume without backfill. First expected ") +
                        when(dialog.next, dialog.job.timezone) +
                        " · " +
                        dialog.job.timezone
                      : tr(
                          "本次执行不改变后续触发时间。提示词任务会占用模型预算。",
                          "This run keeps future times unchanged. A prompt uses model budget.",
                        )}
              </p>
              <button className="sc-main" disabled={!write} onClick={() => void apply(dialog.kind, dialog.job)}>
                {buttons[dialog.kind]}
              </button>
            </div>
          )}
        </Drawer>
      )}
    </>
  );
}
