import { deliveryLabel, useDeliveries } from "./useThreadDelivery";
import { useEffect, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { getWorkflowRequests } from "../../api/client";
import { useUiPreferences } from "../../app/UiPreferences";
import { belongsToChat, openChatWorkflow, type ChatWorkflowScope } from "./mainBotWorkflowModel";

// The chat card and the history panel must agree on which prepared request can be reviewed.
export function useThreadWorkflows(scope: ChatWorkflowScope, refreshKey: string) {
  const { projectId, conversationId, threadId } = scope;
  const [feed, setFeed] = useState<{ project: string; items: Record<string, unknown>[]; error?: string }>();
  useEffect(() => {
    if (!projectId) return;
    let controller: AbortController | undefined;
    let timer: number | undefined;
    const refresh = () => {
      window.clearTimeout(timer);
      if (document.hidden) return;
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      getWorkflowRequests(projectId, signal).then(res => {
        if (signal.aborted) return;
        const items = res.items || [];
        setFeed({ project: projectId, items });
        if (items.some(row => ["synthesis_queued", "synthesis_running"].includes(String(row.status))
          && belongsToChat(row.origin_binding, { projectId, conversationId, threadId }))) {
          timer = window.setTimeout(refresh, 3500);
        }
      }).catch(err => {
        if (!signal.aborted) setFeed({ project: projectId, items: [],
          error: err instanceof Error ? err.message : "Unable to load workflows" });
      });
    };
    refresh();
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("online", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearTimeout(timer);
      controller?.abort();
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("online", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, [projectId, conversationId, threadId, refreshKey]);
  const rows = feed?.project === projectId ? feed : undefined;
  return {
    items: (rows?.items || []).filter(item => item.request_id && belongsToChat(item.origin_binding, scope)),
    error: rows?.error,
  };
}

export type WorkflowHistory = ReturnType<typeof useThreadWorkflows>;

export function ThreadWorkflows({ history, onOpenPage, onReview }: {
  history: WorkflowHistory;
  onOpenPage: (page: string) => void;
  onReview: (request: string) => void;
}) {
  const { t } = useUiPreferences();
  const delivery = useDeliveries();
  const { items, error } = history;
  const requests = [...items];
  for (const row of delivery?.items || []) {
    if (row.request_id && !requests.some(request => request.request_id === row.request_id)) requests.push({ ...row });
  }
  if (!requests.length) return error ? <p role="alert">{error}</p> : null;
  return (
    <section aria-label={t("Workflows in this chat")} className="mb-thread-workflows">
      <strong>{t("Workflows in this chat")}</strong>
      {requests.map(request => {
        const run = delivery?.items.find(row => row.request_id === request.request_id);
        const item = run ? { ...request, status: t(deliveryLabel(run)), run_id:run.run_id } : request;
        const review = !run && !item.run_id && item.status === "proposed";
        const requestId = String(item.request_id);
        return (
          <button type="button" className="mb-btn-ghost mb-btn-sm" key={requestId}
            onClick={() => review ? onReview(requestId) : openChatWorkflow(onOpenPage, requestId, String(item.run_id || ""))}>
            <span>{String(item.objective || item.task_id || item.kind)}<br />
              <small className="mono">{[requestId, review ? t("Resume review") : item.status, item.run_id].filter(Boolean).join(" · ")}</small>
            </span>
            <ArrowUpRight size={14} />
          </button>
        );
      })}
    </section>
  );
}
