import { formatDateTime } from "../../lib/uiPreferences.js";
import { type ReactNode, useEffect, useState } from "react";
import { ArrowUpRight, RefreshCw, Search } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import "./ProjectEvidence.css";

interface Props {
  projectId: string;
  threadId: string;
  onThread: (threadId: string) => void;
  compare?: (threadId: string, checkId: string) => ReactNode;
}

const modes = {
  issue: "Issue or PR", history: "Past checks", worktrees: "Cleanup preview", memory: "Project memory",
};
type Mode = keyof typeof modes;
const reasons: Record<string, string> = {
  protected: "Primary or target checkout", locked: "Locked in Git", identity: "Ownership uncertain",
  occupancy: "Could not verify active users", active: "Active task or session", unmerged: "Merge not proven",
  changes: "Uncommitted files", ignored: "Ignored files need review", archive: "Missing or invalid archive",
  processes: "Process or lease detected", unavailable: "Inspection incomplete",
};
type Environment = Record<string, string>;
interface Check {
  id: string; created_at: string; command?: string; path?: string; tree?: string; head?: string;
  status: string; verified?: boolean; needs_recheck?: boolean; previous_failure_id?: string;
  branch?: string; digest?: string; artifact_ref?: string; output?: string; truncated?: boolean;
  environment?: Environment; current_environment?: Environment; exit_code?: number;
  repair_diff?: string; diff_truncated?: boolean;
}
interface Execution {
  source: "turn" | "worker"; id: string; turn_id?: string; dispatch_id?: string; task_id: string;
  actor: string; status: string; created_at: string; workdir: string; branch: string; missing: boolean;
  tree?: string; head: string; summary?: string; checkout_id?: string;
}
interface Worktree {
  id: string; branch: string; path: string; head: string; merged: boolean; candidate: boolean;
  archive: string; reasons: string[]; changes: string[]; owners: string[]; processes: string[];
}
interface Results {
  current?: { link: string; has_link: boolean; digest: string };
  threads?: { thread_id: string; title: string; archived: boolean; link: string; checks: Check[]; executions: Execution[] }[];
  mentions?: { thread_id: string; message_id: string; snippet: string; created_at: string; role: string }[];
  target_branch?: string; target_head?: string; worktrees?: Worktree[]; unavailable?: boolean;
  sources?: { source: string; digest: string; truncated: boolean; text: string }[];
}
const short = (value?: string) => value?.slice(0, 9) || "—";
const date = (value: string) => formatDateTime(value);
const env = (values?: Environment) => Object.entries(values || {}).map(([k, v]) => k + " " + v).join(" · ") || "—";

function CheckResult({ check, previous, children }: { check: Check; previous?: Check; children?: ReactNode }) {
  const { t } = useUiPreferences();
  const valid = check.verified && !check.needs_recheck;
  return <details data-testid="mb-evidence-check">
    <summary>
      <strong className={valid ? "mb-stat-add" : check.status === "failed" ? "mb-stat-del" : undefined}>
        {t(check.verified ? "Verified at this version" : check.status === "failed" ? "Failed attempt" : "Unverified")}
      </strong>{" "}{check.verified && check.needs_recheck && <b> · {t("Recheck required")}</b>}
      <div>{check.path} · {short(check.tree)} · {date(check.created_at)}</div>
    </summary>
    {check.command ? <>
      <code>{check.command}</code>
      <div>{check.branch} · HEAD {check.head} · {t("Tree")} {check.tree}</div>
      <div>{t("Test environment")} · {env(check.environment)}</div>
      {check.needs_recheck && check.verified && <div>{t("Current environment")} · {env(check.current_environment)}</div>}
      {previous?.status === "failed" && <div>{t("Previous failure")} · {short(previous.tree)} → {short(check.tree)}</div>}
      {check.repair_diff && <details><summary>{t("View repair diff")}</summary>
        {check.diff_truncated && <small>{t("Diff truncated")}</small>}
        <pre className="mb-code-block mono">{check.repair_diff}</pre>
      </details>}
      {check.repair_diff && check.verified && previous?.status === "failed" && children}
      <div>{t("Exit code")} {check.exit_code ?? "—"} · {check.artifact_ref}</div>
      <small>{check.digest}</small>
      {check.truncated && <small>{t("Showing the end of the output")}</small>}
      <pre className="mb-code-block mono">{check.output}</pre>
    </> : <small>{t("Original proof unavailable")}</small>}
  </details>;
}

