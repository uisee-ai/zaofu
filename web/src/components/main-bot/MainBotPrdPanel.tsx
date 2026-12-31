import { lightLimitMessage } from "../FullPrdReview";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FilePlus2,
  FileText,
  GitBranch,
  Maximize2,
  MessageSquarePlus,
  RefreshCw,
} from "lucide-react";
import {
  approveMainBotPrd,
  getMainBotPrdPreview,
  getMainBotThreadPrds,
  publishMainBotPrd,
  withdrawMainBotPrd,
  type MainBotPrdApproveResult,
  type MainBotPrdPreviewDoc,
  type MainBotThreadPrdList,
} from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { resolvedLanguage } from "../../lib/uiPreferences";
import { PrdFocusReader, PrdReadingDialog } from "../prd/PrdFocusReader";
import type { PrdReply } from "./useChatPanels";
import type { PrdQuote } from "../prd/prdReadingModel";
import type { PrdAudienceView, PrdViewIndex } from "../channel/prdMarkdownViews";
import { PrdDocumentReader } from "../prd/PrdDocumentReader";

interface MainBotPrdPanelProps {
  projectId: string;
  conversationId: string;
  threadId: string;
  observedList?: MainBotThreadPrdList;
  initialRevision?: number;
  initialReply?: PrdReply;
  initialView?: "full" | "diff";
  onClose?: () => void;
  onPrdApproved: (result: MainBotPrdApproveResult) => Promise<void>;
  onRequestRevision: (title: string, revision: number, sourcePath: string, quote?: PrdQuote) => void;
  onListUpdated?: (list: MainBotThreadPrdList) => void;
}

