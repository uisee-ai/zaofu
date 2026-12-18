import { useEffect, useRef, useState } from "react";
import { getWorkflowRequestDetail, postAction } from "../../api/client";
import type { WorkflowRequestDetail } from "../../api/types";
import { sameWorkflowVersion } from "../workflow/executionPlanModel";
import { startWorkflow } from "../workflow/workflowStartModel";
import { simpleDelivery, type ChatWorkflowScope } from "./mainBotWorkflowModel";
import { useTeamText } from "./useAgentTeam";

export function QuickDelivery({scope, requestId, taskId, onSubmitted}: {
  scope: ChatWorkflowScope; requestId: string; taskId: string; onSubmitted: () => void;
}) {
  const l = useTeamText();
  const [detail, set] = useState<WorkflowRequestDetail>();
  const [busy, lock] = useState(false);
  const [error, warn] = useState("");
  const guard = useRef<AbortController>();
  const project = scope.projectId;
  useEffect(() => {
    const controller = new AbortController();
    guard.current = controller;
    getWorkflowRequestDetail(requestId, project, controller.signal).then(row => {
      if (!controller.signal.aborted) set(row);
    }).catch(() => { /* Full review remains available. */ });
    return () => controller.abort();
  }, [requestId, project, taskId, scope.threadId, scope.conversationId]);
  const view = detail && simpleDelivery(detail, scope, requestId, taskId);
  if (!view || !detail) return null;
  const start = async () => {
    const signal = guard.current?.signal;
    if (!signal || signal.aborted || busy || error) return;
    lock(true);
    try {
      const fresh = await getWorkflowRequestDetail(requestId, project, signal);
      if (signal.aborted) return;
      if (!sameWorkflowVersion(detail, fresh)
        || JSON.stringify(view) !== JSON.stringify(simpleDelivery(fresh, scope, requestId, taskId))) {
        throw new Error(l("版本或范围已变化，请重新审核。","Scope or version changed. Review again."));
      }
      const result = await startWorkflow(fresh, (action, payload) => postAction(action, payload, project, scope.threadId));
      if (!result.ok) throw new Error(result.reason || result.status);
      if (!signal.aborted) onSubmitted();
    } catch (e) {
      if (!signal.aborted) warn(String(e));
    } finally { if (!signal.aborted) lock(false); }
  };
  return <div className="mb-brief" data-testid="mb-quick-delivery">
    <b>{l("轻量交付","Light delivery")} · {taskId || requestId} · v{String(detail.result.revision)}</b>
    <p>{view.objective}</p>
    <div>{l("范围","Scope")}　{view.paths.join(" · ")}</div>
    <div>{l("验收","Acceptance")}　{view.criteria.join(" · ")}</div>
    {error && <p role="alert">{error}</p>}
    <button className="mb-btn-primary mb-btn-sm" disabled={busy || !!error} type="button" onClick={() => void start()}>
      {busy ? l("正在提交…","Submitting…") : l("确认范围并启动","Confirm scope and start")}
    </button>
  </div>;
}
