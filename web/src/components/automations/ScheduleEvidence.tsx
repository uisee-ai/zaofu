import { FileText } from "lucide-react";
import { Candidates } from "./ScheduleEditor";
import { label, scheduleRule, when, type Evidence } from "./scheduleModel";

export function EvidenceView({
  detail,
  zh,
  busy,
  act,
}: {
  detail: Evidence;
  zh: boolean;
  busy: boolean;
  act: (op: string) => void;
}) {
  const { run: r, job: j, result } = detail;
  const l = (key: string) => label(key, zh);
  return (
    <div className="sc-editor">
      <h3>
        {j.name} · v{r.revision} · {l(r.status)}
      </h3>
      <small>
        {r.trace_id} · {l(r.trigger)}
      </small>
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
            {r.reason} {r.retry_at}
          </p>
        )}
        <p>
          {zh ? "用量" : "Usage"} ·{" "}
          {r.usage && Object.keys(r.usage).length ? JSON.stringify(r.usage) : zh ? "未知" : "Unknown"}
        </p>
        <p>
          {zh ? "通知" : "Delivery"} · {l(r.delivery || "none")} {r.delivery_error}
        </p>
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
            {zh ? "已派发" : "Dispatched"} · {r.dispatched}
          </h3>
          <Candidates rows={result.candidates} zh={zh} />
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
