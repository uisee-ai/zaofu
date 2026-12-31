import { QuickDelivery } from "./QuickDelivery";
import { useRef, useState, type ReactNode } from "react";
import { GitBranch } from "lucide-react";
import { FullPrdReview } from "../FullPrdReview";
import { useUiPreferences } from "../../app/UiPreferences";
import { deferMainBotPrd, rematchMainBotPrd } from "../../api/mainBotClient";
import { MainBotInteractionCards } from "./MainBotInteractionCards";
import type { MainBotInteractionController } from "./useMainBotInteractions";
import type { MainBotWorkflowPreviewTarget } from "./types";
import type { WorkflowHistory } from "./ThreadWorkflows";
import { deliveryLabel, type Delivery } from "./useThreadDelivery";
import { openChatWorkflow, preparationLabel, type ChatWorkflowScope } from "./mainBotWorkflowModel";
import { PrdReviewCard, PrdReceipt, type MainBotPrdRevisionSummary, type useThreadPrd } from "./PrdReviewCard";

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
  prd: ReturnType<typeof useThreadPrd>;
  scope: ChatWorkflowScope;
  refresh: () => Promise<void>;
  onOpenPrd: (revision: number) => void;
  onRevise: (title: string, revision: number, sourcePath: string) => void;
  history: WorkflowHistory;
  submitted: string;
  onSubmitted: (requestId: string) => void;
  matched: MainBotWorkflowPreviewTarget | null;
  openWorkflow: (target: MainBotWorkflowPreviewTarget) => void;
  onOperations: () => void;
  runs: Delivery[];
  stale: boolean;
}

