import { useEffect, useState, type ReactNode } from "react";
import { GrantConfirmation, ScheduleGrant } from "./ScheduleGrant";
import { AlertCircle, CalendarClock, Check, ChevronRight, Play, ShieldCheck } from "lucide-react";
import {
  cadence,
  draft,
  label,
  scheduleApi,
  scheduleRule,
  when,
  type Candidate,
  type Job,
  type Kind,
  type Overview,
  type Preview,
} from "./scheduleModel";

export function Candidates({ rows, zh }: { rows: Candidate[]; zh: boolean }) {
  return (
    <div className="sc-candidates">
      {rows.length ? (
        rows.map((c, i) => (
          <div key={i}>
            <strong>{c.title || c.task_id}</strong> · {label(c.status, zh)}
            <small>
              {[c.task_id, c.route, label(c.reason || "", zh), c.run_id, c.downstream].filter(Boolean).join(" · ")}
            </small>
          </div>
        ))
      ) : (
        <small>{zh ? "暂无候选需求" : "No candidates"}</small>
      )}
    </div>
  );
}

function Field({ name, children }: { name: string; children: ReactNode }) {
  return (
    <label className="sc-field">
      <span>{name}</span>
      {children}
    </label>
  );
}
export function ScheduleEditor({
  original,
  data,
  project,
  zh,
  save,
  busy,
}: {
  original: Job;
  data: Overview;
  project: string;
  zh: boolean;
  busy: boolean;
  save: (job: Job, run: boolean, authorization?: string) => void;
}) {
  const [job, set] = useState(original);
  const [preview, show] = useState<Preview>();
  const [error, fail] = useState("");
  const [review, confirm] = useState(false);
  const [authorized, authorize] = useState(false);
  const requiresGrant = job.kind === "prompt" && data.task_grants && (!job.agent || !authorized || !preview?.agent_digest);
  const tr = (cn: string, en: string) => (zh ? cn : en);
  const change = (part: Partial<Job>) => {
    show(undefined);
    fail("");
    confirm(false);
    authorize(false);
    set({ ...job, ...part });
  };
  const profile = data.profiles.find((p) => p.id === job.profile);
  const sessionHelp = job.session === "fixed"
    ? tr("沿用本版本上一次的会话。原会话不可用时，本次执行进入等待。", "Continue the previous session for this revision. An unavailable session needs review.")
    : job.session === "checkpoint"
      ? tr("首次新建会话，后续使用本版本最近一次已验收的输出。缺少检查点时等待验收。", "Start fresh, then use the most recent accepted output for this revision. Without one, the task waits.")
      : tr("每次从空白会话开始，适合独立巡检或定期汇总。", "Start fresh for each independent check or summary.");
  const baseline = data.jobs.find((j) => j.id === original.id) ?? original;
  const changes = Object.keys(preview?.job || {}).filter(
    (k) => JSON.stringify(baseline[k as keyof Job]) !== JSON.stringify(preview?.job[k as keyof Job]),
  );
  useEffect(() => {
    if (review) document.querySelector(".sc-review")?.scrollIntoView({ block: "end" });
  }, [review]);
  useEffect(() => {
    let live = true;
    if (!job.name.trim()) return;
    const timer = window.setTimeout(() => {
      void scheduleApi<Preview>(project, { operation: "preview", job })
        .then((r) => {
          if (live) show(r);
        })
        .catch((e) => {
          if (live) fail(e.message);
        });
    }, 320);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [job, project]);
  function select(key: keyof Job, name: string, values: string[][]) {
    return (
      <Field name={name}>
        <select name={key} value={String(job[key] ?? "")} onChange={(e) => change({ [key]: e.target.value })}>
          {values.map(([v, title]) => (
            <option key={v} value={v}>
              {title || label(v, zh)}
            </option>
          ))}
        </select>
      </Field>
    );
  }
  function number(key: keyof Job, name: string, min: number, max: number) {
    return (
      <Field name={name}>
        <input
          type="number"
          name={key}
          min={min}
          max={max}
          value={Number(job[key] ?? min)}
          onChange={(e) => change({ [key]: Number(e.target.value) })}
        />
      </Field>
    );
  }
  return (
    <form
      className="sc-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (preview) confirm(true);
      }}
    >
      <div className="sc-editor">
        <section>
          {job.kind === "report" ? (
            <h3>{label(job.report || "report", zh)}</h3>
          ) : (
            <div className="sc-segments">
              {(["prompt", "workflow"] as Kind[]).map((kind) => (
                <button
                  type="button"
                  key={kind}
                  aria-pressed={job.kind === kind}
                  disabled={Boolean(original.id)}
                  onClick={() => {
                    if (job.kind !== kind) change({ ...draft(kind, job.timezone), name: job.name });
                  }}
                >
                  {label(kind, zh)}
                </button>
              ))}
            </div>
          )}
          <Field name={tr("任务名称", "Name")}>
            <input
              name="name"
              required
              maxLength={80}
              value={job.name}
              placeholder={tr("例如，工作日检查待办", "e.g. Weekday backlog check")}
              onChange={(e) => change({ name: e.target.value })}
            />
          </Field>
          {job.kind === "prompt" && (
            <>
              {data.task_grants ? (
                <ScheduleGrant job={job} project={project} zh={zh} change={change} />
              ) : (
              <Field name={tr("执行身份 · 项目只读", "Identity · project read only")}>
                <select
                  name="profile"
                  required
                  value={job.profile || ""}
                  onChange={(e) => {
                    const p = data.profiles.find((v) => v.id === e.target.value);
                    change({
                      profile: p?.id,
                      agent: undefined,
                      assets: [],
                      timeout: p?.timeout,
                      max_tokens: p?.max_tokens,
                      permission: "read",
                    });
                  }}
                >
                  <option value="">{tr("选择已授权身份", "Choose an authorized profile")}</option>
                  {data.profiles.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.id} · {p.provider} / {p.model} · {p.effort}
                    </option>
                  ))}
                </select>
              </Field>
              )}
              {!data.task_grants && !data.profiles.length && (
                <div className="sc-alert">
                  {tr(
                    "项目尚未授权执行器。请由项目负责人配置 zf.yaml 的 workflow.schedule_policy.profiles。",
                    "No authorized provider. Ask the owner to configure workflow.schedule_policy.profiles in zf.yaml.",
                  )}
                </div>
              )}
              {profile && (
                <small>
                  {project} · {tr("每个修订上限", "Runs per revision")} {profile.max_runs} · {tr("到期", "Expires")}{" "}
                  {when(profile.expires_at)}
                </small>
              )}
              {profile?.cost_limit && (
                <small>
                  {tr("本修订预算", "Credits per revision")} {profile.cost_limit} · {tr("每次预留", "Reserved per attempt")}{" "}
                  {profile.cost_per_run}
                </small>
              )}
              <Field name={tr("提示词", "Prompt")}>
                <textarea
                  name="prompt"
                  required
                  maxLength={6000}
                  rows={4}
                  placeholder={tr("说明检查范围、预期结果和需要提醒的情况。", "Describe what to check, the expected output and when to notify you.")}
                  value={job.prompt || ""}
                  onChange={(e) => change({ prompt: e.target.value })}
                />
              </Field>
              {profile?.assets.map((a) => (
                <label className="sc-check" key={a}>
                  <input
                    type="checkbox"
                    checked={job.assets?.includes(a) || false}
                    onChange={(e) =>
                      change({ assets: e.target.checked ? [...(job.assets || []), a] : job.assets?.filter((v) => v !== a) })
                    }
                  />
                  {a}
                </label>
              ))}
              <div className="sc-pair">
                {select("permission", tr("授权", "Authority"), [
                  ["read", tr("仅读取", "Read only")],
                  ["propose", tr("仅提案", "Proposals only")],
                ])}
                {select("session", tr("会话", "Session"), [
                  ["fresh", tr("每次新建", "Fresh")],
                  ["fixed", tr("固定会话", "Fixed")],
                  ["checkpoint", tr("已验收检查点", "Accepted checkpoint")],
                ])}
              </div>
              <small className="sc-session-help">{sessionHelp}</small>
              <div className="sc-pair">
                {number("timeout", tr("超时（秒）", "Timeout (s)"), 1, profile?.timeout || 14400)}
                {number(
                  "max_tokens",
                  tr("输出验收上限（Token）", "Output acceptance limit"),
                  1,
                  profile?.max_tokens || 131072,
                )}
              </div>
              <small>
                {tr(
                  "按版本留存输入和输出。修改授权会开启新版本，输出上限不限制实际费用。",
                  "Inputs and outputs are retained per revision. Identity changes start fresh. Usage is provider-reported. Output checks do not cap billing.",
                )}
              </small>
            </>
          )}
          {job.kind === "workflow" && (
            <>
              {select("strategy", tr("触发策略", "Strategy"), [
                ["scan", tr("扫描候选", "Scan candidates")],
                ["direct", tr("指定任务", "Direct task")],
              ])}
              {job.strategy === "direct" && (
                <Field name={tr("任务 ID 或键", "ID or key")}>
                  <input
                    name="target"
                    required
                    value={job.target || ""}
                    onChange={(e) => change({ target: e.target.value })}
                  />
                </Field>
              )}
              {select("route", tr("默认流程", "Default route"), [
                ["", tr("选择流程", "Choose a route")],
                ...data.routes.map((v) => [v, v]),
              ])}
              {!data.routes.length && (
                <small>
                  {tr("没有可用的工作流，请核对项目配置。", "No workflow available. Check project configuration.")}
                </small>
              )}
              <label className="sc-check">
                <input type="checkbox" checked={job.preferred} onChange={(e) => change({ preferred: e.target.checked })} />
                {tr("优先使用已绑定流程", "Prefer bound route")}
              </label>
              <div className="sc-pair">
                <Field name={tr("来源（留空为全部）", "Source (blank for all)")}>
                  <input name="source" value={job.source || ""} onChange={(e) => change({ source: e.target.value })} />
                </Field>
                {number("limit", tr("单次派发上限", "Dispatch limit"), 1, 10)}
              </div>
              <div className="sc-tags" role="group" aria-label={tr("任务状态", "Task states")}>
                {["backlog", "ready", "todo", "new", "assigned", "pending", "blocked"].map((s) => (
                  <label className="sc-check" key={s}>
                    <input
                      type="checkbox"
                      checked={job.statuses?.includes(s) || false}
                      onChange={(e) =>
                        change({
                          statuses: e.target.checked ? [...(job.statuses || []), s] : job.statuses?.filter((v) => v !== s),
                        })
                      }
                    />
                    {label(s, zh)}
                  </label>
                ))}
              </div>
              {select("permission", tr("授权范围", "Authority"), [
                ["propose", tr("仅提案", "Proposals only")],
                ["approved", tr("仅派发已授权的精确提案", "Dispatch explicitly approved proposals")],
              ])}
              {preview?.candidates && (
                <div>
                  <h3>{tr("候选任务", "Candidates")} · {preview.candidates.length}</h3>
                  <Candidates rows={preview.candidates} zh={zh} />
                </div>
              )}
              <small>
                {tr(
                  "Worker 并行度由原工作流控制，沿用依赖、基线和审批。",
                  "Worker concurrency, dependencies, baseline and approval stay with the workflow.",
                )}
              </small>
            </>
          )}
        </section>
        <section>
          <h3>
            <CalendarClock size={16} />
            {tr("触发规则", "Timing")}
          </h3>
          <div className="sc-presets" role="group" aria-label={tr("常用周期", "Common schedules")}>
            {[
              { name: tr("每小时", "Hourly"), cron: "" },
              { name: tr("每天 09:00", "Daily 09:00"), cron: cadence.daily },
              { name: tr("工作日 09:00", "Weekdays 09:00"), cron: cadence.weekdays },
              { name: tr("周五 17:00", "Friday 17:00"), cron: cadence.weekly },
            ].map(({ name, cron }) => (
              <button type="button" key={name}
                aria-pressed={cron ? job.mode === "cron" && job.cron === cron : job.mode === "interval" && job.interval === 60}
                onClick={() => change(cron ? { mode: "cron", cron } : { mode: "interval", interval: 60 })}>
                {name}
              </button>
            ))}
          </div>
          <div className="sc-pair">
            {select("mode", tr("方式", "Frequency"), [
              ["interval", tr("固定间隔", "Interval")],
              ["cron", "Cron"],
              ["manual"],
            ])}
            {job.mode === "interval" && number("interval", tr("间隔（分钟）", "Minutes"), 1, 525600)}
            {job.mode === "cron" && (
              <Field name={tr("五字段 Cron", "Five-field Cron")}>
                <input required name="cron" value={job.cron} onChange={(e) => change({ cron: e.target.value })} />
              </Field>
            )}
          </div>
          {job.mode !== "manual" && (
            <>
              <Field name={tr("时区", "Timezone")}>
                <input
                  required
                  name="timezone"
                  list="sc-zones"
                  value={job.timezone}
                  onChange={(e) => change({ timezone: e.target.value })}
                />
              </Field>
              <datalist id="sc-zones">
                {["Asia/Shanghai", "Asia/Tokyo", "UTC", "Europe/London", "America/New_York"].map((z) => (
                  <option key={z}>{z}</option>
                ))}
              </datalist>
              <label className="sc-check">
                <input
                  type="checkbox"
                  name="enabled"
                  checked={job.enabled}
                  onChange={(e) => change({ enabled: e.target.checked })}
                />
                {tr("保存后启用定时触发", "Enable after saving")}
              </label>
              <div className="sc-preview">
                <strong>{scheduleRule(job, zh)}</strong> · {tr("启用后预计触发时间", "Upcoming triggers if enabled")}
                {!!preview?.next.length && <small>{job.timezone}</small>}
                <div className="sc-next">{preview?.next.map(d => <span key={d}>{when(d, job.timezone)}</span>)}</div>
              </div>
              <details>
                <summary>{tr("补跑与重试", "Catch-up and retries")}</summary>
                {select("overlap", tr("在途重叠", "Overlap"), [
                  ["latest", tr("合并到最近时刻", "Coalesce")],
                  ["skip", tr("跳过在途时段", "Skip overlapping times")],
                ])}
                <div className="sc-pair">
                  {number("catchup", tr("补跑上限", "Catch-up limit"), 1, 50)}
                  {number("retries", tr("安全重试次数", "Safe retries"), 0, 5)}
                </div>
                <small>
                  {tr(
                    "仅重试明确未派发的请求。结果未知时需要人工核对。",
                    "Only retry before dispatch. Verify unknown outcomes manually.",
                  )}
                </small>
              </details>
            </>
          )}
        </section>
        <section>
          <h3>
            <ShieldCheck size={16} />
            {tr("投递与权限", "Delivery and access")}
          </h3>
          {select("notify", tr("受众", "Audience"), [
            ["none"],
            ["inbox", tr("项目负责人 · 站内", "Owner inbox")],
            ...(data.feishu ? [["feishu", tr("已授权的项目飞书 Bot", "Authorized project Feishu bot")]] : []),
          ])}
          {job.notify !== "none" && (
            <>
              <div className="sc-pair">
                {select("notify_on", tr("发送条件", "Send on"), [
                  ["attention", tr("需关注", "Attention")],
                  ["success", tr("成功", "Success")],
                  ["failed"],
                  ["waiting"],
                  ["needs_owner"],
                  ["always", tr("每次", "Always")],
                ])}
                {select("format", tr("格式", "Format"), [
                  ["summary", tr("摘要", "Summary")],
                  ["compact", tr("简短", "Compact")],
                ])}
              </div>
              <small>
                ZaoFu · {job.kind} · {tr("状态 · 追踪号", "Status · Trace")}
                {job.format === "summary" ? " · " + tr("计划时间", "Scheduled time") : ""}
              </small>
            </>
          )}
          <small>
            {tr(
              "立即执行保留原计划，模型调用计入预算。暂停不取消在途任务，恢复时从当前时间开始。",
              "Run now keeps the schedule and uses the model budget. Pausing keeps in-flight work. Resume starts from now.",
            )}
          </small>
        </section>
        {review && preview && (
          <section className="sc-review">
            <h3>
              <Check size={16} />
              {tr("核对本次变更", "Review changes")}
            </h3>
            <strong>
              {project} · {preview.job.name} · v{(job.revision || 0) + 1}
            </strong>
            <p>
              {label(job.kind, zh)} · {scheduleRule(job, zh)} ·{" "}
              {label(job.mode === "manual" ? "manual" : job.enabled ? "enabled" : "paused", zh)}
            </p>
            <GrantConfirmation job={job} zh={zh} checked={authorized} check={authorize} />
            {original.id &&
              changes.filter(k => k !== "agent").map((k) => (
                <small key={k}>
                  {k} · {String(baseline[k as keyof Job] ?? "—")} → {String(preview.job[k as keyof Job] ?? "—")}
                </small>
              ))}
          </section>
        )}
      </div>
      {error && (
        <div role="alert" className="sc-alert">
          <AlertCircle size={15} />
          {error}
        </div>
      )}
      <footer>
        {!review ? (
          <button className="sc-main" disabled={!preview || busy}>
            {tr("预览变更", "Review changes")}
            <ChevronRight size={15} />
          </button>
        ) : (
          <>
            <button type="button" onClick={() => confirm(false)}>
              {tr("返回编辑", "Back")}
            </button>
            <button
              type="button"
              disabled={busy || !preview || requiresGrant || (!job.enabled && job.mode !== "manual")}
              onClick={() => save(job, true, preview?.agent_digest)}
            >
              <Play size={14} />
              {tr("保存并执行", "Save & run")}
            </button>
            <button type="button" className="sc-main" disabled={busy || !preview || requiresGrant} onClick={() => save(job, false, preview?.agent_digest)}>
              {tr("确认保存", "Save")}
            </button>
          </>
        )}
      </footer>
    </form>
  );
}