function WorktreePreview({ results }: { results: Results }) {
  const { t } = useUiPreferences();
  return <>
    <small>{t("Read-only preview. No worktree or branch will be removed.")}</small>
    {results.unavailable ? <div role="alert">{t("Inspection incomplete")}</div>
      : <div>{t("Merge target")} · {results.target_branch} · <code title={results.target_head}>{short(results.target_head)}</code></div>}
    {results.worktrees?.map((tree) => <article key={tree.id} data-testid="mb-evidence-tree">
      <header>
        <strong>{tree.branch || short(tree.head)}</strong>
        <strong className={tree.candidate ? "mb-stat-add" : "mb-muted"}>{t(tree.candidate ? "Candidate" : "Keep")}</strong>
      </header>
      <small>{tree.path}</small>
      <div>{t(tree.merged ? "Ancestor confirmed" : "Merge not proven")} · <code title={tree.head}>{short(tree.head)}</code></div>
      {tree.reasons.length > 0 && <div>{tree.reasons.map((reason) => t(reasons[reason] || reason)).join(" · ")}</div>}
      {(tree.owners.length > 0 || tree.processes.length > 0) && <code>{[...tree.owners, ...tree.processes].join(" · ")}</code>}
      {tree.changes.length > 0 && <pre className="mb-code-block mono">{tree.changes.join("\n")}</pre>}
      {tree.archive && <small>{t("Verified archive")} · {tree.archive}</small>}
    </article>)}
  </>;
}

