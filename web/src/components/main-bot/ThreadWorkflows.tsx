import { useEffect, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { getWorkflowRequests } from "../../api/client";
import { useUiPreferences } from "../../app/UiPreferences";
import { belongsToChat, openChatWorkflow, type ChatWorkflowScope } from "./mainBotWorkflowModel";

export function ThreadWorkflows({ projectId, conversationId, threadId, onOpenPage }: ChatWorkflowScope & {
  onOpenPage: (page: string) => void;
}) {
  const { t } = useUiPreferences();
  const [items, setItems] = useState<Record<string, unknown>[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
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
  if (error) return <p role="alert">{error}</p>;
  if (!items.length) return null;
  return (
    <section aria-label={t("Workflows in this chat")} className="mb-thread-workflows">
      <strong>{t("Workflows in this chat")}</strong>
      {items.map(item => (
        <button type="button" className="mb-btn-ghost mb-btn-sm" key={String(item.request_id)}
          onClick={() => openChatWorkflow(onOpenPage, String(item.request_id), String(item.run_id || ""))}>
          <span>{String(item.objective || item.task_id || item.kind)}<br />
            <small className="mono">{[item.request_id, item.status, item.run_id].filter(Boolean).join(" · ")}</small>
          </span>
          <ArrowUpRight size={14} />
        </button>
      ))}
    </section>
  );
}
