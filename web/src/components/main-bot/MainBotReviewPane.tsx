import { TurnDiffContext } from "./TurnDiffSummary";
import { formatDateTime } from "../../lib/uiPreferences.js";
import { useContext, useRef, useState } from "react";
import { Plus, Eye, Check, FileCode2, GitBranch, RefreshCw, Send, X } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { isCurrentNote, type ReviewView } from "./reviewModel";
import type { ReviewNote } from "./types";
import type { useReviewDiff } from "./useReviewDiff";

type Review = ReturnType<typeof useReviewDiff>;
interface Props {
  review: Review;
  notes: ReviewNote[];
  onAdd: (note: Omit<ReviewNote, "id" | "createdAt">) => void;
  onRemove: (id: string) => void;
  onAttach: () => void;
  onAttachFile: (path: string) => void;
}

const short = (value = "") => value.slice(0, 8);

export function IndependentTests({ review, view }: { review: Review; view: ReviewView }) {
  const { t } = useUiPreferences();
  const [selection, setSelection] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ key: string; id: string } | null>(null);
  const test = view.tests.find((item) => item.path === selection) || view.tests[0];

  async function runTest() {
    if (!test || busy) return;
    const body = {
      checkout_id: view.checkout_id, tree: view.workspace_tree, head: view.head, ...test, confirmed: true,
    };
    const key = JSON.stringify(body);
    if (pending.current?.key !== key) {
      pending.current = { key, id: crypto.getRandomValues(new Uint32Array(4)).join("-") };
    }
    setBusy(true);
    setNotice("");
    try {
      await mbFetch(review.projectId, `${review.path}/checks`, {
        method: "POST", body: { ...body, request_id: pending.current.id },
      });
      pending.current = null;
    } catch (err) {
      setNotice(err instanceof Error ? err.message : t("Check the result before retrying."));
    } finally {
      await review.loadDiff();
      setBusy(false);
    }
  }

  return (
    <section className="mb-regression" data-testid="mb-review-checks">
      <div className="mb-pane-toolbar">
        <strong>{t("Independent tests")}</strong>
        <span className="mono" title={view.workspace_tree}>{t("Current worktree")} · {short(view.workspace_tree)}</span>
      </div>
      {test ? <>
        <select className="mb-inline-input" aria-label={t("Regression test")} value={test.path}
          disabled={busy} onChange={(event) => setSelection(event.target.value)}>
          {view.tests.map((item) => <option value={item.path} key={item.path}>{item.path}</option>)}
        </select>
        <code className="mono">{test.command}</code>
        <div className="mb-pane-toolbar">
          <small>{t("Runs project code on this host and may change files.")}</small>
          <button type="button" className="mb-btn-ghost mb-btn-sm" data-testid="mb-run-review-test"
            onClick={() => void runTest()} disabled={busy || review.loading}>
            {busy ? t("Running…") : t("Confirm and run test")}
          </button>
        </div>
      </> : <span className="mb-muted">{t("No Node or pytest test files found.")}</span>}
      {notice && <div role="alert">{notice}</div>}
      {view.checks.length === 0 && <span className="mb-muted">{t("No independent results yet.")}</span>}
      {view.checks.map((check) => {
        const failed = view.checks.find((item) => item.id === check.previous_failure_id);
        return (
          <details key={check.id} className="mb-regression-result" data-testid="mb-review-check">
            <summary>
              <strong className={check.stale ? "mb-muted" : check.status === "passed" ? "mb-stat-add" : "mb-stat-del"}>
                {t(check.status)}{check.stale && ` · ${t("Stale")}`}
              </strong>{" "}
              {check.path} · <code title={check.tree}>{short(check.tree)}</code>
            </summary>
            <p>{formatDateTime(check.created_at)} · HEAD {short(check.head)}</p>
            <code>{check.command}</code>
            <pre className="mb-code-block mono">{check.summary}</pre>
            {check.artifact_ref && <small className="mono" title={check.digest}>{check.artifact_ref}</small>}
            {failed && <button className="mb-btn-ghost mb-btn-sm" type="button"
              onClick={() => review.select(`check:${check.id}`)}>
              {t("View repair diff")} · {short(failed.tree)} → {short(check.tree)}
            </button>}
          </details>
        );
      })}
    </section>
  );
}

function Lines({ review, view, onAdd }: Pick<Props, "review" | "onAdd"> & { view: ReviewView }) {
  const { t } = useUiPreferences();
  const [selected, setSelected] = useState<number>();
  const [draft, setDraft] = useState("");
  return (
    <div className="mb-diff-code" data-testid="mb-diff-viewer">
      {view.rows.map((row, index) => {
        const { side, lineNumber } = row;
        if (!side || !lineNumber) {
          return <div key={index} className={`mono ${row.kind === "header" ? "mb-diff-file-header" : "mb-diff-hunk"}`}>
            {row.text}
          </div>;
        }
        const editing = selected === index;
        const label = `${row.file} · ${t(side === "old" ? "Old" : "New")} ${lineNumber}`;
        return (
          <div key={index}>
            <button type="button" className={`mb-diff-line kind-${row.kind} ${editing ? "is-selected" : ""}`}
              data-testid={`mb-diff-line-${row.kind}`} data-side={side} title={label} aria-label={`${label} ${row.text}`}
              onClick={() => { setSelected(editing ? undefined : index); setDraft(""); }} disabled={view.stale}>
              <span className="mb-diff-ln mono">{lineNumber}</span>
              <span className="mb-diff-txt mono">{row.text}</span>
            </button>
            {editing && <form className="mb-diff-note-editor" onSubmit={(event) => {
              event.preventDefault();
              if (!draft.trim() || view.stale) return;
              onAdd({
                projectId: review.projectId, threadId: review.threadId, checkoutId: view.checkout_id,
                checkpointId: view.checkpoint_id, checkId: view.check_id, head: view.head,
                baseTree: view.base_tree, targetTree: view.target_tree, side,
                file: row.file, lineNumber, lineText: row.text, note: draft.trim(),
              });
              setSelected(undefined);
            }}>
              <input autoFocus className="mb-inline-input" data-testid="mb-diff-note-input" aria-label={label}
                placeholder={label} value={draft} onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Escape") setSelected(undefined); }} />
              <button type="submit" className="mb-btn-primary mb-btn-sm" data-testid="mb-diff-note-save-btn"
                disabled={!draft.trim() || view.stale}><Check size={12} />{t("Add")}</button>
            </form>}
          </div>
        );
      })}
    </div>
  );
}

