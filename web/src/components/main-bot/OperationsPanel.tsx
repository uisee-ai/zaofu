import { postAction } from "../../api/client";
import { formatDateTime } from "../../lib/uiPreferences.js";
import { useEffect, useRef, useState } from "react";
import { Clipboard, RefreshCw } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { AnalysisNotice, analysisSettings, canAnalyze, type AnalysisModel } from "./AnalysisModel";
import { BugRegression } from "./BugRegression";
import { ProjectEvidence } from "./ProjectEvidence";
import { RecoveryPanel } from "./RecoveryPanel";
import "./OperationsPanel.css";

export type OperationsContext = AnalysisModel & {
  onWorkflowHandoff: (threadId: string, taskId: string) => void;
  onThread: (id: string) => void; onDraft: (text: string) => void;
  draft: string; screenshot?: string; screenshotDataUrl?: string; pageAnnotation?: string;
};
type Scope = OperationsContext & {
  projectId: string; threadId: string; checkoutId?: string; head?: string; onRefresh: () => Promise<void>;
};

const sections = {
  recovery: "Run status", analysis: "Plan a change", bug: "Bug", ci: "CI", handoff: "Handoff", evidence: "Evidence",
};
type Section = keyof typeof sections;

function useOperation({ projectId, threadId, checkoutId }: Scope, selection?: string) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const current = useRef<AbortController>();
  useEffect(() => {
    setError("");
    setBusy(false);
    return () => current.current?.abort();
  }, [selection]);
  async function run<T>(action: string, body: Record<string, unknown> = {}) {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    setError("");
    setBusy(true);
    try {
      const path = "/threads/" + encodeURIComponent(threadId) + "/operations/" + action;
      const data = await mbFetch<T>(projectId, path, {
        method: "POST", body: { checkout_id: checkoutId, ...body }, signal: controller.signal,
      });
      if (!controller.signal.aborted) return data;
    } catch (err) {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return { run, busy, error };
}

type Transfer = {
  version: string; browser: string; goal: string; branch: string; head: string; tree: string; cwd: string;
  handoff: { owner?: string; recipient?: string; revision?: string; next_step?: string; version?: string };
  workflow_task?: string; files: Array<{ path: string; additions: number; deletions: number; untracked?: boolean }>; total_files: number;
  checks: Array<{ id: string; path: string; status: string; stale: boolean }>; untested: string[];
  history: Array<{ revision: string; at: string; actor: string; action: string; next_step: string }>;
};

function Handoff({ scope }: { scope: Scope }) {
  const { t } = useUiPreferences();
  const { run, busy, error } = useOperation(scope);
  const [view, setView] = useState<Transfer>();
  const [recipient, setRecipient] = useState("");
  const [note, setNote] = useState("");
  async function submit(action: string) {
    if (!view && !await run("register")) return;
    const next = await run<Transfer>("handoff", {
      action, version: view?.version, revision: view?.handoff.revision || "",
      ...(action === "offer" ? { recipient: recipient.trim(), next_step: note.trim() } : {}),
    });
    if (next) {
      setView(next);
      if (action === "offer") { setRecipient(""); setNote(""); }
    }
  }
  const owner = view?.handoff.owner;
  const mine = view && view.browser === owner;
  return <div className="mb-ops-form">
    <strong>{t("Worktree handoff")}</strong>
    <small>{t("Both browsers need project access. Handing off the write lock does not transfer approvals.")}</small>
    <button disabled={busy} onClick={() => void submit("view")}><RefreshCw size={14}/>{t(view ? "Refresh" : "Identify this browser")}</button>
    {error && <p role="alert">{error}</p>}
    {view && <>
      <label>{t("My browser ID")}<input readOnly value={view.browser} onFocus={e => e.target.select()} /></label>
      <section>
        <strong>{view.branch} · {view.head.slice(0, 9)}</strong>
        <code>{view.cwd}</code>
        <p>{view.goal || t("No thread goal")}</p>
        <details open><summary>{t("Changed files")} · {view.total_files}</summary>
          {view.files.map(f => <code key={f.path}>{f.path} +{f.additions} −{f.deletions}</code>)}
        </details>
        <details open><summary>{t("Independent tests")} · {view.checks.length}</summary>
          {view.checks.map(c => <code key={c.id}>{c.path} · {t(c.status)} {c.stale && t("Out of date")}</code>)}
          <p>{t("Not run on this version")} · {view.untested.join(", ") || "—"}</p>
        </details>
      </section>
      {(view.workflow_task || !owner || mine) && <WorkflowHandoff key={view.version + (view.workflow_task || "")} scope={scope} view={view} onHandoff={id => setView({ ...view, workflow_task: id })} />}
      {!view.workflow_task && <>
      <span>{t("Writer")} · {mine ? t("This browser") : owner || t("Shared")}</span>
      {view.handoff.next_step && <p>{t("Next step")} · {view.handoff.next_step}</p>}
      {view.handoff.recipient && <code>{t("Recipient")} · {view.handoff.recipient}</code>}
      {!owner && <button disabled={busy} onClick={() => void submit("claim")}>{t("Reserve writes for this browser")}</button>}
      {mine && <>
        <label>{t("Recipient browser ID")}<input value={recipient} onChange={e => setRecipient(e.target.value)}/></label>
        <label>{t("Next step")}<textarea maxLength={800} rows={2} value={note} onChange={e => setNote(e.target.value)}/></label>
        <button className="mb-ops-primary" disabled={busy || !note.trim() || !recipient.trim()} onClick={() => void submit("offer")}>{t("Offer handoff")}</button>
        {view.handoff.recipient && <button disabled={busy} onClick={() => void submit("cancel")}>{t("Cancel offer")}</button>}
        <button disabled={busy} onClick={() => void submit("release")}>{t("Release to all authorized writers")}</button>
      </>}
      {view.handoff.recipient === view.browser && (view.handoff.version === view.version
        ? <button className="mb-ops-primary" disabled={busy} onClick={() => void submit("accept")}>{t("Accept write access")}</button>
        : <p role="alert">{t("The checkout changed. Ask for a new handoff.")}</p>)}
      </>}
      <details><summary>{t("Handoff history")}</summary>
        {view.history.map(h => <p key={h.revision}>{formatDateTime(h.at)} · {h.actor} · {t(h.action)} · {h.next_step}</p>)}
      </details>
    </>}
  </div>;
}

type Check = {
  id: string; repository: string; run_id: string; step: string; check: string; head: string; checkout_id: string;
  status: string; summary?: string; failed_tests?: string[]; source_ref?: string; evidence_ref?: string;
  created_at?: string; received_at?: string;
};
const modeLabels = { direct: "Direct", worker: "One worker", workflow: "Multi-role workflow" };
const labels = { tasks: "Tasks", files: "Files", tests: "Tests", risks: "Risks", questions: "Questions", steps: "Suggested steps" };
type Advice = {
  advice: Record<keyof typeof labels, string[]> & { mode: keyof typeof modeLabels; reason: string };
  version: string; head: string; tree: string; artifact_ref: { ref: string };
};

function Analysis({ scope, check, repair }: {
  scope: Scope; check?: Check; repair?: { source_thread: string; repair_id: string };
}) {
  const { t } = useUiPreferences();
  const settings = analysisSettings(scope);
  const selection = JSON.stringify(settings);
  const { run, busy, error } = useOperation(scope, selection);
  const [kind, choose] = useState(check ? "ci" : repair ? "history" : "impact");
  const [objective, edit] = useState(check ? "" : repair ? t("Does this repair apply to the current worktree?") : scope.draft);
  const [result, setResult] = useState<Advice>();
  useEffect(() => setResult(undefined), [selection]);
  const body = { ...settings, ...repair, kind, objective, check_id: check?.id, confirmed: true };
  const fields = Object.keys(labels) as (keyof typeof labels)[];
  const advice = result?.advice;
  async function apply() {
    if (!result || !advice || !await run("analyze", {
      ...body, verify_version: result.version, verify_ref: result.artifact_ref.ref,
    })) return;
    const text = [
      objective !== scope.draft && objective, check && "CI · " + check.id + " · " + check.evidence_ref,
      t(modeLabels[advice.mode]) + " · " + advice.reason,
      ...fields.filter(k => advice[k].length).map(k => t(labels[k]) + "\n- " + advice[k].join("\n- ")),
      t("Evidence") + " · " + result.artifact_ref.ref,
    ].filter(Boolean).join("\n\n");
    scope.onDraft(text);
  }
  return <div className="mb-ops-form">
    {!check && !repair && <>
      <div className="mb-ops-nav">{[["impact", "Change impact"], ["mode", "Execution mode"]].map(([key, label]) =>
        <button key={key} aria-pressed={kind === key} disabled={busy} onClick={() => { choose(key); setResult(undefined); }}>{t(label)}</button>)}</div>
      <label>{t("Proposed requirement or objective")}<textarea value={objective} maxLength={4000} rows={5} disabled={busy}
        onChange={e => { edit(e.target.value); setResult(undefined); }}/></label>
    </>}
    <AnalysisNotice selection={scope} error={error} />
    <button className="mb-ops-primary" disabled={busy || !canAnalyze(scope) || (!check && !objective.trim())}
      onClick={async () => {
        setResult(undefined);
        const next = await run<Advice>("analyze", body);
        if (next) setResult(next);
      }}>
      {t(busy ? "Working…" : check ? "Investigate CI result" : repair ? "Compare with current worktree" : "Analyze with Agent")}
    </button>
    {advice && result && <>
      <section><strong>{t(modeLabels[advice.mode])}</strong>
        <p>{advice.reason}</p>
        <code>{result.head.slice(0, 9)} · {result.tree.slice(0, 9)}</code>
      </section>
      {fields.filter(k => advice[k].length).map(k => <div key={k}><strong>{t(labels[k])}</strong>
        <ul>{advice[k].map((value, i) => <li key={i}>{value}</li>)}</ul></div>)}
      <small>{result.artifact_ref.ref}</small>
      <button disabled={busy} onClick={() => void apply()}>{t("Check version and add to draft")}</button>
    </>}
  </div>;
}

function Checks({ scope }: { scope: Scope }) {
  const { t } = useUiPreferences();
  const { run, busy, error } = useOperation(scope);
  const [items, setItems] = useState<Check[]>([]);
  const [created, setCreated] = useState<(Check & { callback_token: string })>();
  const [fields, setFields] = useState({ repository: "", run_id: "", step: "", check: "" });
  const names = { repository: "Repository (org/repo)", run_id: "CI run ID", step: "Waiting step", check: "Check name" };
  async function refresh() {
    const result = await run<{ items: Check[] }>("ci-list");
    if (result) setItems(result.items);
  }
  useEffect(() => { void refresh(); }, []);
  const path = created && "/api/projects/" + encodeURIComponent(scope.projectId) + "/main-bot/ci/" + created.id + "/result";
  const [copy, setCopy] = useState("");
  return <div className="mb-ops-form">
    <button disabled={busy} onClick={() => { void scope.onRefresh(); void refresh(); }}><RefreshCw size={14}/>{t("Refresh")}</button>
    <details><summary>{t("Wait for a CI check")}</summary>
      <div className="mb-ops-form">
        <code>HEAD · {scope.head || "—"}</code>
        {(Object.keys(names) as (keyof typeof names)[]).map(k => <label key={k}>{t(names[k])}
          <input value={fields[k]} disabled={busy} onChange={e => setFields({ ...fields, [k]: e.target.value })} />
        </label>)}
        <button disabled={busy || !scope.head || !Object.values(fields).every(s => s.trim())} onClick={async () => {
          const item = await run<Check & { callback_token: string }>("ci-wait", { ...fields, head: scope.head });
          if (item) { setCreated(item); setCopy(""); await refresh(); }
        }}>{t("Register this check")}</button>
        {created && <>
          <small>{t("Send the CI token only to the trusted runner. It expires after 24 hours and is shown once.")}</small>
          <code>POST {path}</code>
          <button onClick={async () => {
            try { await navigator.clipboard.writeText(created.callback_token); setCopy("Copied"); }
            catch { setCopy("Clipboard unavailable"); }
          }}><Clipboard size={14}/>{t(copy || "Copy X-ZF-CI-Token")}</button>
          {copy === "Clipboard unavailable" && <details>
            <summary>{t("Reveal token to copy manually")}</summary>
            <input readOnly aria-label="X-ZF-CI-Token" value={created.callback_token} onFocus={e => e.target.select()} />
          </details>}
          <button onClick={() => setCreated(undefined)}>{t("Forget token")}</button>
        </>}
      </div>
    </details>
    {error && <p role="alert">{error}</p>}
    {!error && !busy && !items.length && <small>{t("No CI checks for this conversation.")}</small>}
    {items.map(c => {
      const stale = c.head !== scope.head || c.checkout_id !== scope.checkoutId;
      const incomplete = c.status === "needs_evidence";
      const status = incomplete ? t("Evidence needed") : c.status === "waiting" ? t("Waiting for CI") : t(c.status);
      return <section key={c.id} className="mb-ci-check">
        <div className="mb-ci-heading">
          <strong>{c.repository} · {c.check}</strong>
          <span data-state={c.status}>{status}</span>
        </div>
        <code>{c.run_id} / {c.step} · {c.head.slice(0, 9)} {stale && t("Out of date")}</code>
        {c.created_at && <small>{t("Check registered")} · <time dateTime={c.created_at}>{formatDateTime(c.created_at)}</time></small>}
        {c.received_at && <small>{t("Result received")} · <time dateTime={c.received_at}>{formatDateTime(c.received_at)}</time></small>}
        {incomplete && !stale && <p className="mb-ci-help" role="status">
          {t("Resend the same check with both summary and source_ref, then refresh.")}
        </p>}
        {c.summary && <p>{c.summary}</p>}
        {c.failed_tests?.map((name, i) => <code key={i}>{name}</code>)}
        <small>{c.source_ref || c.evidence_ref}</small>
        {!stale && c.evidence_ref && c.status !== "passed" && <Analysis scope={scope} check={c}/>}
      </section>;
    })}
  </div>;
}

export function OperationsPanel(scope: Scope) {
  const { t } = useUiPreferences();
  const [tab, setTab] = useState<Section>("recovery");
  const key = JSON.stringify([scope.projectId, scope.threadId, scope.checkoutId]);
  return <section className="mb-surface-pane mb-operations" data-testid="mb-pane-operations">
    <nav className="mb-ops-nav" aria-label={t("Operations")}>
      {(Object.keys(sections) as Section[]).map(k => <button data-testid={"mb-ops-" + k} key={k} aria-pressed={tab === k}
        onClick={() => setTab(k)}>{t(sections[k])}</button>)}
    </nav>
    {tab === "recovery" ? <RecoveryPanel {...scope} />
      : tab === "evidence" ? <ProjectEvidence {...scope}
        compare={scope.checkoutId ? (thread, id) => <Analysis key={JSON.stringify([key, thread, id])}
          scope={scope} repair={{ source_thread: thread, repair_id: id }} /> : undefined} />
      : !scope.checkoutId ? <p>{t("Select a Git workspace first.")}</p>
      : tab === "handoff" ? <Handoff key={key} scope={scope} />
      : tab === "analysis" ? <Analysis key={key} scope={scope} />
      : tab === "ci" ? <Checks key={key} scope={scope} />
      : <BugRegression {...scope} />}
  </section>;
}

function WorkflowHandoff({ scope, view, onHandoff }: {
  scope: Scope; view: Transfer; onHandoff: (task: string) => void;
}) {
  const { t } = useUiPreferences();
  const [title, setTitle] = useState("");
  const [fix, setFix] = useState(false);
  const [files, setFiles] = useState<string[]>([]);
  const task = view.workflow_task;
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const drafts = view.files.filter(f => f.untracked);
  async function confirm() {
    if (!title.trim() || pending) return;
    setError("");
    setPending(true);
    try {
      const result = await postAction("task-escalate-from-l1", {
        thread_id: scope.threadId, checkout_id: scope.checkoutId, worktree_path: view.cwd,
        title: title.trim(), workflow_name: "IssueFlow", work_type: fix ? "bugfix" : "feat",
        handoff_version: view.version, include_untracked: files,
      }, scope.projectId);
      if (result.ok && result.task_id) {
        scope.onWorkflowHandoff(scope.threadId, result.task_id);
        onHandoff(result.task_id);
      } else {
        const detail = "detail" in result && typeof result.detail === "string" ? result.detail : "";
        setError(t(result.reason || detail || "Refresh the preview and check for active work before retrying."));
      }
    } catch {
      setError(t("Refresh the preview and check for active work before retrying."));
    } finally {
      setPending(false);
    }
  }
  if (task) return <section role="status">
    <strong>{t("Read-only after handoff")}</strong>
    <p><a href={`?page=task&project=${encodeURIComponent(scope.projectId)}&task=${encodeURIComponent(task)}`}>
      {t("View task")} · {task} →</a></p>
  </section>;
  return <section className="mb-workflow-handoff">
    <strong>{t("Continue in IssueFlow")}</strong>
    <small>{t("Create a task and make this chat read-only. Review and approval gates still apply.")}</small>
    {view.total_files > view.files.length ? <p>{t("Narrow the changes to preview every file.")}</p> : <>
      <label>{t("Task title")}<input disabled={pending} value={title} maxLength={240} onChange={e => setTitle(e.target.value)} /></label>
      <div role="group" aria-label={t("Task type")}>
        <button type="button" disabled={pending} aria-pressed={!fix} onClick={() => setFix(false)}>{t("Feature")}</button>
        <button type="button" disabled={pending} aria-pressed={fix} onClick={() => setFix(true)}>{t("Bug")}</button>
      </div>
      <small>{t("Tracked changes are included. Select any new files to share.")}</small>
      {drafts.map(f => <label key={f.path}>
        <input type="checkbox" disabled={pending} checked={files.includes(f.path)}
          onChange={e => setFiles(e.target.checked ? [...files, f.path] : files.filter(p => p !== f.path))} />
        {f.path}
      </label>)}
      <button className="mb-ops-primary" disabled={pending || !title.trim()} onClick={() => void confirm()}>
        {t("Confirm handoff")} · {view.files.length - drafts.length + files.length}
      </button>
      {error && <p role="alert">{error}</p>}
    </>}
  </section>;
}
