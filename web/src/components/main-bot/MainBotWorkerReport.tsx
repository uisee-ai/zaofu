import { useRef, useState } from "react";
import { followUpWorkerReport } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";

export interface WorkerContext {
  checkoutId?: string;
  backend: string;
  model?: string;
  busy: boolean;
}

interface Props {
  projectId: string;
  threadId: string;
  report: Record<string, unknown>;
  context: WorkerContext;
  refresh: () => Promise<void>;
}

export function MainBotWorkerReport({ projectId, threadId, report, context, refresh }: Props) {
  const { t } = useUiPreferences();
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<{ body: string; id: string }>();
  const busy = useRef(false);
  const head = String(report.head || "");
  const checkoutId = String(report.checkout_id || "");
  const selected = checkoutId && head && context.checkoutId === checkoutId;
  const supported = ["codex-headless", "claude-headless"].includes(context.backend);
  const question = draft.trim();
  const followUps = Array.isArray(report.follow_ups) ? report.follow_ups : [];
  const taskDone = ["done", "completed"].includes(String(report.task_status));

  const ask = async () => {
    if (!selected || !supported || !question || busy.current || context.busy) return;
    const body = { checkout_id: checkoutId, thread_id: threadId, head, question,
      backend: context.backend, model: context.model };
    const signature = JSON.stringify(body);
    if (request.current?.body !== signature) {
      request.current = { body: signature, id: crypto.getRandomValues(new Uint32Array(4)).join("-") };
    }
    busy.current = true;
    setPending(true);
    setError("");
    try {
      await followUpWorkerReport(projectId, String(report.report_id), {
        ...body, request_id: request.current.id,
      });
      setDraft("");
      request.current = undefined;
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("Could not send follow-up."));
    } finally {
      setPending(false);
      busy.current = false;
    }
  };

  return <section className="mb-worker-report" data-testid="mb-worker-report">
    <div className="mb-child-activity-row">
      <strong>{String(report.role)} · {String(report.task_id)}</strong>
      <span className="mb-muted">{report.status === "terminal" ? t("Worker finished") : t("Worker failed")}
        {" · "}{taskDone ? t("Task completed") : t("Acceptance pending")}</span>
    </div>
    <div className="mb-muted mono">{String(report.dispatch_id)} · {String(report.branch || "")} {head.slice(0, 8)}</div>
    <div>{String(report.summary)}</div>
    {followUps.map((item) => (
      <div key={item.turn_id} className="mb-worker-reply">
        <strong>{item.question}</strong>
        <div>{item.answer}</div>
        <span className="mb-muted">{item.state === "completed" ? t("Investigation finished") : item.state}</span>
      </div>
    ))}
    {selected && !supported ? <span className="mb-muted">{t("Choose Codex or Claude for a read-only investigation.")}</span> : selected ? (
      <form onSubmit={(event) => { event.preventDefault(); void ask(); }}>
        <input type="text" className="mb-inline-input" value={draft} maxLength={4000}
          placeholder={t("Ask about this report")} aria-label={t("Ask about this report")}
          disabled={pending} onChange={(event) => setDraft(event.target.value)} />
        <button className="mb-btn-primary mb-btn-xs" disabled={pending || context.busy || !question}>
          {t("Follow up read-only")}
        </button>
      </form>
    ) : <span className="mb-muted">{checkoutId ? t("Select the original worktree to follow up.") : t("Original worktree unavailable.")}</span>}
    {error && <div role="alert">{error}</div>}
  </section>;
}