export function MainBotReviewPane({ review, notes, onAdd, onRemove, onAttach, onAttachFile }: Props) {
  const workspace = useContext(TurnDiffContext)?.files;
  const { t } = useUiPreferences();
  const { diff: view, loading, selected, select, error } = review;
  const stale = notes.some((note) => !isCurrentNote(note, review.projectId, review.threadId, view));
  return (
    <>
      <div className="mb-pane-toolbar mb-review-toolbar">
        <select className="mb-inline-input" aria-label={t("Review changes")} data-testid="mb-review-scope"
          value={selected} onChange={(event) => select(event.target.value)}>
          <option value="">{t("All changes since HEAD")}</option>
          {view?.turns.map((turn) => <option key={turn.checkpoint_id} value={turn.checkpoint_id}>
            {t("Turn")} {short(turn.turn_id)} · {turn.title}
          </option>)}
          {selected.startsWith("check:") && <option value={selected}>{t("Repair diff")}</option>}
        </select>
        <button type="button" className="mb-btn-ghost mb-btn-sm" data-testid="mb-review-refresh"
          disabled={loading || !review.checkoutId} onClick={() => void review.loadDiff()}>
          <RefreshCw size={12} className={loading ? "mb-spin" : ""} />{t("Refresh")}
        </button>
      </div>
      {!review.checkoutId && <p>{t("Select a Git workspace first.")}</p>}
      {error && <div className="mb-notice-strip" role="alert">{error}
        {selected && <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={() => select("")}>
          {t("All changes since HEAD")}
        </button>}
      </div>}
      {view && <>
        <div className="mb-diff-summary-meta">
          <span className="mono mb-branch-chip"><GitBranch size={12} />{view.branch}</span>
          <span className="mono" title={`${view.base_tree} → ${view.target_tree}`}>
            {short(view.base_tree)} → {short(view.target_tree)}
          </span>
          <span className="mb-stat-add">+{view.additions}</span>
          <span className="mb-stat-del">-{view.deletions}</span>
        </div>
        {(view.stale || stale) && <div className="mb-notice-strip" role="alert">
          {t("Review version changed. Refresh the diff and reselect the lines.")}
          {view.stale && <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={() => select("")}>
            {t("All changes since HEAD")}
          </button>}
        </div>}
        {notes.length > 0 && <div className="mb-review-notes-banner" data-testid="mb-review-notes-banner">
          {notes.map((note) => <div className="mb-review-note-chip" key={note.id}>
            <span className="mono" title={note.lineText}>
              {note.file} · {t(note.side === "old" ? "Old" : "New")} {note.lineNumber}
            </span>
            <span className="mb-review-note-text" title={note.note}>{note.note}</span>
            <button type="button" className="mb-icon-btn" aria-label={t("Remove review note")}
              onClick={() => onRemove(note.id)}><X size={11} /></button>
          </div>)}
          <button type="button" className="mb-btn-primary mb-btn-sm" data-testid="mb-send-review-notes-btn"
            disabled={loading || stale} onClick={onAttach}>
            <Send size={12} />{t("Attach repair request")} ({notes.length})
          </button>
        </div>}
        <IndependentTests review={review} view={view} />
        {view.files.length > 0 && <div className="mb-diff-files-strip">
          {view.files.map((file) => <span key={file.path} className="mb-reviewed-file">
            <button type="button" className="mb-diff-file-pill" title={t("View changes")}
              onClick={e => workspace?.open({ path: file.path, comparison: selected, tree: view.target_tree,
                blob: file.preview_blob, mode: "diff" }, e.detail >= 2)}>
              <FileCode2 size={12} /><span className="mono">{file.path}</span>
              <span className="mb-stat-add">+{file.additions}</span>
              <span className="mb-stat-del">-{file.deletions}</span>
            </button>
            {file.preview_blob && !view.stale && <button type="button" data-testid="mb-project-preview"
              className="mb-btn-ghost mb-btn-sm" onClick={e => workspace?.open({ path: file.path,
                comparison: selected, tree: view.target_tree, blob: file.preview_blob, mode: "preview" }, e.detail >= 2)}>
              <Eye size={14} />{t("Preview")}
            </button>}
            <button type="button" className="mb-icon-btn" aria-label={t("Attach file") + " " + file.path}
              title={t("Attach file")} onClick={() => onAttachFile(file.path)}><Plus size={14} /></button>
          </span>)}
        </div>}
        {view.truncated && <div role="status">{t("Only part of this diff is shown.")}</div>}
        {view.rows.length > 0 ? <>
          {!view.stale && <p className="mb-pane-hint">{t("Select a line to request a repair.")}</p>}
          <Lines key={JSON.stringify([selected, view.base_tree, view.target_tree, view.head])}
            review={review} view={view} onAdd={onAdd} />
        </> : !view.truncated && <p className="mb-empty-note">{t("No changes in this comparison.")}</p>}
      </>}
    </>
  );
}
