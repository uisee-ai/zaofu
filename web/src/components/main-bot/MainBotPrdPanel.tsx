import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FilePlus2,
  FileText,
  GitBranch,
  MessageSquarePlus,
  RefreshCw,
} from "lucide-react";
import {
  approveMainBotPrd,
  getMainBotPrdPreview,
  getMainBotThreadPrds,
  publishMainBotPrd,
  type MainBotPrdApproveResult,
  type MainBotPrdPreviewDoc,
  type MainBotThreadPrdList,
} from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import type { PrdAudienceView, PrdViewIndex } from "../channel/prdMarkdownViews";
import { PrdDocumentReader } from "../prd/PrdDocumentReader";

interface MainBotPrdPanelProps {
  projectId: string;
  conversationId: string;
  threadId: string;
  onPrdApproved: (result: MainBotPrdApproveResult) => Promise<void>;
  onRequestRevision: (title: string, revision: number, sourcePath: string) => void;
  onListUpdated?: (list: MainBotThreadPrdList) => void;
}

export function MainBotPrdPanel({
  projectId,
  conversationId,
  threadId,
  onPrdApproved,
  onRequestRevision,
  onListUpdated,
}: MainBotPrdPanelProps) {
  const { t } = useUiPreferences();
  const mounted = useRef(false);
  const [list, setList] = useState<MainBotThreadPrdList | null>(null);
  const [selectedRev, setSelectedRev] = useState<number>(0);
  const [preview, setPreview] = useState<MainBotPrdPreviewDoc | null>(null);
  const [loading, setLoading] = useState(false);
  const [busyAction, setBusyAction] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Optional inline draft publish box
  const [draftOpen, setDraftOpen] = useState(false);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftPath, setDraftPath] = useState("");
  const [draftMarkdown, setDraftMarkdown] = useState("");

  const loadList = useCallback(async () => {
    if (!projectId || !threadId) return;
    setLoading(true);
    setError("");
    try {
      const data = await getMainBotThreadPrds(projectId, threadId);
      if (data.project_id !== projectId || data.thread_id !== threadId) {
        throw new Error(t("PRD version changed. Refresh and review again."));
      }
      setList(data);
      onListUpdated?.(data);
      if (data.latest_revision > 0) {
        setSelectedRev((cur) =>
          cur > 0 && data.revisions.some((r) => r.revision === cur) ? cur : data.latest_revision,
        );
      } else {
        setSelectedRev(0);
        setPreview(null);
      }
    } catch (err) {
      setList(null);
      setError(err instanceof Error ? err.message : "Failed to load PRD list");
    } finally {
      setLoading(false);
    }
  }, [projectId, threadId, onListUpdated, t]);

  useEffect(() => {
    mounted.current = true;
    void loadList();
    return () => { mounted.current = false; };
  }, [loadList]);

  const activeRevSummary = list?.revisions.find((r) => r.revision === selectedRev) ?? list?.latest ?? null;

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

  const handlePublishFile = async (sourcePath: string) => {
    setBusyAction(`publish:${sourcePath}`);
    setError("");
    setNotice("");
    try {
      const pub = await publishMainBotPrd(projectId, threadId, {
        source_path: sourcePath,
        conversation_id: conversationId,
      });
      setSelectedRev(pub.revision);
      setNotice(`Published PRD v${pub.revision} from ${sourcePath}`);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish PRD");
    } finally {
      setBusyAction("");
    }
  };

  const handlePublishInline = async () => {
    if (!draftMarkdown.trim() && !draftPath.trim()) return;
    setBusyAction("publish-inline");
    setError("");
    setNotice("");
    try {
      const pub = await publishMainBotPrd(projectId, threadId, {
        title: draftTitle.trim() || undefined,
        source_path: draftPath.trim() || undefined,
        markdown: draftMarkdown.trim() || undefined,
        conversation_id: conversationId,
      });
      setDraftOpen(false);
      setDraftTitle("");
      setDraftPath("");
      setDraftMarkdown("");
      setSelectedRev(pub.revision);
      setNotice(`Published PRD v${pub.revision}`);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to publish PRD draft");
    } finally {
      setBusyAction("");
    }
  };

  const canApprove = !busyAction && !loading && preview?.approval_state === "draft"
    && preview.revision === preview.latest_revision && list?.latest_revision === preview.revision
    && activeRevSummary?.revision === preview.revision && activeRevSummary.approval_state === "draft"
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

  const isApproved = preview?.approval_state === "approved";

  return (
    <div className="mb-surface-panel mb-prd-panel" data-testid="mb-prd-panel">
      <div className="mb-surface-toolbar">
        <span className="mb-surface-title">
          <FileText size={14} /> {t("PRD preview")}
          {preview && (
            <span className={`mb-prd-status-pill is-${preview.approval_state}`} data-testid="mb-prd-status-badge">
              v{preview.revision} · {t(preview.approval_state)}
            </span>
          )}
        </span>
        <div className="mb-surface-toolbar-actions">
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            data-testid="mb-prd-new-draft-btn"
            onClick={() => setDraftOpen((v) => !v)}
          >
            <FilePlus2 size={12} /> {t("Publish")}
          </button>
          <button
            type="button"
            className="mb-icon-btn"
            title={t("Refresh PRD list")}
            aria-label={t("Refresh PRD list")}
            disabled={loading || !!busyAction}
            onClick={() => void loadList()}
          >
            <RefreshCw size={13} />
          </button>
        </div>
      </div>

      {draftOpen && (
        <div className="mb-prd-publish-form" data-testid="mb-prd-publish-form">
          <input
            type="text"
            className="mb-inline-input"
            placeholder={t("Title (optional — inferred from # heading)")}
            value={draftTitle}
            onChange={(e) => setDraftTitle(e.target.value)}
          />
          <input
            type="text"
            className="mb-inline-input mono"
            placeholder={t("Workspace path (optional, e.g. docs/prd/feature.md)")}
            value={draftPath}
            onChange={(e) => setDraftPath(e.target.value)}
          />
          <textarea
            className="mb-inline-textarea"
            rows={5}
            placeholder={t("Paste PRD markdown (or leave blank to read from workspace path above)…")}
            value={draftMarkdown}
            onChange={(e) => setDraftMarkdown(e.target.value)}
          />
          <div className="mb-approval-actions">
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-prd-publish-submit-btn"
              disabled={loading || !!busyAction || (!draftMarkdown.trim() && !draftPath.trim())}
              onClick={() => void handlePublishInline()}
            >
              {busyAction === "publish-inline" ? t("Publishing…") : t("Publish revision")}
            </button>
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              onClick={() => setDraftOpen(false)}
            >
              {t("Cancel")}
            </button>
          </div>
        </div>
      )}

      {list && list.detected_prd_files.length > 0 && (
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
                  disabled={loading || !!busyAction}
                  onClick={() => void handlePublishFile(f.path)}
                >
                  {busyAction === `publish:${f.path}` ? t("Publishing…") : t("Preview and pin")}
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {list && list.revisions.length > 1 && (
        <div className="mb-prd-rev-bar">
          <label htmlFor="mb-prd-rev-select" className="mb-muted">{t("Revision")}</label>
          <select
            id="mb-prd-rev-select"
            className="mb-select"
            disabled={loading || !!busyAction}
            value={selectedRev}
            onChange={(e) => setSelectedRev(Number(e.target.value))}
          >
            {[...list.revisions].reverse().map((r) => (
              <option key={r.revision} value={r.revision}>
                v{r.revision} · {r.title} ({t(r.approval_state)})
              </option>
            ))}
          </select>
        </div>
      )}

      {notice && (
        <div className="mb-receipt-banner" role="status">
          <CheckCircle2 size={13} className="mb-receipt-icon" />
          <span>{notice}</span>
        </div>
      )}

      {error && (
        <div className="mb-interaction-error" role="alert">
          <AlertTriangle size={13} /> {error}
        </div>
      )}

      {preview ? (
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
            const fast = rec.recommended_prd_readiness === "approved";
            const acCount = rec.extracted_ac_count || 0;
            const surface = rec.detected_change_surface || "auto";
            return (
              <div
                className={`mb-prd-meta-strip ${fast ? "is-fast-path" : ""}`}
                data-testid="mb-prd-routing-pill"
                title={rec.reason || ""}
              >
                <span>
                  {fast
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
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              data-testid="mb-prd-request-revision-btn"
              onClick={() => onRequestRevision(preview.title, preview.revision, preview.source_path)}
            >
              <MessageSquarePlus size={13} /> {t("Request changes")}
            </button>
            <button
              type="button"
              className="mb-btn-primary mb-btn-sm"
              data-testid="mb-prd-approve-btn"
              disabled={!canApprove}
              onClick={() => void handleApprove()}
            >
              <GitBranch size={13} />
              {busyAction === "approve"
                ? t("Approving…")
                : isApproved
                  ? t("Approval recorded")
                  : t("Approve requirements")}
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
