import { deliveryLabel, useDeliveries } from "./useThreadDelivery";
import { useEffect, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { getWorkflowRequests } from "../../api/client";
import { useUiPreferences } from "../../app/UiPreferences";
import { belongsToChat, openChatWorkflow, type ChatWorkflowScope } from "./mainBotWorkflowModel";

export function ThreadWorkflows({ projectId, conversationId, threadId, onOpenPage, onReview }: ChatWorkflowScope & {
  onOpenPage: (page: string) => void;
  onReview: (request: string) => void;
}) {
  const { t } = useUiPreferences();
  const delivery = useDeliveries();
  const [items, setItems] = useState<Record<string, unknown>[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    setItems([]);
    setError("");
    const controller = new AbortController();
    async function load() {
      try {
        const res = await getWorkflowRequests(projectId, controller.signal);
        if (controller.signal.aborted) return;
        setItems((res.items || []).filter(item => item.request_id
          && belongsToChat(item.origin_binding, { projectId, conversationId, threadId })));
        setError("");
      } catch (err) {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Unable to load workflows");
      }
    }
    void load();
    return () => controller.abort();
  }, [projectId, conversationId, threadId]);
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