export function MainBotPrdPanel({
  projectId,
  conversationId,
  threadId,
  onPrdApproved,
  observedList,
  initialRevision,
  initialReply,
  initialView,
  onClose,
  onRequestRevision,
  onListUpdated,
}: MainBotPrdPanelProps) {
  const { t, preferences } = useUiPreferences();
  const zh = resolvedLanguage(preferences) === "zh-CN";
  const [focused, setFocused] = useState(!!initialRevision);
  const [confirmWithdrawal, setConfirmWithdrawal] = useState(false);
  const [revise, setRevise] = useState(false);
  const publication = useRef<{ signature: string; id: string }>();
  const generation = useRef(0);
  const mounted = useRef(false);
  const [list, setList] = useState<MainBotThreadPrdList | null>(null);
  const [selectedRev, setSelectedRev] = useState(initialRevision ?? 0);
  const [preview, setPreview] = useState<MainBotPrdPreviewDoc | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Optional inline draft publish box
  const [sourceTurn, setSourceTurn] = useState(initialReply?.turnId);
  const [draftOpen, setDraftOpen] = useState(!!initialReply);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftPath, setDraftPath] = useState("");
  const [draftMarkdown, setDraftMarkdown] = useState(initialReply?.markdown ?? "");

  const loadList = useCallback(async () => {
    if (!projectId || !threadId) return;
    const current = ++generation.current;
    setConfirmWithdrawal(false);
    setLoading(true);
    setError("");
    try {
      const data = await getMainBotThreadPrds(projectId, threadId);
      if (!mounted.current || current !== generation.current) return;
      if (data.project_id !== projectId || data.thread_id !== threadId) {
        throw new Error(t("PRD version changed. Refresh and review again."));
      }
      setList(data);
      onListUpdated?.(data);
      setSelectedRev(cur => cur || data.latest_revision);
    } catch (err) {
      if (current !== generation.current) return;
      setList(null);
      setPreview(null);
      setError(err instanceof Error ? err.message : "Failed to load PRD list");
    } finally {
      if (current === generation.current) setLoading(false);
    }
  }, [projectId, threadId, onListUpdated, t]);

  useEffect(() => {
    mounted.current = true;
    void loadList();
    return () => { mounted.current = false; generation.current++; };
  }, [loadList]);

  const activeRevSummary = list?.revisions.find(r => r.revision === selectedRev);
  const stale = t("PRD version changed. Refresh and review again.");
  const observed = observedList?.revisions.find(r => r.revision === selectedRev);
  // A newer event invalidates the decision, but never replaces the document being read.
  const changed = !!list && !!onListUpdated && (
    !observedList || observedList.project_id !== projectId || observedList.thread_id !== threadId
    || observedList.latest_revision !== list.latest_revision
    || observed?.artifact_digest !== activeRevSummary?.artifact_digest
    || observed?.artifact_ref !== activeRevSummary?.artifact_ref
    || observed?.approval_state !== activeRevSummary?.approval_state
  );
  const mayRevise = activeRevSummary && !activeRevSummary.withdrawn && selectedRev === list?.latest_revision;

  useEffect(() => {
    setPreview(null);
    if (!projectId || !threadId || !activeRevSummary) return;
    let cancelled = false;
    setError("");
    void getMainBotPrdPreview(
      projectId,
      threadId,
      activeRevSummary.revision,
      activeRevSummary.artifact_digest,
    )
      .then((doc) => {
        if (cancelled) return;
        if (doc.project_id !== projectId || doc.thread_id !== threadId || doc.revision !== activeRevSummary.revision
          || doc.artifact_ref !== activeRevSummary.artifact_ref || doc.artifact_digest !== activeRevSummary.artifact_digest) {
          throw new Error(t("PRD version changed. Refresh and review again."));
        }
        setPreview(doc);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to verify PRD preview");
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, threadId, activeRevSummary, t]);

  const publish = async (path?: string) => {
    if (busyAction || loading || (revise && (changed || !mayRevise))) return;
    const payload = {
      title: path ? undefined : draftTitle.trim() || undefined,
      source_path: path || draftPath.trim() || undefined,
      markdown: path ? undefined : draftMarkdown.trim() || undefined,
      conversation_id: conversationId,
      turn_id: path ? undefined : sourceTurn,
      ...(!path && revise && activeRevSummary ? {
        revises_revision: activeRevSummary.revision,
        revises_digest: activeRevSummary.artifact_digest,
      } : {}),
    };
    const signature = JSON.stringify(payload);
    if (publication.current?.signature !== signature) {
      publication.current = { signature, id: crypto.randomUUID?.() ?? Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-") };
    }
    setBusyAction(path ? `publish:${path}` : "publish-inline");
    setError("");
    setNotice("");
    try {
      const pub = await publishMainBotPrd(projectId, threadId, {
        ...payload, idempotency_key: publication.current.id,
      });
      if (!pub.ok || !pub.revision) throw new Error(stale);
      publication.current = undefined;
      if (!path) {
        if (sourceTurn) setFocused(true);
        setSourceTurn(undefined);
        setDraftOpen(false);
        setDraftTitle("");
        setDraftPath("");
        setDraftMarkdown("");
        setRevise(false);
      }
      setSelectedRev(pub.revision);
      setNotice(zh ? `已登记 PRD v${pub.revision}` : `Published PRD v${pub.revision}`);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish PRD");
    } finally {
      setBusyAction("");
    }
  };

  const canApprove = !error && !changed && !busyAction && !loading && !!mayRevise && preview?.approval_state === "draft"
    && preview.revision === preview.latest_revision && list?.latest_revision === preview.revision
    && selectedRev === preview.revision && activeRevSummary?.revision === preview.revision && activeRevSummary.approval_state === "draft"
    && activeRevSummary.artifact_digest === preview.artifact_digest;
  const handleApprove = async () => {
    if (!preview || !canApprove) return;
    setBusyAction("approve");
    setError("");
    setNotice("");
    try {
      const res = await approveMainBotPrd(projectId, threadId, {
        revision: preview.revision,
        artifact_ref: preview.artifact_ref,
        artifact_digest: preview.artifact_digest,
        conversation_id: conversationId,
        auto_match_workflow: true,
      });
      if (!res.ok || res.revision !== preview.revision || res.artifact_ref !== preview.artifact_ref
        || res.artifact_digest !== preview.artifact_digest || !res.approval_event_id) {
        throw new Error(t("PRD version changed. Refresh and review again."));
      }
      setPreview((cur) =>
        cur && cur.revision === res.revision
          ? {
              ...cur,
              approval_state: "approved",
              approval: {
                approval_event_id: res.approval_event_id,
                task_id: res.task_id,
                workflow_plan_event_id: res.workflow_plan_event_id,
              },
            }
          : cur,
      );
      setNotice(
        res.matched_routes?.length
          ? `Approved PRD v${res.revision} (${res.task_id}) — matched ${res.matched_routes.length} workflow route(s)`
          : `Approved PRD v${res.revision} (${res.task_id})`,
      );
      await loadList();
      if (mounted.current) await onPrdApproved(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to approve PRD");
    } finally {
      setBusyAction("");
    }
  };

  const withdraw = async () => {
    if (!preview || !canApprove || !activeRevSummary?.withdrawable) return;
    setBusyAction("withdraw");
    setError("");
    setNotice("");
    try {
      const res = await withdrawMainBotPrd(projectId, threadId, {
        conversation_id: conversationId, revision: preview.revision,
        artifact_ref: preview.artifact_ref, artifact_digest: preview.artifact_digest,
      });
      if (!res.ok || res.revision !== preview.revision || res.status !== "withdrawn") throw new Error(stale);
      setNotice(zh ? `已撤回 v${res.revision}，之前的方案须重新核对。` :
        `Withdrew v${res.revision}. Review the prior plan again before starting.`);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Withdrawal failed");
    } finally {
      setBusyAction("");
      setConfirmWithdrawal(false);
    }
  };

  function closeReader() {
    if (busyAction) return;
    setConfirmWithdrawal(false);
    if (initialRevision && onClose) onClose();
    else setFocused(false);
  }

  const status = (state: string) => zh && state === "withdrawn" ? "已撤回" : t(state);
  const blocked = !!busyAction || loading;
  const usable = preview && preview.revision === selectedRev && activeRevSummary?.artifact_digest === preview.artifact_digest;
  const badge = usable && <span className={`mb-prd-status-pill is-${preview.approval_state}`} data-testid="mb-prd-status-badge">
    v{preview.revision} · {status(preview.approval_state)}
  </span>;
  const refresh = <button type="button" className="mb-icon-btn" title={t("Refresh PRD list")}
    aria-label={t("Refresh PRD list")} disabled={blocked} onClick={() => void loadList()}><RefreshCw size={14} /></button>;
  const revisions = list && list.revisions.length > 1 && (
    <select id="mb-prd-rev-select" className="mb-select" disabled={blocked || draftOpen} aria-label={t("Revision")}
      value={selectedRev} onChange={event => {
        setSelectedRev(Number(event.target.value));
        setConfirmWithdrawal(false);
        setNotice("");
      }}>
      {[...list.revisions].reverse().map(r => <option key={r.revision} value={r.revision}>
        {focused && badge && selectedRev === r.revision ? r.title : `v${r.revision} · ${r.title} (${status(r.approval_state)})`}
      </option>)}
    </select>
  );
  const feedback = <>
    {notice && <div className="mb-receipt-banner" role="status"><CheckCircle2 size={13} />{notice}</div>}
    {(error || (list && !!selectedRev && !activeRevSummary) || changed) && <div className="mb-interaction-error" role="alert">
      <AlertTriangle size={13} /> {error || stale}
    </div>}
  </>;

  if (focused) return <PrdReadingDialog onBack={closeReader}>
    <div className="prd-focus-meta">
      {badge}
      {revisions || <strong>{preview?.title || t("PRD preview")}</strong>}
      {refresh}
    </div>
    {feedback}
    {usable ? <>
      <PrdFocusReader key={preview.artifact_digest} doc={preview} conversationId={conversationId} initialView={initialView}
        changeSummary={activeRevSummary?.changes}
        busy={blocked || changed || !mayRevise}
        onQuote={quote => onRequestRevision(preview.title, preview.revision, preview.source_path, quote)} />
      <div className="prd-focus-actions">
        {confirmWithdrawal ? <>
          <span>{zh ? `撤回 PRD v${selectedRev}？历史记录将保留。` : `Withdraw PRD v${selectedRev}? History will be retained.`}</span>
          <button type="button" disabled={blocked} onClick={() => setConfirmWithdrawal(false)}>{t("Cancel")}</button>
          <button type="button" data-testid="prd-confirm-withdraw" className="prd-withdraw" disabled={!canApprove}
            onClick={() => void withdraw()}>{zh ? "确认撤回" : "Confirm withdrawal"}</button>
        </> : <>
          <span>{preview.approval_state === "draft"
            ? zh ? "确认后会匹配工作流，尚不执行" : "Confirming matches a workflow without starting it."
            : zh ? "只读版本" : "Read-only revision"}</span>
          {activeRevSummary?.withdrawable && <button type="button" className="prd-withdraw" data-testid="prd-withdraw"
            disabled={!canApprove} onClick={() => setConfirmWithdrawal(true)}>{zh ? "撤回草稿" : "Withdraw draft"}</button>}
          {mayRevise &&
            <button type="button" disabled={blocked || changed} data-testid="mb-prd-request-revision-btn"
              onClick={() => onRequestRevision(preview.title, preview.revision, preview.source_path)}>
              <MessageSquarePlus size={14} /> {t("Request changes")}
            </button>}
          <button type="button" data-testid="mb-prd-approve-btn" disabled={!canApprove} className="mb-btn-primary"
            onClick={() => void handleApprove()}>
            <GitBranch size={14} />
            {busyAction === "approve" ? t("Approving…") : activeRevSummary?.approval || preview.approval_state === "approved"
              ? t("Approval recorded") : zh ? "确认需求并匹配" : "Confirm & match"}
          </button>
        </>}
      </div>
    </> : !error && (!list || activeRevSummary) && <div className="mb-empty-surface">{t("Loading…")}</div>}
  </PrdReadingDialog>;

  return (
    <div className="mb-surface-panel mb-prd-panel" data-testid="mb-prd-panel">
      <div className="mb-surface-toolbar">
        <span className="mb-surface-title">
          <FileText size={14} /> {t("PRD preview")}
          {!sourceTurn && badge}
        </span>
        <div className="mb-surface-toolbar-actions">
          {!sourceTurn && <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            data-testid="mb-prd-new-draft-btn"
            disabled={blocked} onClick={() => { setDraftOpen(v => !v); setRevise(false); }}
          >
            <FilePlus2 size={12} /> {t("Publish")}
          </button>}
          {refresh}
        </div>
      </div>

      {draftOpen && (
        <div className="mb-prd-publish-form" data-testid="mb-prd-publish-form">
          {sourceTurn && <small className="mb-muted">{zh
            ? "请核对并编辑回复。仅登记本次草稿，会话权限不变。审批与启动需另行确认。"
            : "Review and edit this reply. Registering the draft keeps chat permissions unchanged. Approval and launch are separate steps."}</small>}
          <input
            type="text"
            className="mb-inline-input"
            placeholder={t("Title (optional — inferred from # heading)")}
            value={draftTitle}
            disabled={blocked}
            onChange={(e) => setDraftTitle(e.target.value)}
          />
          {!sourceTurn && <input
            type="text"
            className="mb-inline-input mono"
            placeholder={t("Workspace path (optional, e.g. docs/prd/feature.md)")}
            value={draftPath}
            onChange={(e) => setDraftPath(e.target.value)}
          />}
          <textarea
            className="mb-inline-textarea"
            rows={sourceTurn ? 12 : 5}
            disabled={blocked}
            aria-label={zh ? "PRD 正文" : "PRD Markdown"}
            placeholder={sourceTurn ? (zh ? "输入 PRD 正文" : "Enter PRD Markdown")
              : t("Paste PRD markdown (or leave blank to read from workspace path above)…")}
            value={draftMarkdown}
            onChange={(e) => setDraftMarkdown(e.target.value)}
          />
          {mayRevise && <label className="prd-revise">
            <input type="checkbox" checked={revise} onChange={e => setRevise(e.target.checked)} />
            {zh ? `此稿修订 v${selectedRev}，暂停其未启动的方案` : `Revise v${selectedRev} and pause its unstarted plan`}
          </label>}
          <div className="mb-approval-actions">
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-prd-publish-submit-btn"
              disabled={blocked || (revise && (changed || !mayRevise)) || (!draftMarkdown.trim() && !draftPath.trim())}
              onClick={() => void publish()}
            >
              {busyAction === "publish-inline" ? t("Publishing…") : sourceTurn
                ? zh ? "登记草稿并审阅" : "Register draft & review" : t("Publish revision")}
            </button>
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              disabled={!!busyAction}
              onClick={() => sourceTurn && onClose ? onClose() : setDraftOpen(false)}
            >
              {t("Cancel")}
            </button>
          </div>
        </div>
      )}

      {!sourceTurn && list && list.detected_prd_files.length > 0 && (
        <div className="mb-prd-detected" data-testid="mb-prd-detected-files">
          <small className="mb-muted">Workspace PRD files (`docs/prd/*.md`)</small>
          <div className="mb-prd-detected-list">
            {list.detected_prd_files.map((f) => (
              <div key={f.path} className="mb-prd-detected-row">
                <div className="mb-prd-detected-meta">
                  <strong>{f.title}</strong>
                  <span className="mono mb-muted">{f.path}</span>
                </div>
                <button
                  type="button"
                  className="mb-btn-ghost mb-btn-sm"
                  data-testid={`mb-publish-file-${f.path}`}
                  disabled={blocked || draftOpen}
                  onClick={() => void publish(f.path)}
                >
                  {busyAction === `publish:${f.path}` ? t("Publishing…") : t("Preview and pin")}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {!sourceTurn && revisions}
      {feedback}

      {sourceTurn ? null : preview ? (
        <>
          <div className="mb-prd-meta-strip mono">
            {preview.source_path && <span>{preview.source_path}</span>}
            <span>{preview.artifact_digest.slice(0, 19)}</span>
          </div>
          {(() => {
            const rec = preview.approval_state === "approved"
              ? preview.routing_recommendation
              : preview.routing_if_approved;
            if (!rec) return null;
            if (rec.light_conflict) {
              return <div className="mb-prd-meta-strip" data-testid="mb-prd-routing-pill">
                {zh ? "建议使用完整 PRD 工作流" : "Full PRD workflow recommended"} · {lightLimitMessage(rec.light_conflict, zh)}
              </div>;
            }
            const light = rec.flow_topology === "light";
            const fast = !light && rec.recommended_prd_readiness === "approved";
            const acCount = rec.extracted_ac_count || 0;
            const surface = rec.detected_change_surface || "auto";
            return (
              <div
                className={`mb-prd-meta-strip ${fast ? "is-fast-path" : ""}`}
                data-testid="mb-prd-routing-pill"
                title={rec.reason || ""}
              >
                <span>
                  {light
                    ? zh ? `轻量流程 · 实施 → 验证 → 终审 · ${acCount} 项验收标准`
                         : `Light · Implement → Verify → Judge · ${acCount} AC(s)`
                    : fast
                      ? `OA Task-Map Fast-Path · skip_scan · ${acCount} AC(s)`
                      : `Full Scan Route · ${acCount} numbered AC(s)`}
                </span>
                <span className="mono">surface: {surface}</span>
              </div>
            );
          })()}
          <PrdDocumentReader
            title={preview.title}
            markdown={preview.markdown}
            readViews={preview.read_views as Partial<Record<PrdAudienceView, PrdViewIndex>> | undefined}
            diffFromPrevious={preview.diff_from_previous}
          />
          <div className="mb-prd-footer">
            <button type="button" className="mb-btn-primary mb-btn-sm" data-testid="mb-prd-focus"
              disabled={!usable || blocked || draftOpen} onClick={() => setFocused(true)}>
              <Maximize2 size={13} /> {zh ? "打开审阅" : "Open review"}
            </button>
          </div>
        </>
      ) : (
        <div className="mb-empty-surface">
          <FileText size={20} />
          {!error && (loading || activeRevSummary ? <p>{t("Loading…")}</p> : <>
            <p>{t("No PRD published in this chat yet.")}</p>
            <small className="mb-muted">{t("Publish a Markdown draft or choose a workspace file to start review.")}</small>
          </>)}
        </div>
      )}
    </div>
  );
}
