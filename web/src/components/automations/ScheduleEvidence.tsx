import { useState } from "react";
import { FileText } from "lucide-react";
import { Candidates } from "./ScheduleEditor";
import { label, scheduleRule, when, type Evidence } from "./scheduleModel";

export function EvidenceView({
  detail,
  project,
  zh,
  busy,
  act,
}: {
  detail: Evidence;
  project: string;
  zh: boolean;
  busy: boolean;
  act: (op: string, fields?: object) => void;
}) {
  const { run: r, job: j, result } = detail;
  const [confirm, setConfirm] = useState("");
  const [reason, setReason] = useState("");
  const l = (key: string) => label(key, zh);
  return (
    <div className="sc-editor">
      <h3>
        {j.name} · v{r.revision} · {l(r.status)}
      </h3>
      <small>
        {r.trace_id} · {l(r.trigger)}
      </small>
      <div className="sc-handoff">
        <strong>{zh ? "执行回执" : "Execution receipt"}</strong>
        <small>{r.occurrence}</small>
        <div>
          <span>{zh ? "调度" : "Schedule"} · {l(r.status)}</span>
          {r.kind === "workflow" && <span>{zh ? "下游" : "Downstream"} · {r.downstream ? l(r.downstream) : "—"}</span>}
          <span>{zh ? "通知" : "Delivery"} · {l(r.delivery || "none")}</span>
        </div>
        {r.historical_status && <small>{zh ? "初始提案" : "Original proposal"} · {l(r.historical_status)} · {r.historical_proposed}</small>}
        {j.agent && <small>{j.agent.provider} · {j.agent.model} · {j.agent.effort}</small>}
        {r.receipt_id && <small>{r.receipt_id}</small>}
        {r.status === "needs_owner" && <>
          <p>{zh ? "下游可能已经受理。先核对原回执，切勿重新派发。" : "The request may already be accepted. Check the original receipt before any retry."}</p>
          {r.submitting_task && <small>{r.submitting_task}</small>}
          <button disabled={busy} onClick={() => act("reconcile", { trace_id: r.trace_id })}>
            {zh ? "核对原回执" : "Check original receipt"}
          </button>
          {confirm === "close" ? <>
            <small>{zh ? "只终止本次跟踪并解除后续阻塞，不取消下游运行。请先核实外部状态。" : "Closes this occurrence and unblocks future runs. Verify external effects first. Downstream work will continue."}</small>
            <input value={reason} onChange={e => setReason(e.target.value)} maxLength={512}
              placeholder={zh ? "记录核对依据" : "Record the reason"} />
            <button disabled={busy || !reason.trim()} onClick={() => act("abandon", { trace_id:r.trace_id, reason:reason.trim() })}>
              {zh ? "确认终止跟踪" : "Confirm closure"}
            </button>
          </> : <button disabled={busy} onClick={() => setConfirm("close")}>{zh ? "终止本次跟踪…" : "Close this occurrence…"}</button>}
        </>}
      </div>
      <section>
        {scheduleRule(j, zh)} · {j.timezone}
        <p>
          {zh ? "计划" : "Scheduled"} · {when(r.scheduled_at, j.timezone)}
        </p>
        <p>
          {zh ? "开始" : "Start"} · {when(r.started_at, j.timezone)}
        </p>
        <p>
          {zh ? "结束" : "Finish"} · {when(r.finished_at, j.timezone)}
        </p>
        {r.started_at && r.finished_at && (
          <p>
            {Date.parse(r.finished_at) - Date.parse(r.started_at)} ms · {zh ? "尝试" : "Attempts"} {r.attempt}
          </p>
        )}
        {!!r.skipped_window?.length && (
          <p>
            {zh ? "合并时段" : "Coalesced window"} · {r.skipped_window.join(" → ")}
          </p>
        )}
        {r.reason && (
          <p>
            {l(r.reason)} {r.retry_at}
          </p>
        )}
        <p>
          {zh ? "用量" : "Usage"} ·{" "}
          {r.usage && Object.keys(r.usage).length
            ? [
                [zh ? "输入" : "Input", r.usage.input_tokens],
                [zh ? "缓存读取" : "Cached", r.usage.cached_input_tokens],
                [zh ? "输出" : "Output", r.usage.output_tokens],
                [zh ? "合计" : "Total", r.usage.total_tokens],
              ].filter(([, n]) => typeof n === "number").map(([k, n]) => k + " " + n).join(" · ") || "—"
            : zh ? "未知" : "Unknown"}
        </p>
        {r.delivery_error && <p>{r.delivery_error}</p>}
        {result.owner_review && <p>{zh ? "负责人核对" : "Owner review"} · {result.owner_review.decision} {result.owner_review.reason}</p>}
        {r.delivery === "failed" && (
          <button disabled={busy} onClick={() => act("notify")}>
            {zh ? "仅重试通知" : "Retry delivery only"}
          </button>
        )}
      </section>
      {result.outputs?.map((output, i) => (
        <section key={i}>
          <h3>
            <FileText size={16} />
            {l(j.report || "report")} · {output.window}
          </h3>
          <strong>{output.summary}</strong>
          {output.insights?.map((item) => (
            <article key={item.id} className="sc-preview">
              <strong>{item.title}</strong>
              <p>{item.summary}</p>
              {typeof item.suggested_action === "string" && <small>{item.suggested_action}</small>}
            </article>
          ))}
        </section>
      ))}
      {result.candidates && (
        <>
          <h3>
            {r.historical_status ? (
              <>{zh ? "关联派发" : "Linked dispatches"} · {new Set(result.candidates.map(c => c.run_id).filter(Boolean)).size}</>
            ) : <>{zh ? "已派发" : "Dispatched"} · {r.dispatched}</>}
          </h3>
          {result.candidates.some(c => !c.proposal_digest && !c.invoke_id) && (
            <Candidates rows={result.candidates.filter(c => !c.proposal_digest && !c.invoke_id)} zh={zh} />
          )}
          {result.candidates.filter(c => c.proposal_digest || c.invoke_id).map(c => (
            <div key={c.task_id} className="sc-handoff">
              <div className="sc-links">
                <a href={"?" + new URLSearchParams({ project, page: "task", task: c.task_id })}>{c.task_id} · {c.title}</a>
                <small>{c.route} · {l(c.downstream || c.decision || c.reason || c.status)}</small>
                {c.blockers?.map((b, i) => <p key={i} role="alert">{b.title} · {b.kind}<small>{b.fix_it}</small></p>)}
                {c.request_id && <small>{zh ? "请求" : "Request"} · {c.request_id}</small>}
                {c.run_id && <small>Run · {c.run_id}</small>}
                {c.invoke_id && <small>{zh ? "派发依据" : "Invocation"} · {c.invoke_id}</small>}
                {c.downstream_event_id && <small>{zh ? "下游依据" : "Downstream evidence"} · {c.downstream_event_id}</small>}
                {c.decision_occurrence && <small>{zh ? "批准记录" : "Approval record"} · {c.decision_occurrence}</small>}
              </div>
              {c.reason === "approval_required" && !c.decision && c.proposal_digest && (
                confirm === c.proposal_digest ? <>
                  <p>{zh ? "仅批准以上任务和路由一次，启动前再次核对版本。不改变定时授权。" : "Approve this task and route once. Scope is rechecked before dispatch. No recurring grant is created."}</p>
                  <small>{c.proposal_digest}</small>
                  <div><button disabled={busy} onClick={() => act("approve", { task_id:c.task_id, proposal_digest:c.proposal_digest })}>
                    {zh ? "确认批准本次" : "Confirm approval"}
                  </button>
                  <button disabled={busy} onClick={() => setConfirm("")}>{zh ? "取消" : "Cancel"}</button></div>
                </> : <button disabled={busy} onClick={() => setConfirm(c.proposal_digest || "")}>
                  {zh ? "审阅并批准…" : "Review and approve…"}
                </button>
              )}
            </div>
          ))}
        </>
      )}
      {typeof result.reply === "string" && (
        <section>
          <p>{result.reply}</p>
          {!r.accepted && (
            <button disabled={busy} onClick={() => act("accept")}>
              {zh ? "验收为检查点" : "Accept checkpoint"}
            </button>
          )}
        </section>
      )}
      <details>
        <summary>{zh ? "结果与证据" : "Result and evidence"}</summary>
        <pre>{JSON.stringify(result, null, 2)}</pre>
      </details>
      <details>
        <summary>{zh ? "生效修订与追踪" : "Revision and trace"}</summary>
        <pre>{JSON.stringify({ j, r }, null, 2)}</pre>
      </details>
    </div>
  );
}
