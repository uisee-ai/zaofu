import { useCallback, useEffect, useRef, useState } from "react";
import { FileText, MessageSquarePlus } from "lucide-react";
import {
  getMainBotThreadPrds,
  type MainBotPrdRevisionSummary,
  type MainBotThreadPrdList,
} from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import "./PrdReviewCard.css";

export type { MainBotPrdRevisionSummary, MainBotThreadPrdList };

// Workspace file suggestions belong to the picker. Only a published thread revision can request review.
export function useThreadPrd(projectId: string, threadId: string, events: RecentEvent[]) {
  const [list, setList] = useState<MainBotThreadPrdList>();
  const request = useRef(0);
  const scope = useRef({ projectId, threadId });
  const change = events.filter(event =>
    (event.type === "main_bot.prd.published" || event.type === "main_bot.prd.approved")
    && (event.payload?.thread_id || event.payload?.thread_key || threadId) === threadId)
    .map(event => event.id || event.seq || event.ts || event.type).join("|");
  const onListUpdated = useCallback((data: MainBotThreadPrdList) => {
    if (data.project_id !== scope.current.projectId || data.thread_id !== scope.current.threadId) return;
    // A delayed panel read must not revive a superseded or already approved draft.
    setList(prev => {
      if (prev?.project_id === data.project_id && prev.thread_id === data.thread_id
        && (prev.latest_revision > data.latest_revision
          || (prev.latest_revision === data.latest_revision && prev.approval_state === "approved"))) return prev;
      return data;
    });
  }, []);

  useEffect(() => {
    scope.current = { projectId, threadId };
    setList(undefined);
    if (!projectId || !threadId) return;
    const refresh = () => {
      const id = ++request.current;
      getMainBotThreadPrds(projectId, threadId).then(data => {
        if (id === request.current) onListUpdated(data);
      }).catch(() => {
        if (id === request.current) setList(undefined);
      });
    };
    const visible = () => { if (!document.hidden) refresh(); };
    refresh();
    document.addEventListener("visibilitychange", visible);
    window.addEventListener("online", refresh);
    return () => {
      request.current++;
      document.removeEventListener("visibilitychange", visible);
      window.removeEventListener("online", refresh);
    };
  }, [projectId, threadId, change, onListUpdated]);

  const latest = list?.project_id === projectId && list.thread_id === threadId
    && list.approval_state === "draft" && list.latest?.approval_state === "draft"
    && list.latest.revision === list.latest_revision && list.latest.artifact_ref && list.latest.artifact_digest
    ? list.latest : null;
  return { latest, onListUpdated };
}

export function PrdReviewCard({ revision, onOpen, onRequestRevision }: {
  revision: MainBotPrdRevisionSummary;
  onOpen: () => void;
  onRequestRevision: (title: string, revision: number, sourcePath: string) => void;
}) {
  const { t } = useUiPreferences();
  return (
    <article className="mb-prd-review-card" data-testid="mb-prd-review-card">
      <FileText size={19} aria-hidden />
      <div>
        <small>PRD v{revision.revision} · {t("Awaiting review")}</small>
        <strong>{revision.title}</strong>
        {revision.source_path && <small className="mono">{revision.source_path}</small>}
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
