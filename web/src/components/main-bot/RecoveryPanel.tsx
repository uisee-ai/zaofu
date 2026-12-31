import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, ClipboardCopy, RefreshCw, RotateCcw } from "lucide-react";
import { WorkflowWaits } from "../workflow/WorkflowWaits";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { onPageChange } from "../../app/pageChanges";
import { decisionChange, deliverySummary, type Decision, type Recovery, type Retry, type Worker } from "./mainBotRecovery";
import "./RecoveryPanel.css";

interface Props {
  projectId: string;
  threadId: string;
  checkoutId?: string;
  onDraft?: (text: string) => void;
  onThread: (threadId: string) => void;
}

// Switching worktrees can remount the entire side surface mid-navigation.
// Carry only the selected identity, never question text, answers or authorization.
type Target = Pick<Decision, "id" | "thread_id" | "revision" | "digest"> & { project: string; until: number };
let navigating: Target | null = null;

function useOriginalCard(project: string, thread: string, view?: Recovery) {
  const { t } = useUiPreferences();
  const [selection, setSelection] = useState<Target | null>(navigating);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    setNotice("");
    if (!selection || selection.project !== project || selection.thread_id !== thread || !view) return;
    const stale = () => {
      navigating = null;
      setNotice(t("The original request changed or closed. Refresh and choose again."));
    };
    if (selection.until < Date.now()) return;
    if (!view.pending.some(item => item.id === selection.id && item.thread_id === thread
      && item.revision === selection.revision && item.digest === selection.digest)) {
      stale();
      return;
    }
    let card: HTMLElement | undefined;
    const locate = () => {
      const cards = [...document.querySelectorAll<HTMLElement>("[data-recovery-id]")];
      card = cards.find(el => el.dataset.recoveryId === selection.id
        && el.dataset.recoveryRevision === String(selection.revision)
        && el.dataset.recoveryDigest === selection.digest);
      if (!card) return;
      clearTimeout(timer);
      observer.disconnect();
      card.dataset.recoveryFocus = "true";
      card.tabIndex = -1;
      card.focus({ preventScroll: true });
      card.scrollIntoView({ block: "center" });
    };
    const observer = new MutationObserver(locate);
    const timer = window.setTimeout(() => { observer.disconnect(); stale(); }, 5000);
    observer.observe(document.body, { childList: true, subtree: true, attributes: true,
      attributeFilter: ["data-recovery-id", "data-recovery-revision", "data-recovery-digest"] });
    locate();
    return () => {
      clearTimeout(timer);
      observer.disconnect();
      if (card) delete card.dataset.recoveryFocus;
    };
  }, [selection, project, thread, view, t]);
  useEffect(() => {
    const reset = () => { navigating = null; setSelection(null); };
    window.addEventListener(decisionChange, reset);
    return () => window.removeEventListener(decisionChange, reset);
  }, []);
  return {
    notice,
    choose: ({ id, thread_id, revision, digest }: Decision) => {
      navigating = { id, thread_id, revision, digest, project, until: Date.now() + 15000 };
      setSelection(navigating);
    },
  };
}