// Keep the original action handlers. Moving a workflow card must not create a second approval path.
export function useChatReviews({
  controller, prd, scope, refresh, onOpenPrd, onRevise, history, matched, submitted, onSubmitted, openWorkflow, onOperations, runs, stale,
}: Reviews) {
  const { t } = useUiPreferences();
  const first = useRef<HTMLDivElement>(null);
  const [action, setAction] = useState({ id: "", busy: false, error: "" });
  const routes = controller.askUserItems.filter(item => item.interaction.request?.subject_type === "task_workflow");
  const proposals = controller.proposalItems.filter(item => ["workflow-start", "task-workflow-start"].includes(item.action));
  // Replace the immediate acknowledgement once a scoped card owns the same link.
  const receipt = controller.lastReceipt;
  const replaced = receipt?.requestId && ["idea-to-product", "workflow-request"].includes(receipt.action)
    && (history.items.some(row => row.request_id === receipt.requestId) || runs.some(run => run.request_id === receipt.requestId));
  const dock = {
    ...controller,
    lastReceipt: replaced ? null : receipt,
    askUserItems: controller.askUserItems.filter(item => !routes.includes(item)),
    proposalItems: controller.proposalItems.filter(item => !proposals.includes(item)),
  };
  const hasDock = !!(dock.askUserItems.length || dock.proposalItems.length || dock.toolApprovalItems.length || dock.lastReceipt);

  const docs = prd.list?.revisions || [];
  const docByTask = new Map(docs.filter(d => d.approval?.task_id).map(d => [d.approval!.task_id, d]));
  const cardKey = (doc: MainBotPrdRevisionSummary) => JSON.stringify([scope, doc.revision, doc.artifact_digest]);
  const source = (task: unknown) => docByTask.get(String(task || ""));
  const paused = (task: unknown) => source(task)?.approval?.workflow_paused;
  const proposalsToShow = proposals.filter(item => !paused(item.payload.task_id)
    && !history.items.some(row => item.payload.request_id ? row.request_id === item.payload.request_id
      : item.payload.task_id && row.task_id === item.payload.task_id && row.status === "proposed"));
  const plans = routes.filter(item => {
    const task = item.interaction.request?.task_id;
    const approved = source(task)?.approval;
    return !task || (!paused(task) && !approved?.workflow_deferred
      && (!approved?.workflow_plan_event_id || approved.workflow_plan_event_id === item.interaction.request?.request_event_id)
      && !history.items.some(row => row.task_id === task)
      && !runs.some(run => run.task_id === task)
      && !proposalsToShow.some(prop => prop.payload.task_id === task));
  });
  const cards = new Map<string, ReactNode[]>();
  let attention = "";
  function add(turn: string | undefined, key: string, content: ReactNode, label = "") {
    const anchor = turn || "";
    const focus = Boolean(label && !attention);
    if (focus) attention = label;
    const nodes = cards.get(anchor) || [];
    nodes.push(<div key={key} ref={focus ? first : undefined} tabIndex={focus ? -1 : undefined}
      className="mb-review-block">{content}</div>);
    cards.set(anchor, nodes);
  }

  async function changeRoute(doc: MainBotPrdRevisionSummary, defer: boolean) {
    const id = cardKey(doc);
    if (action.busy) return;
    setAction({ id, busy: true, error: "" });
    try {
      const call = defer ? deferMainBotPrd : rematchMainBotPrd;
      const result = await call(scope.projectId, scope.threadId, {
        conversation_id: scope.conversationId, revision: doc.revision, artifact_ref: doc.artifact_ref,
        artifact_digest: doc.artifact_digest, workflow_plan_event_id: doc.approval?.workflow_plan_event_id || "",
      });
      if (!result.ok) throw new Error(result.status);
      await refresh();
      setAction({ id, busy: false, error: "" });
    } catch (error) {
      setAction({ id, busy: false, error: String(error) });
    }
  }
  for (const doc of docs) {
    const onOpen = () => onOpenPrd(doc.revision);
    if (doc.revision === prd.latest?.revision) {
      add(doc.turn_id, cardKey(doc), <PrdReviewCard revision={doc} onOpen={onOpen}
        onRequestRevision={onRevise} />, "Review PRD");
      continue;
    }
    const approval = doc.approval;
    const task = approval?.task_id;
    const inactive = approval && (approval.workflow_deferred || !approval.matched_routes?.length
      || approval.workflow_plan_warning || !approval.workflow_plan_event_id);
    const canRematch = task && inactive && !approval.workflow_paused && doc.approval_state === "approved"
      && !history.error && !history.items.some(r => r.task_id === task) && !runs.some(r => r.task_id === task)
      && !plans.some(p => p.interaction.request?.task_id === task)
      && !proposalsToShow.some(p => p.payload.task_id === task) && matched?.taskId !== task;
    add(doc.turn_id, cardKey(doc), <>
      <PrdReceipt projectId={scope.projectId} doc={doc} onOpen={onOpen}/>
      {approval?.workflow_paused && !runs.some(run => run.task_id === task)
        && !history.items.some(row => row.task_id === task && (row.run_id || row.status === "submitted")) && <small role="status">{t("A newer requirement is under review. Launch paused.")}</small>}
      {canRematch && approval.full_prd_recommended
        && <FullPrdReview key={scope.projectId + "/" + task} projectId={scope.projectId} taskId={task} enabled={!stale}/>}
      {canRematch && !approval.full_prd_recommended && <div className="mb-review-receipt">
        <small>{approval.workflow_plan_warning || t(approval.workflow_deferred ? "Route selection deferred" : "No matching workflow")}</small>
        <button type="button" className="mb-btn-ghost mb-btn-sm" data-testid="mb-rematch"
          onClick={() => void changeRoute(doc, false)} disabled={action.busy}>
          {t(approval.workflow_deferred ? "Choose a workflow" : "Match again")}
        </button>
      </div>}
      {action.id === cardKey(doc) && action.error && <small role="alert">{action.error}</small>}
    </>);
  }
  for (const item of [...plans, ...proposalsToShow]) {
    const isPlan = "interaction" in item;
    const doc = source(isPlan ? item.interaction.request?.task_id : item.payload.task_id);
    const ask = controller.onAnswerAskUser;
    add(doc?.turn_id || (isPlan ? item.interaction.turn_id : item.turnId), item.key,
      <div className="mb-chat-decisions">
        <MainBotInteractionCards prdTitle={doc?.title}
          planScope={isPlan && doc?.approval_state === "approved" && !stale && !history.error &&
            doc.approval?.workflow_plan_event_id && doc.approval.workflow_plan_event_id === item.interaction.request?.request_event_id
            && !doc.approval.workflow_deferred && !doc.approval.workflow_paused ? scope : undefined}
          controller={{ ...controller, askUserItems: isPlan ? [item] : [],
          proposalItems: isPlan ? [] : [item], lastReceipt: null, toolApprovalItems: [],
          busyKey: action.busy && doc && action.id === cardKey(doc) ? item.key : controller.busyKey,
          onAnswerAskUser: (question, response) => doc && response.option_id === "defer-route"
            ? changeRoute(doc, true) : ask(question, response) }}/>
      </div>, "Review workflow");
  }
  for (const row of history.items) {
    const doc = source(row.task_id);
    const requestId = String(row.request_id);
    const run = runs.find(r => r.request_id === requestId);
    const status = String(row.status);
    const preparing = preparationLabel(status);
    const accepted = run || row.run_id || submitted === requestId || ["submitted", "requested", "accepted", "approved"].includes(status);
    if (!accepted && status === "proposed" && !paused(row.task_id)) {
      add(doc?.turn_id, requestId, <article className="mb-chat-plan" data-testid="mb-prepared-review">
        <strong><GitBranch size={14}/>{t("Workflow plan")}</strong>
        <span>{String(row.objective || row.task_id || requestId)}</span>
        {!stale && !history.error && (!!row.task_id || row.kind === "issue") && <QuickDelivery
          key={JSON.stringify([scope, requestId, row.revision, row.proposal_digest])}
          scope={scope} requestId={requestId} taskId={String(row.task_id || "")}
          onSubmitted={() => { onSubmitted(requestId); void refresh(); }}/>}
        <button type="button" className="mb-btn-ghost mb-btn-sm"
          onClick={() => openWorkflow({ requestId })}>{t("Resume review")}</button>
      </article>, "Resume review");
    } else if (preparing && !accepted && !paused(row.task_id)) {
      add(doc?.turn_id, requestId, <div className="mb-review-receipt" data-testid="mb-workflow-preparation">
        <button type="button" className="mb-btn-ghost mb-btn-sm"
          onClick={() => controller.onOpenPage && openChatWorkflow(controller.onOpenPage, requestId)}>
          <GitBranch size={14}/>{t(preparing)} · {requestId}
        </button>
      </div>);
    } else if (accepted && (doc || !run)) {
      add(doc?.turn_id, requestId, <div className="mb-review-receipt" data-testid="mb-workflow-receipt">
        <button type="button" className="mb-btn-ghost mb-btn-sm"
          onClick={() => controller.onOpenPage && openChatWorkflow(controller.onOpenPage, requestId, String(row.run_id || run?.run_id || ""))}>
          <GitBranch size={14}/>{t("Workflow submitted")} · {requestId}
        </button>
        {run && <small>{t(stageLabel(run))}</small>}
      </div>);
    }
  }
  // Older servers returned the matching route directly without a durable plan request.
  if (matched?.taskId && !prd.latest && !source(matched.taskId)?.approval?.workflow_deferred
    && !history.items.some(item => item.task_id === matched.taskId)
    && !runs.some(item => item.task_id === matched.taskId)
    && !routes.some(item => item.interaction.request?.task_id === matched.taskId)
    && !proposals.some(item => item.payload.task_id === matched.taskId)) {
    add(source(matched.taskId)?.turn_id, "matched", <article className="mb-chat-plan" data-testid="mb-matched-plan">
      <strong><GitBranch size={14}/>{t("Workflow plan")}</strong>
      <span>{matched.title || matched.objective || matched.taskId}</span>
      <button type="button" className="mb-btn-ghost mb-btn-sm"
        onClick={() => openWorkflow(matched)}>{t("Preview Workflow")}</button>
    </article>, "Review workflow");
  }

  const pending = (label: string, open: () => void) => ({ label, tone: "attention" as const, open });
  function activity() {
    if (attention) return pending(attention, () => {
      first.current?.scrollIntoView({ block: "nearest" });
      first.current?.focus({ preventScroll: true });
    });
    // Feed order is newest first. A past failure must not shadow a later successful delivery.
    const run = runs.find(row => ["running", "blocked", "paused"].includes(row.status) && !row.continuation_run_id)
      || runs[0];
    if (!run || run.continuation_run_id || ["completed", "cancelled"].includes(run.status)) return;
    if (stale) return pending("Delivery status unavailable", onOperations);
    if (run.request_id && controller.onOpenPage && (run.activity?.phase === "waiting_human"
      || run.activity?.phase === "waiting" && run.workspace_waits?.length)) {
      const open = controller.onOpenPage;
      return pending(stageLabel(run), () => openChatWorkflow(open, run.request_id, run.run_id));
    }
    if (run.status !== "running") return pending(stageLabel(run), onOperations);
    return { label: stageLabel(run), tone: "active" as const,
      open: () => run.request_id ? openWorkflow({ requestId: run.request_id }) : onOperations() };
  }

  return { dock, hasDock, cards: cards.size ? cards : undefined, activity: activity() };
}
