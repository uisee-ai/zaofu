import { useState } from "react";
import { ArrowRight, GitPullRequestArrow } from "lucide-react";
import { postAction } from "../../api/client";
import type { Task } from "../../api/types";
import { textValue } from "../../app/shared";
import { FullPrdReview } from "../FullPrdReview";
import { IssueFlowReview } from "./IssueFlowReview";

interface Props {
  task: Task;
  projectId?: string;
  contract: Record<string, unknown>;
  actionReady: boolean;
  onOpenTask?: (id: string) => void;
}

export function TaskFollowup({ task, projectId, contract, actionReady, onOpenTask }: Props) {
  const [open, setOpen] = useState(false);
  const [ticket, setTicket] = useState("");
  const [title, setTitle] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [child, setChild] = useState<{ id: string; existing: boolean }>();
  const parent = textValue(contract.fix_of);
  const snapshot = textValue(contract.handoff_snapshot_ref);
  const digest = textValue(contract.handoff_context_digest);
  const done = task.status === "done";
  if (!parent && !done && !snapshot) {
    return projectId && contract.product_contract_ref && ["todo", "ready", "blocked", "backlog"].includes(task.status)
      ? <FullPrdReview key={projectId + "/" + task.id} projectId={projectId} taskId={task.id} enabled={actionReady}/>
      : null;
  }
  async function submit() {
    if (!projectId || !actionReady || pending || !ticket.trim() || !title.trim()) return;
    setPending(true);
    setError("");
    try {
      const result = await postAction("task-spawn-followup", {
        origin_task_id: task.id, title: title.trim(), source_key: "issue:" + ticket.trim(),
      }, projectId);
      if (result.ok && result.task_id) {
        setChild({ id: result.task_id, existing: result.status === "deduplicated" });
      } else if (result.status === "source_conflict") {
        setError("该问题编号已关联其他任务，请核对原任务。");
      } else {
        setError(result.reason || "无法追单，请刷新任务核对交付状态和操作权限。");
      }
    } catch {
      setError("未收到确认。使用同一问题编号重试，可找回已创建的任务。");
    } finally {
      setPending(false);
    }
  }
  function link(id: string) {
    return onOpenTask ? <button type="button" onClick={() => onOpenTask(id)}>{id}<ArrowRight size={14} /></button> : id;
  }
  return <section className="reader-followup" aria-label="交付关联">
    {parent && <div>追单来源 {link(parent)}</div>}
    {snapshot && <div>
      <strong>对话交接范围</strong>
      {Array.isArray(contract.affected_files) && <ul>{contract.affected_files.map(name =>
        <li key={String(name)}><code>{String(name)}</code></li>)}</ul>}
      <details><summary>对话交接记录</summary>
      基线引用 <code>{snapshot}</code><br />上下文摘要 <code>{digest}</code>
      </details>
    </div>}
    {(parent || snapshot) && task.status === "ready" && projectId && <IssueFlowReview key={projectId + "/" + task.id}
      taskId={task.id} projectId={projectId} enabled={actionReady} />}
    {done && (child ? <div role="status">{child.existing ? "已找到原追单" : "已创建追单"} {link(child.id)}</div> : <>
      <div className="reader-followup-row">
        <div><strong>交付后跟进</strong><p>新建独立任务，保留本次交付和验证记录。</p></div>
        <button type="button" disabled={!projectId || !actionReady || pending} aria-expanded={open}
          onClick={() => { setOpen(!open); setError(""); }}>
          <GitPullRequestArrow size={15} />{open ? "收起" : "追单修复"}
        </button>
      </div>
      {!actionReady && <small>解锁操作权限后可追单。</small>}
      {open && <form onSubmit={event => { event.preventDefault(); void submit(); }}>
        <label>问题编号<input required maxLength={120} disabled={pending} placeholder="例如 BUG-102" value={ticket}
          onChange={e => setTicket(e.target.value)} /></label>
        <label>需要修复的问题<input required maxLength={240} disabled={pending} placeholder="说明复现条件和预期结果" value={title}
          onChange={e => setTitle(e.target.value)} /></label>
        <div className="reader-followup-row">
          <small>同一问题编号只生成一条追单。</small>
          <button type="submit" disabled={!actionReady || pending || !ticket.trim() || !title.trim()}>
            {pending ? "正在创建…" : "确认追单"}
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
      </form>}
    </>)}
  </section>;
}