function WorkerItem({ row, onRetry, onDraft }: {
  row: Worker; onRetry: (retry: Retry, reason: string) => Promise<void>; onDraft?: Props["onDraft"];
}) {
  const { t } = useUiPreferences();
  const [reviewing, setReviewing] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const retry = row.retry;
  return <article data-testid="mb-recovery-worker" data-failed={row.failed}>
    <header><strong>{row.role || t("Unassigned")} · {row.stage}</strong>
      <span>{row.status} {row.verdict}</span></header>
    <small>{[row.task_id, row.run_id, row.generation && "v" + row.generation].filter(Boolean).join(" · ")}</small>
    {row.reason && <div>{row.reason}</div>}
    <div>{t("Cost")} · {row.cost_usd == null ? t("Unknown") : "USD " + row.cost_usd}</div>
    <div>{t("Commit")} · <code>{row.commit || t("Unknown")}</code></div>
    {!!row.files?.length && <small>{t("Changed files")} · {row.files.join(", ")}</small>}
    {row.input_hash && <small>{t("Input version")} · {row.input_hash}</small>}
    <details>
      <summary>{t("Evidence")}</summary>
      <code>{[row.operation_id, row.attempt_id, row.event_id, row.source_event_id,
        row.evidence_ref].filter(Boolean).join("\n")}</code>
    </details>
    {row.blocked && <>
      <p>{row.blocked}</p>
      {onDraft && <button className="mb-btn-ghost mb-btn-sm" type="button" onClick={() => onDraft([
        t("Review the blocker and propose the next authorized step."), row.run_id, row.task_id, row.operation_id,
        row.input_hash, row.blocked,
      ].filter(Boolean).join(" · "))}>{t("Draft a recovery request")}</button>}
    </>}
    {retry?.event_id && <p>{t("Retry requested")} · <code>{retry.event_id}</code></p>}
    {retry?.status === "preview" && (!reviewing ?
      <button className="mb-btn-ghost mb-btn-sm" type="button" onClick={() => setReviewing(true)}>
        <RotateCcw size={13} />{t(retry.next_stage === "verify" ? "Retry verification" : "Request implementation rework")}
      </button> :
      <form data-testid="mb-retry-confirm" onSubmit={async (event) => {
        event.preventDefault();
        if (busy || !reason.trim()) return;
        setBusy(true);
        try { await onRetry(retry, reason.trim()); } finally { setBusy(false); setReviewing(false); }
      }}>
        <strong>{retry.next_stage} · v{retry.next_operation_generation}</strong>
        <p>{t(retry.next_stage === "verify"
          ? "Repeat verification only. Keep the build, earlier evidence and existing PR."
          : "Repeat implementation and its checks. Keep the earlier failure evidence.")}</p>
        <label>{t("What was repaired?")}
          <textarea maxLength={500} required rows={2} value={reason} onChange={e => setReason(e.target.value)} />
        </label>
        <div className="mb-row-actions">
          <button className="mb-btn-ghost mb-btn-sm" type="button" disabled={busy}
            onClick={() => setReviewing(false)}>{t("Cancel")}</button>
          <button className="mb-btn-primary mb-btn-sm" type="submit" disabled={busy || !reason.trim()}>
            {t("Confirm retry")}
          </button>
        </div>
      </form>)}
  </article>;
}

function Delivery({ view }: { view: Recovery }) {
  const { t } = useUiPreferences();
  const [notice, setNotice] = useState("");
  const sections = deliverySummary(view, t);
  const text = [view.project_id + " · " + view.thread_id, ...sections.map(s =>
    [s.title, ...s.rows.map(row => "• " + row)].join("\n"))].join("\n\n");
  return <details data-testid="mb-delivery-review">
    <summary>{t("Delivery review")}</summary>
    {sections.map(section => <section key={section.title}>
      <strong>{section.title}</strong>
      {section.rows.map((row, i) => <div key={i}>{row}</div>)}
    </section>)}
    <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={async () => {
      try { await navigator.clipboard.writeText(text); setNotice(t("Copied")); }
      catch { setNotice(t("Clipboard unavailable")); }
    }}><ClipboardCopy size={14} />{t("Copy delivery summary")}</button>
    {notice && <small role="status">{notice}</small>}
  </details>;
}

