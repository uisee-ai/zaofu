import { formatDateTime } from "../../lib/uiPreferences.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, FileText, MessageSquarePlus } from "lucide-react";
import {
  getMainBotThreadPrds,
  type MainBotPrdRevisionSummary,
  type MainBotThreadPrdList,
} from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import "./PrdReviewCard.css";

export type { MainBotPrdRevisionSummary, MainBotThreadPrdList };

export function useThreadPrd(projectId: string, threadId: string, events: RecentEvent[],
  finishedTurn: string | undefined, loadOverview: () => Promise<void>) {
  const [list, setList] = useState<MainBotThreadPrdList>();
  const request = useRef(0);
  const scope = useRef({ projectId, threadId });
  const change = events.filter(event =>
    (event.type?.startsWith("main_bot.prd.") || event.type?.startsWith("kanban.agent.plan."))
    && (event.payload?.thread_id || event.payload?.thread_key || threadId) === threadId)
    .map(event => event.id || event.seq || event.ts || event.type).join("|");
  const onListUpdated = useCallback((data: MainBotThreadPrdList) => {
    if (data.project_id !== scope.current.projectId || data.thread_id !== scope.current.threadId) return;
    request.current++;
    setList(prev => {
      if (prev?.project_id === data.project_id && prev.thread_id === data.thread_id
        && (prev.latest_revision > data.latest_revision && !data.revisions?.some(r => r.withdrawn && r.revision === prev.latest_revision)
          || (prev.latest_revision === data.latest_revision && prev.approval_state === "approved" && data.approval_state === "draft"))) return prev;
      return data;
    });
  }, []);
  const refresh = useCallback(async () => {
    if (!projectId || !threadId) return;
    const id = ++request.current;
    try {
      const data = await getMainBotThreadPrds(projectId, threadId);
      if (id === request.current) onListUpdated(data);
    } catch {
      if (id === request.current) setList(undefined);
    }
  }, [projectId, threadId, onListUpdated]);
  useEffect(() => {
    scope.current = { projectId, threadId };
    const visible = () => { if (!document.hidden) void refresh(); };
    void refresh();
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("online", refresh);
    window.addEventListener("focus", visible);
    return () => {
      request.current++;
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("online", refresh);
      window.removeEventListener("focus", visible);
    };
  }, [projectId, threadId, change, finishedTurn, refresh]);
  const current = list?.project_id === projectId && list.thread_id === threadId ? list : undefined;
  // A decision can be made in another tab while the overview is still cached.
  const planIds = current?.revisions?.map(r => !r.approval?.workflow_deferred
    && r.approval?.workflow_plan_event_id).filter(Boolean).join("|");
  useEffect(() => {
    if (planIds) void loadOverview();
  }, [planIds, loadOverview]);
  const latest = current?.approval_state === "draft" && current.latest?.approval_state === "draft"
    && current.latest.revision === current.latest_revision && current.latest.artifact_ref && current.latest.artifact_digest
    && !current.latest.withdrawn ? current.latest : null;
  return { latest, list: current, onListUpdated, refresh };
}

export function PrdReviewCard({ revision, onOpen, onRequestRevision }: {
  revision: MainBotPrdRevisionSummary;
  onOpen: () => void;
  onRequestRevision: (title: string, revision: number, sourcePath: string) => void;
}) {
  const { t } = useUiPreferences();
  const fields = [
    [t("Scope"), revision.summary],
    [t("Acceptance"), revision.acceptance?.join(" · ")],
    [t("Out of scope"), revision.exclusions?.join(" · ")],
    [t("Changes in this version"), revision.changes],
  ];
  return (
    <article className="mb-prd-review-card" data-testid="mb-prd-review-card">
      <FileText size={19} aria-hidden />
      <div>
        <small>PRD v{revision.revision} · {t("Awaiting review")}</small>
        <strong>{revision.title}</strong>
        {revision.source_path && <small className="mono">{revision.source_path}</small>}
        {fields.map(([title, value]) => value && <p key={title}><b>{title}</b> {value}</p>)}
        <div className="mb-approval-actions">
          <button type="button" className="mb-btn-primary mb-btn-sm" onClick={onOpen}>
            {t("Review requirements")}
          </button>
          <button type="button" className="mb-btn-ghost mb-btn-sm"
            onClick={() => onRequestRevision(revision.title, revision.revision, revision.source_path)}>
            <MessageSquarePlus size={14} aria-hidden /> {t("Request changes")}
          </button>
        </div>
      </div>
    </article>
  );
}

export function PrdReceipt({ projectId, doc, onOpen }: { projectId: string; doc: MainBotPrdRevisionSummary; onOpen: () => void }) {
  const { t } = useUiPreferences();
  const decision = doc.approval;
  const when = decision?.ts ? new Date(decision.ts) : null;
  return <div className="mb-review-receipt" data-testid="mb-prd-receipt">
    <button type="button" onClick={onOpen} className="mb-btn-ghost mb-btn-sm">
      {decision ? <CheckCircle2 size={14} /> : <FileText size={14} />}
      PRD v{doc.revision} · {doc.title}
    </button>
    <small>{[decision && t("Approval recorded"), doc.withdrawn ? t("Withdrawn") :
      doc.approval_state === "superseded" && t("Superseded"), decision?.actor,
      when && !isNaN(when.valueOf()) && formatDateTime(when.toISOString())].filter(Boolean).join(" · ")}</small>
    {decision?.task_id && <a className="mono" target="_blank" rel="noopener noreferrer"
      href={`?project=${encodeURIComponent(projectId)}&page=task&task=${encodeURIComponent(decision.task_id)}`}>
      {decision.task_id}
    </a>}
  </div>;
}
