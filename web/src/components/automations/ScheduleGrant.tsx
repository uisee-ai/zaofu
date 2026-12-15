import { useEffect, useState } from "react";
import { getMainBotModelCatalog, mbFetch, type MainBotModelCatalog } from "../../api/mainBotClient";
import { providerReason, type Backend } from "../main-bot/ProviderOptions";
import { modelEffort } from "../main-bot/useAgentModelPicker";
import { when, type Job, type TaskAgent } from "./scheduleModel";

const agents = [
  { provider: "codex", name: "Codex" },
  { provider: "claude", name: "Claude Code" },
];

function localTime(iso: string) {
  if (!iso) return "";
  const t = new Date(iso);
  return new Date(t.getTime() - t.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function ScheduleGrant({ job, project, zh, change }: {
  job: Job; project: string; zh: boolean; change: (part: Partial<Job>) => void;
}) {
  const tr = (cn: string, en: string) => zh ? cn : en;
  const [revision, refresh] = useState(0);
  const [providers, setProviders] = useState<Backend[]>();
  const [catalog, setCatalog] = useState<MainBotModelCatalog | null>();
  const agent = job.agent;
  const backend = agent ? agent.provider + "-headless" : "";
  const status = providers?.find(p => p.id === backend);
  const model = catalog?.backend === backend ? catalog.models.find(m => m.model === agent?.model) : undefined;

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setProviders(undefined);
    mbFetch<{providers: Backend[]}>(project, "/providers", { signal })
      .then(r => { if (!signal.aborted) setProviders(r.providers || []); })
      .catch(() => { if (!signal.aborted) setProviders([]); });
    return () => controller.abort();
  }, [project, revision]);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setCatalog(undefined);
    if (backend && status?.available) {
      getMainBotModelCatalog(project, backend, "", revision > 0, signal)
        .then(r => { if (!signal.aborted) setCatalog(r.models?.length ? r : null); })
        .catch(() => { if (!signal.aborted) setCatalog(null); });
    }
    return () => controller.abort();
  }, [backend, status, project, revision]);

  function update(fields: Partial<TaskAgent>) {
    change({ profile: "@task", agent: {
      provider: "", model: "", effort: "", max_runs: 1,
      expires_at: new Date(Math.floor(Date.now() / 60000) * 60000 + 86400000).toISOString(),
      ...agent, ...fields,
    } });
  }

  const options = agents.map(a => ({ ...a, state: providers?.find(p => p.id === a.provider + "-headless") }));
  return <>
    <label className="sc-field">
      Coding Agent
      <select name="provider" required value={agent?.provider || ""} disabled={!providers}
        onChange={e => update({provider: e.target.value, model: "", effort: ""})}>
        <option value="">{providers ? tr("选择执行器", "Select a provider") : tr("正在检测…", "Checking…")}</option>
        {options.map(({name, provider, state}) => (
          <option key={provider} value={provider} disabled={!state?.available}>
            {name}{!state?.available ? " · " + providerReason(state?.reasons?.chat, zh) : ""}
          </option>
        ))}
      </select>
    </label>
    {providers && <div className="sc-providers">
      {options.map(({name, state}) => (
        <span key={name} data-ready={!!state?.available}>
          {name} · {state?.available ? tr("可用", "Ready") : providerReason(state?.reasons?.chat, zh)}
        </span>
      ))}
      <a target="_blank" rel="noopener noreferrer" href={`?project=${encodeURIComponent(project)}&page=settings&settings=providers`}>
        {tr("执行器设置", "Provider settings")} ↗
      </a>
    </div>}
    <small>{tr("复用本机登录，仅授权当前任务只读执行。", "Use the local sign-in for this read-only task.")}</small>
    {((providers && !options.some(o => o.state?.available)) || (providers && backend && !status?.available) || catalog === null) &&
      <div className="sc-alert" role="alert">
        {tr("请检查执行器登录和模型目录。", "Check provider sign-in and model availability.")}
        <button type="button" onClick={() => refresh(n => n + 1)}>{tr("重新检测", "Check again")}</button>
      </div>}
    {agent && <>
      <div className="sc-pair">
        <label className="sc-field">{tr("模型", "Model")}
          <select name="model" required disabled={!catalog} value={agent.model} onChange={e => {
            const selected = catalog?.models.find(m => m.model === e.target.value);
            update({model: e.target.value, effort: selected ? modelEffort(selected, catalog?.session_defaults?.effort) : ""});
          }}>
            <option value="">{catalog === undefined && status?.available ? tr("加载中…", "Loading…") : tr("选择模型", "Choose a model")}</option>
            {catalog?.models.map(m => <option key={m.model} value={m.model}>{m.label || m.model}</option>)}
          </select>
        </label>
        <label className="sc-field">{tr("推理强度", "Reasoning effort")}
          <select name="effort" value={agent.effort} disabled={!model?.efforts.length} required={!!model?.efforts.length}
            onChange={e => update({effort:e.target.value})}>
            {model?.efforts.length ? model.efforts.map(e => <option key={e}>{e}</option>) :
              <option value="">{tr("执行器默认值", "Provider default")}</option>}
          </select>
        </label>
        <label className="sc-field">{tr("本次授权最多执行次数", "Run budget")}
          <input type="number" name="max_runs" required min={1} max={10000} value={agent.max_runs || ""}
            onChange={e => update({max_runs: Number(e.target.value)})} />
        </label>
        <label className="sc-field">{tr("授权到期", "Expires")} · {Intl.DateTimeFormat().resolvedOptions().timeZone}
          <input type="datetime-local" name="expires_at" required value={localTime(agent.expires_at)}
            onChange={e => update({expires_at: e.target.value ? new Date(e.target.value).toISOString() : ""})} />
        </label>
      </div>
      <small>{tr("达到次数或有效期后停止调用。暂停和恢复不会重置预算。", "Calls stop at the run limit or expiry. Pausing and resuming preserve the budget.")}</small>
    </>}
  </>;
}

export function GrantConfirmation({job, zh, checked, check}: {
  job: Job; zh: boolean; checked: boolean; check: (value: boolean) => void;
}) {
  const a = job.agent;
  if (!a) return null;
  return <>
    <strong>{a.provider} · {a.model} · {a.effort}</strong>
    <p>{zh ? "只读授权" : "Read-only authorization"} · {a.max_runs} {zh ? "次" : a.max_runs === 1 ? "run" : "runs"} · {job.timeout}s · {job.max_tokens} tokens</p>
    <small>{zh ? "授权到期" : "Expires"} · {when(a.expires_at)}</small>
    <label className="sc-check">
      <input name="authorize_agent" type="checkbox" checked={checked} onChange={e => check(e.target.checked)} />
      {zh ? "确认仅为此任务授权调用，使用当前登录账号的模型额度" :
        "Authorize this schedule only to use the signed-in account’s model budget"}
    </label>
  </>;
}
