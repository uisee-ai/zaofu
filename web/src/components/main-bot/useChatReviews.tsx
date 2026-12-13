import { useRef } from "react";
import { GitBranch } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { MainBotInteractionCards } from "./MainBotInteractionCards";
import type { MainBotInteractionController } from "./useMainBotInteractions";
import type { MainBotWorkflowPreviewTarget } from "./types";
import type { WorkflowHistory } from "./ThreadWorkflows";
import { deliveryLabel, type Delivery } from "./useThreadDelivery";
import type { MainBotPrdRevisionSummary } from "./PrdReviewCard";
import { PrdReviewCard } from "./PrdReviewCard";

function stageLabel(run: Delivery) {
  const status = deliveryLabel(run);
  if (status !== "Running") return status;
  const stages: Record<string, string> = {
    plan: "Planning", impl: "Implementing", fanout_writer_child: "Implementing",
    verify: "Verifying", judge: "Judging", fanout_reader_child: "Reviewing",
  };
  return stages[run.stage] || "Running";
}

interface Reviews {
  controller: MainBotInteractionController;
  prd: MainBotPrdRevisionSummary | null;
  onOpenPrd: () => void;
  onRevise: (title: string, revision: number, sourcePath: string) => void;
  history: WorkflowHistory;
  matched: MainBotWorkflowPreviewTarget | null;
  openWorkflow: (target: MainBotWorkflowPreviewTarget) => void;
  onOperations: () => void;
  runs: Delivery[];
  stale: boolean;
}

// Keep the original action handlers. Moving a workflow card must not create a second approval path.
export function useChatReviews({
  controller, prd, onOpenPrd, onRevise, history, matched, openWorkflow, onOperations, runs, stale,
}: Reviews) {
  const { t } = useUiPreferences();
  const decisions = useRef<HTMLDivElement>(null);
  const routes = controller.askUserItems.filter(item => item.interaction.request?.subject_type === "task_workflow");
  const proposals = controller.proposalItems.filter(item => ["workflow-start", "task-workflow-start"].includes(item.action));
  const dock = {
    ...controller,
    askUserItems: controller.askUserItems.filter(item => !routes.includes(item)),
    proposalItems: controller.proposalItems.filter(item => !proposals.includes(item)),
  };
  const hasDock = !!(dock.askUserItems.length || dock.proposalItems.length || dock.toolApprovalItems.length || dock.lastReceipt);

  const prepared = history.items.filter(item => item.status === "proposed" && !item.run_id
    && !runs.some(run => run.request_id === item.request_id)
    && !proposals.some(prop => prop.payload.request_id === item.request_id));
  const plans = routes.filter(({ interaction: { request } }) =>
    !request?.task_id || !prepared.some(item => item.task_id === request.task_id));
  const hasDecisions = !!(plans.length || proposals.length);
  const fallback = matched?.taskId && !prd
    && !history.items.some(item => item.task_id === matched.taskId)
    && !runs.some(item => item.task_id === matched.taskId)
    && !routes.some(item => item.interaction.request?.task_id === matched.taskId)
    && !proposals.some(item => item.payload.task_id === matched.taskId) ? matched : null;
  const cards = prd || hasDecisions || prepared.length || fallback ? <>
    {prd && <PrdReviewCard revision={prd} onOpen={onOpenPrd} onRequestRevision={onRevise} />}
    {hasDecisions && <div ref={decisions} className="mb-chat-decisions" tabIndex={-1}>
      <MainBotInteractionCards controller={{ ...controller, askUserItems: plans, proposalItems: proposals,
        lastReceipt: null, toolApprovalItems: [] }} />
    </div>}
    {prepared.map(row => (
      <article className="mb-chat-plan" key={String(row.request_id)} data-testid="mb-prepared-review">
        <strong><GitBranch size={14} />{t("Workflow plan")}</strong>
        <span>{String(row.objective || row.task_id || row.request_id)}</span>
        <button type="button" className="mb-btn-ghost mb-btn-sm"
          onClick={() => openWorkflow({ requestId: String(row.request_id) })}>{t("Resume review")}</button>
      </article>
    ))}
    {fallback && <article className="mb-chat-plan" data-testid="mb-matched-plan">
      <strong><GitBranch size={14} />{t("Workflow plan")}</strong>
      <span>{fallback.title || fallback.objective || fallback.taskId}</span>
      <button type="button" className="mb-btn-ghost mb-btn-sm"
        onClick={() => openWorkflow(fallback)}>{t("Preview Workflow")}</button>
    </article>}
  </> : null;

  const pending = (label: string, open: () => void) => ({ label, tone: "attention" as const, open });
  function activity() {
    if (prd) return pending("Review PRD", onOpenPrd);
    if (prepared.length) return pending("Resume review", () => openWorkflow({ requestId: String(prepared[0].request_id) }));
    if (hasDecisions) return pending("Review workflow", () => {
      decisions.current?.scrollIntoView({ block: "nearest" });
      decisions.current?.focus({ preventScroll: true });
    });
    if (fallback) return pending("Review workflow", () => openWorkflow(fallback));
    // Feed order is newest first. A past failure must not shadow a later successful delivery.
    const run = runs.find(row => ["running", "blocked", "paused"].includes(row.status) && !row.continuation_run_id)
      || runs[0];
    if (!run || run.continuation_run_id || ["completed", "cancelled"].includes(run.status)) return;
    if (stale) return pending("Delivery status unavailable", onOperations);
    if (run.status !== "running") return pending(stageLabel(run), onOperations);
    return { label: stageLabel(run), tone: "active" as const,
      open: () => run.request_id ? openWorkflow({ requestId: run.request_id }) : onOperations() };
  }

  return { dock, hasDock, cards, activity: activity() };
}