export function RecoveryPanel({ projectId, threadId, checkoutId, onThread, onDraft }: Props) {
  const { t } = useUiPreferences();
  const [response, setResponse] = useState<Recovery>();
  const [refresh, reload] = useState(0);
  const [loading, setLoading] = useState(false);
  const reading = useRef(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [readError, setReadError] = useState("");
  const path = "/threads/" + encodeURIComponent(threadId) + "/recovery";
  const query = checkoutId ? "?checkout_id=" + encodeURIComponent(checkoutId) : "";
  const activeRetry = useRef<AbortController>();
  const view = response?.project_id === projectId && response.thread_id === threadId ? response : undefined;
  const { choose, notice } = useOriginalCard(projectId, threadId, view);
  const deliveries = view?.runs.flatMap(run => run.delivery_review ? [{
    ...run.delivery_review, run: run.run_id, request: run.request_id,
  }] : []) ?? [];
  const decisionCount = view ? view.pending.length + deliveries.length : undefined;

  useEffect(() => {
    const update = () => reload(n => n + 1);
    const unsubscribe = onPageChange(projectId, "inbox", async () => update(), () => reading.current);
    window.addEventListener(decisionChange, update);
    return () => {
      unsubscribe();
      window.removeEventListener(decisionChange, update);
    };
  }, [projectId, threadId, checkoutId]);
  useEffect(() => {
    setMessage("");
    setError("");
    setReadError("");
    setResponse(undefined);
    return () => activeRetry.current?.abort();
  }, [projectId, threadId, checkoutId]);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    reading.current = true;
    setLoading(true);
    mbFetch<Recovery>(projectId, path + query, { signal }).then(data => {
      if (!signal.aborted) { setReadError(""); setResponse(data); }
    }).catch(err => {
      if (!signal.aborted) { setReadError(String(err)); setResponse(undefined); }
    }).finally(() => {
      if (!signal.aborted) { reading.current = false; setLoading(false); }
    });
    return () => controller.abort();
  }, [projectId, path, query, refresh]);

  async function submit(retry: Retry, reason: string) {
    setError("");
    setMessage("");
    const controller = new AbortController();
    activeRetry.current = controller;
    const { operation_id, run_id, version, next_stage } = retry;
    try {
      const result = await mbFetch<Retry>(projectId, path + "/retry", { method: "POST", signal: controller.signal,
        body: { operation_id, run_id, version, next_stage, reason, confirmed: true } });
      if (controller.signal.aborted) return;
      setMessage(t("Retry requested") + " · " + result.event_id);
    } catch (err) { if (controller.signal.aborted) return; setError(String(err)); }
    reload(n => n + 1);
  }

  return <div className="mb-recovery" data-testid="mb-recovery">
    <header>
      <strong>{t("Needs your decision")} · {decisionCount ?? "…"}</strong>
      <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={loading}
        onClick={() => { setError(""); setMessage(""); reload(n => n + 1); }}>
        <RefreshCw size={13} />{t("Refresh")}
      </button>
    </header>
    {readError && <p role="alert">{readError}</p>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {message && <p role="status">{message}</p>}
    {view && <>
      {view.pending.map(item => <button type="button" key={item.id} className="mb-decision"
        data-testid={"mb-decision-" + item.id} onClick={() => {
          choose(item);
          if (item.thread_id !== threadId) onThread(item.thread_id);
        }}>
        <header><strong>{item.question}</strong><ArrowUpRight size={15} /></header>
        <small>{item.thread_id} · v{item.revision} · {item.kind}</small>
        {item.scope && <div>{item.scope}</div>}
        <small>{item.created_at} · {item.digest?.slice(0, 12) || item.id}</small>
      </button>)}
      {deliveries.map(item => <a key={item.event_id} className="mb-decision"
        href={`/?${new URLSearchParams({ project: projectId, page: "workflows", request: item.request, expected_run: item.run })}`}>
        <header><strong>{t(item.action === "approve_delivery" ? "Approve local merge" : "Verify delivery")}</strong>
          <ArrowUpRight size={15} /></header>
        <div>{item.summary}</div>
        <small>{item.request}</small>
      </a>)}
      <WorkflowWaits projectId={projectId} waits={view.runs.flatMap(run => run.activity?.owner_waits || [])} />
      {!decisionCount && !view.runs.some(run => run.activity?.owner_waits?.length) && <small>{t("No pending decisions")}</small>}
      <Delivery view={view} key={threadId} />
      <strong>{t("Execution in this thread")} · {view.workers.length}</strong>
      {view.runs.map(run => <small key={run.run_id}>
        {run.request_id} v{run.request_revision} · {run.run_id} · {run.status}
      </small>)}
      {!view.workers.length && <small>{t("No linked operations")}</small>}
      {view.workers.map(row => <WorkerItem key={JSON.stringify([threadId, row.operation_id, row.retry?.version])}
        row={row} onRetry={submit} onDraft={onDraft} />)}
    </>}
  </div>;
}