function EvidenceSearch({ projectId, threadId, onThread, compare, kind }: Props & { kind: Mode }) {
  const { t } = useUiPreferences();
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [archived, setArchived] = useState(false);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<Results>({});
  const isSearch = kind === "issue" || kind === "history";
  const current = results.current;
  const placeholder = kind === "issue" ? "Issue number, key or full PR URL" : "What fixed the Docker browser startup failure?";
  const refresh = () => setRevision((value) => value + 1);
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ kind, q: query, thread_id: threadId, include_archived: String(archived) });
    setLoading(true);
    setResults({});
    setError("");
    setConfirm(false);
    void mbFetch<Results>(projectId, "/evidence?" + params, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setResults(data); })
      .catch((reason) => { if (!controller.signal.aborted) setError(String(reason.message)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [projectId, threadId, kind, query, archived, revision]);

  async function link() {
    if (!current || !query || query !== input.trim() || saving || loading) return;
    if (current.has_link && !confirm) {
      setConfirm(true);
      return;
    }
    setSaving(true);
    try {
      const linked_issue = /^https?:/i.test(query) ? { url: query } : { id: query };
      await mbFetch(projectId, "/threads/" + encodeURIComponent(threadId), {
        method: "PATCH", body: { linked_issue, expected_link_digest: current.digest },
      });
      refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setConfirm(false);
    } finally {
      setSaving(false);
    }
  }

  return <>
    {isSearch ? <form onSubmit={(event) => { event.preventDefault(); setQuery(input.trim()); refresh(); }}>
      <div className="mb-evidence-line">
        <input className="mb-inline-input" data-testid="mb-evidence-query" value={input} disabled={saving}
          maxLength={400} placeholder={t(placeholder)} aria-label={t(placeholder)}
          onChange={(event) => { setInput(event.target.value); setConfirm(false); }} />
        <button type="submit" className="mb-btn-primary mb-btn-sm" disabled={saving || !input.trim()}
          aria-label={t("Search")} data-testid="mb-evidence-submit"><Search size={15} /></button>
      </div>
      <label><input type="checkbox" checked={archived} disabled={saving}
        onChange={(event) => setArchived(event.target.checked)} /> {t("Include archived threads")}</label>
    </form> : <header><strong>{t(modes[kind])}</strong>
      <button className="mb-btn-ghost mb-btn-xs" type="button" disabled={loading} onClick={refresh} aria-label={t("Refresh")}>
        <RefreshCw size={14} />
      </button></header>}
    {error && <div role="alert">{t(error)}</div>}
    {loading ? <small role="status">{t("Refreshing")}…</small> : <>
      {kind === "issue" && current && <section>
        <small>{t("Current thread link")} · {current.link || (current.has_link ? t("Other reference") : "—")}</small>
        {query && query === input.trim() && current.link !== query && <>
          {confirm && <div>{current.link || t("Other reference")} → {query}</div>}
          <div className="mb-evidence-line">
            <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={saving} onClick={() => void link()}
              data-testid="mb-evidence-link">{t(confirm ? "Confirm replacement" : "Link this thread")}</button>
            {confirm && <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={saving}
              onClick={() => setConfirm(false)}>{t("Cancel")}</button>}
          </div>
        </>}
      </section>}
      {query && results.threads && <>
        <strong>{t(kind === "issue" ? "Explicit links" : "Related threads")} · {results.threads.length}</strong>
        {results.threads.map((thread) => <article key={thread.thread_id} data-testid="mb-evidence-thread">
          <header>
            <strong>{thread.title || thread.thread_id} {thread.archived && "· " + t("Archived")}</strong>
            <button type="button" className="mb-btn-ghost mb-btn-xs" onClick={() => onThread(thread.thread_id)}
              aria-label={t("Open thread")}><ArrowUpRight size={15} /></button>
          </header>
          <small>{thread.thread_id} · {thread.link}</small>
          {thread.executions.map((run) => <details key={run.id}>
            <summary>{run.task_id || run.actor} · {run.branch} · {short(run.tree || run.head)}
              {run.missing && " · " + t("Worktree missing or unregistered")}</summary>
            <div>{run.actor} · {t(run.status)} · {date(run.created_at)}</div>
            <div>{run.workdir}</div>
            <code>HEAD {run.head || "—"} {run.tree && " · " + t("Tree") + " " + run.tree}</code>
            <small>{run.source} · {run.turn_id || run.dispatch_id} · {run.id}</small>
            {run.summary && <div>{run.summary}</div>}
          </details>)}
          <strong>{t("Independent tests")} · {thread.checks.length}</strong>
          {!thread.checks.length && <small>{t("Unverified")}</small>}
          {thread.checks.map((check) => <CheckResult key={check.id} check={check}
            previous={thread.checks.find((item) => item.id === check.previous_failure_id)}>
            {compare?.(thread.thread_id, check.id)}
          </CheckResult>)}
        </article>)}
        <strong>{t("Chat mentions · unverified")} · {results.mentions?.length || 0}</strong>
        {results.mentions?.map((mention) => <article key={mention.message_id} data-testid="mb-evidence-mention">
          <header><small>{mention.thread_id} · {mention.role} · {date(mention.created_at)}</small>
            <button type="button" className="mb-btn-ghost mb-btn-xs" onClick={() => onThread(mention.thread_id)}
              aria-label={t("Open thread")}><ArrowUpRight size={15} /></button>
          </header>
          <div>{mention.snippet}</div>
        </article>)}
      </>}
      {kind === "worktrees" && !error && <WorktreePreview results={results} />}
      {kind === "memory" && results.sources && <>
        <small>{t("New chats use these redacted excerpts as references.")}</small>
        {!results.sources.length && <small>{t("No project notes found")}</small>}
        {results.sources.map((source) => <article key={source.source}>
          <header><strong>{source.source}</strong><small>{source.text.length} {t("characters")}</small></header>
          {source.truncated && <small>{t("Excerpt truncated")}</small>}
          <pre className="mb-code-block mono">{source.text}</pre>
          <small>SHA-256 · {source.digest}</small>
        </article>)}
      </>}
    </>}
  </>;
}

export function ProjectEvidence(props: Props) {
  const { t } = useUiPreferences();
  const [kind, setKind] = useState<Mode>("issue");
  return <div className="mb-evidence" data-testid="mb-evidence">
    <nav>{(Object.keys(modes) as Mode[]).map((mode) => <button type="button" key={mode}
      className={(kind === mode ? "mb-btn-primary" : "mb-btn-ghost") + " mb-btn-xs"}
      data-testid={"mb-evidence-" + mode} aria-pressed={kind === mode}
      onClick={() => setKind(mode)}>{t(modes[mode])}</button>)}</nav>
    <EvidenceSearch key={JSON.stringify([props.projectId, props.threadId, kind])} {...props} kind={kind} />
  </div>;
}
