import { useState } from "react";
import { ChevronDown, Clipboard, Check, Layers3 } from "lucide-react";
import type { PlanPreview } from "../../api/types";
import "./planTaskOutline.css";

type Task = NonNullable<PlanPreview["task_map_summary"]>["tasks"][number];

function Literal({ value }: { value: string }) {
  const [status, setStatus] = useState<"ready" | "copied" | "failed">("ready");
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setStatus("copied");
    } catch {
      setStatus("failed");
    }
  }
  return <div className="plan-literal">
    <code>{value}</code>
    <button type="button" onClick={copy} title="复制原文" aria-label={`复制 ${value}`}>
      {status === "copied" ? <Check size={14} /> : <Clipboard size={14} />}
      <span role="status">{status === "copied" ? "已复制" : status === "failed" ? "请手动复制" : ""}</span>
    </button>
  </div>;
}

function TaskDetails({ task }: { task: Task }) {
  const checks = task.acceptance_criteria ?? [];
  return <details className="plan-slice">
    <summary>
      <span className="plan-slice-title"><code>{task.task_id}</code>
        <strong>{task.title || task.task_id}</strong>
        <span>{task.owner_role || "未指定角色"}{task.blocked_by && `　依赖 ${task.blocked_by}`}</span>
      </span>
      <span className="plan-slice-count">{checks.length} 项验收</span>
      <ChevronDown size={16} aria-hidden="true" />
    </summary>
    <div className="plan-slice-body">
      {checks.length > 0 && <><h4>验收条件</h4>{checks.map((item, i) => {
        const id = String(item.acceptance_id || item.id || "");
        const body = String(item.statement || item.criteria || item.text || item.description || "");
        return <p key={i}>{id && !body.startsWith(id) && <b>{id} </b>}{body}</p>;
      })}</>}
      {task.allowed_paths?.length ? <><h4>允许修改的路径</h4>{task.allowed_paths.map(path =>
        <Literal key={path} value={path} />)}</> : null}
      {task.verification && <><h4>计划验证命令</h4><Literal value={task.verification} /></>}
    </div>
  </details>;
}

export function PlanTaskOutline({ tasks }: { tasks: Task[] }) {
  const waves = [...new Set(tasks.map(task => task.wave))].sort((a, b) => Number(a) - Number(b));
  const ids = new Set(tasks.flatMap(t => (t.acceptance_criteria || []).map(x => x.acceptance_id || x.id).filter(Boolean)));
  return <section className="plan-outline" aria-label="任务分解">
    <div className="plan-outline-kicker"><Layers3 size={16} /> 执行计划 · 任务图</div>
    <h2>任务与验收</h2>
    <p>{tasks.length} 个任务　·　{waves.length} 个波次　·　{tasks.reduce((n, t) => n + (t.acceptance_criteria?.length ?? 0), 0)} 项验收{ids.size > 0 && '　·　' + ids.size + ' 个验收编号'}</p>
    {waves.map(wave => <section key={wave ?? "none"} className="plan-wave">
      <h3>{wave ? `第 ${wave} 波` : "未分配波次"}</h3>
      <div>{tasks.filter(t => t.wave === wave).map(t => <TaskDetails key={t.task_id} task={t} />)}</div>
    </section>)}
  </section>;
}
