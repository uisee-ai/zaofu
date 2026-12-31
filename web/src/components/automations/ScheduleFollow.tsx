import { useState } from "react";
import { Clock3 } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { label, scheduleApi, when, type Follow } from "./scheduleModel";
import "./schedule-follow.css";

type Option = { task_id: string; operation_id: string; role_instance: string; workflow_run_id: string; binding: string };
type Choices = { targets: (Option & { sources: Option[] })[]; policy: string; follows: Follow[] };

export function FollowList({ rows, project, zh, disabled, cancel }: {
  rows: Follow[]; project: string; zh: boolean; disabled: boolean; cancel: (row: Follow) => void;
}) {
  if (!rows.length) return null;
  return (
    <div className="sc-follows">
      {rows.map((f) => (
        <div className="sc-follow-item" key={f.id}>
          <div>
            <a href={"?" + new URLSearchParams({ project, page: "task", task: f.task_id })}>{f.task_id}</a>
            {" · "}{label(f.status, zh)}
            <small>{f.follow_mode === "resume" ? (zh ? "接续原任务" : "Continue") : (zh ? "仅提醒" : "Notify")}
              {" · "}{f.source_task_id} · {when(f.deadline)}</small>
            <small>{f.workflow_run_id}{f.evidence_event_id && " · " + f.evidence_event_id}</small>
          </div>
          {["waiting", "requested"].includes(f.status) && (
            <button type="button" disabled={disabled} onClick={() => cancel(f)}>{zh ? "撤销跟进" : "Cancel follow-up"}</button>
          )}
        </div>
      ))}
    </div>
  );
}

function inOneHour() {
  const now = new Date();
  now.setHours(now.getHours() + 1);
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function TaskFollow({ project, taskId }: { project: string; taskId: string }) {
  const zh = useUiPreferences().language === "zh-CN";
  const tr = (cn: string, en: string) => zh ? cn : en;
  const [data, setData] = useState<Choices>();
  const [targetId, target] = useState("");
  const [sourceId, source] = useState("");
  const [resume, setResume] = useState(false);
  const [deadline, setDeadline] = useState(inOneHour);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selected = data?.targets.find(x => x.operation_id === targetId) ?? data?.targets[0];
  const dependency = selected?.sources.find(x => x.operation_id === sourceId) ?? selected;
  const same = selected?.operation_id === dependency?.operation_id;

  async function update(action?: "follow" | "unfollow", row?: Follow) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (action && data) {
        if (row) {
          await scheduleApi(project, { operation: action, policy: data.policy, id: row.id, binding: row.binding });
        } else if (selected && dependency) {
          const date = new Date(deadline);
          if (!(date.getTime() > Date.now())) throw Error(tr("请选择未来的截止时间", "Choose a future deadline"));
          await scheduleApi(project, {
            operation: action, policy: data.policy, task_id: taskId, operation_id: selected.operation_id,
            binding: selected.binding, source_operation_id: dependency.operation_id, source_binding: dependency.binding,
            mode: resume && !same ? "resume" : "notify", deadline: date.toISOString(),
            request_id: [selected.binding.slice(0, 32), dependency.binding.slice(0, 32), date.getTime(), resume].join("-"),
          });
        }
      }
      const fresh = await scheduleApi<Choices>(project, undefined, "", new URLSearchParams({ follow_task: taskId }));
      setData(fresh);
      target("");
      source("");
      setResume(false);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="sc-task-follow" onToggle={e => { if (e.currentTarget.open) void update(); }}>
      <summary><Clock3 size={15} />{tr("稍后跟进", "Follow up later")}</summary>
      {busy && <small role="status">{tr("正在核对任务…", "Checking task…")}</small>}
      {error && <p role="alert">{error}</p>}
      {data && <FollowList rows={data.follows} zh={zh} project={project} disabled={busy}
        cancel={row => void update("unfollow", row)} />}
      {data && !selected && <small>{tr("当前没有可跟进的运行中操作。", "No active operations to follow.")}</small>}
      {data && selected && dependency && (
        <fieldset disabled={busy}>
          <small>{tr("沿原 Run 跟进，等待不新增 worker。", "Follow this Run without reserving another worker.")} {selected.workflow_run_id}</small>
          <label>{tr("原操作", "Active operation")}
            <select value={selected.operation_id} onChange={e => { target(e.target.value); source(""); setResume(false); }}>
              {data.targets.map(x => <option key={x.operation_id} value={x.operation_id}>{x.role_instance} · {x.operation_id}</option>)}
            </select>
          </label>
          <label>{tr("等待哪项结果", "Wait for result from")}
            <select value={dependency.operation_id} onChange={e => { source(e.target.value); setResume(false); }}>
              {selected.sources.map(x => <option key={x.operation_id} value={x.operation_id}>{x.task_id} · {x.role_instance}</option>)}
            </select>
          </label>
          <label>{tr("截止时间", "Deadline")} · {Intl.DateTimeFormat().resolvedOptions().timeZone}
            <input type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)} />
          </label>
          {!same && <label><input type="checkbox" checked={resume} onChange={e => setResume(e.target.checked)} />
            {tr("收到结果后请求原尝试接续", "Request continuation on the original attempt")}</label>}
          <small>{tr("到期未收到结果时只提醒负责人。", "At timeout only the owner is notified.")}</small>
          <button type="button" onClick={() => void update("follow")}>
            {resume && !same ? tr("登记接续", "Schedule continuation") : tr("登记提醒", "Schedule reminder")}
          </button>
        </fieldset>
      )}
      <button type="button" disabled={busy} onClick={() => void update()}>{tr("刷新跟进", "Refresh follow-ups")}</button>
    </details>
  );
}
