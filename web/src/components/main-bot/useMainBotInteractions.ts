import { useUiPreferences } from "../../app/UiPreferences";
import { matchesDelivery, type Delivery } from "./useThreadDelivery";
import { preparationRequestId } from "./mainBotWorkflowModel";
import { decisionChange } from "./mainBotRecovery";
import { useCallback, useMemo, useState } from "react";
import {
  answerWebChatInteraction,
  getKanbanPendingProposals,
  postAction,
  type PendingKanbanProposal,
} from "../../api/client";
import type { WebChatInteraction } from "../../api/types";
import type { MainBotWorkflowPreviewTarget } from "./types";

export interface MainBotAskUserCardItem {
  key: string;
  interaction: WebChatInteraction;
  isDurable: boolean;
}

export interface MainBotActionProposalCardItem {
  key: string;
  action: string;
  title: string;
  reason: string;
  payload: Record<string, unknown>;
  valid: boolean;
  validationError: string;
  proposalId: string;
  proposalEventId: string;
  revision?: number;
  digest?: string;
  turnId: string;
  threadKey: string;
  linkedInteraction?: WebChatInteraction;
}

export interface MainBotActionReceipt {
  id: string;
  action: string;
  summary: string;
  warning?: boolean;
  routeId?: string;
  taskId?: string;
  requestId?: string;
  runId?: string;
  channelId?: string;
  targetPage?: "workflows" | "board" | "channels";
  ts: string;
}

export interface MainBotInteractionController {
  askUserItems: MainBotAskUserCardItem[];
  proposalItems: MainBotActionProposalCardItem[];
  toolApprovalItems: WebChatInteraction[];
  busyKey: string;
  errorsByKey: Record<string, string>;
  lastReceipt: MainBotActionReceipt | null;
  dismissReceipt: () => void;
  onAnswerToolApproval: (
    interaction: WebChatInteraction,
    decision: "allow_once" | "allow_session" | "decline",
    declineWords?: string,
  ) => Promise<void>;
  onAnswerAskUser: (
    item: MainBotAskUserCardItem,
    response: Record<string, unknown>,
  ) => Promise<void>;
  onApproveProposal: (item: MainBotActionProposalCardItem, reviewEvent?: string) => Promise<void>;
  onRejectProposal: (item: MainBotActionProposalCardItem) => Promise<void>;
  onOpenPage?: (page: string) => void;
  onOpenTask?: (taskId: string) => void;
  onPreviewWorkflow?: (target: MainBotWorkflowPreviewTarget) => void;
}

function asRecord(val: unknown): Record<string, unknown> {
  return val && typeof val === "object" && !Array.isArray(val)
    ? (val as Record<string, unknown>)
    : {};
}

function text(val: unknown): string {
  return typeof val === "string" ? val.trim() : "";
}

function isWorkflowAction(action: string): boolean {
  return action === "workflow-start" || action === "task-workflow-start";
}

function findMatchingOption(
  req: Record<string, unknown>,
  optionId: string,
): Record<string, unknown> | null {
  if (!optionId) return null;
  const pools: unknown[] = [];
  if (Array.isArray(req.options)) pools.push(...req.options);
  if (Array.isArray(req.questions)) {
    for (const q of req.questions) {
      const qRec = asRecord(q);
      if (Array.isArray(qRec.options)) pools.push(...qRec.options);
    }
  }
  for (const item of pools) {
    const rec = asRecord(item);
    const id = text(rec.id) || text(rec.value) || text(rec.label);
    if (id && id === optionId) return rec;
  }
  return null;
}

interface UseMainBotInteractionsParams {
  deliveries: Delivery[];
  projectId: string;
  conversationId: string;
  effectiveThreadId: string;
  defaultThreadId: string;
  provider: string;
  pendingInteractions: WebChatInteraction[];
  overviewPendingPlans: Array<Record<string, unknown>>;
  onRefreshAll: () => Promise<void>;
  onFlashStatus: (msg: string) => void;
  onOpenPage?: (page: string) => void;
  onOpenTask?: (taskId: string) => void;
  onPreviewWorkflow?: (target: MainBotWorkflowPreviewTarget) => void;
}

export function useMainBotInteractions({
  deliveries,
  projectId,
  conversationId,
  effectiveThreadId,
  defaultThreadId,
  provider,
  pendingInteractions,
  overviewPendingPlans,
  onRefreshAll,
  onFlashStatus,
  onOpenPage,
  onOpenTask,
  onPreviewWorkflow,
}: UseMainBotInteractionsParams) {
  const { t } = useUiPreferences();
  const [pendingProposals, setPendingProposals] = useState<PendingKanbanProposal[]>([]);
  const [busyKey, setBusyKey] = useState("");
  const [errorsByKey, setErrorsByKey] = useState<Record<string, string>>({});
  const receiptScope = JSON.stringify([projectId, conversationId, effectiveThreadId]);
  const [receipt, saveReceipt] = useState<{ scope: string; value: MainBotActionReceipt } | null>(null);
  const lastReceipt = receipt?.scope === receiptScope ? receipt.value : null;

  const loadPendingProposals = useCallback(async () => {
    if (!projectId) return;
    try {
      const res = await getKanbanPendingProposals(projectId);
      setPendingProposals(Array.isArray(res.items) ? res.items : []);
    } catch {
      /* ignore transient fetch failure */
    }
  }, [projectId]);

  const threadMatches = useCallback(
    (rawThreadKey: unknown) => {
      const tk = text(rawThreadKey);
      if (!tk) return effectiveThreadId === defaultThreadId;
      return tk === effectiveThreadId;
    },
    [effectiveThreadId, defaultThreadId],
  );

  // 1. Tool approvals (native provider approvals)
  const toolApprovalItems = useMemo(
    () => pendingInteractions.filter((item) => item.kind === "tool_approval"),
    [pendingInteractions],
  );

  // 2. Ask-user / Plan requests (durable interactions + Kernel-emitted standalone pending plans)
  const askUserItems = useMemo<MainBotAskUserCardItem[]>(() => {
    const out: MainBotAskUserCardItem[] = [];
    const seenEventIds = new Set<string>();
    const seenRequestIds = new Set<string>();

    for (const inter of pendingInteractions) {
      if (inter.kind !== "ask_user") continue;
      const req = asRecord(inter.request);
      const reqEvId = text(req.request_event_id);
      const reqId = text(req.request_id);
      if (reqEvId) seenEventIds.add(reqEvId);
      if (reqId) seenRequestIds.add(reqId);
      out.push({
        key: `ask:${inter.interaction_id}:${inter.revision}`,
        interaction: inter,
        isDurable: true,
      });
    }

    for (const plan of overviewPendingPlans) {
      if (!threadMatches(plan.thread_key || plan.thread_id)) continue;
      const reqEvId = text(plan.request_event_id);
      const reqId = text(plan.request_id);
      if ((reqEvId && seenEventIds.has(reqEvId)) || (reqId && seenRequestIds.has(reqId))) {
        continue;
      }
      if (reqEvId) seenEventIds.add(reqEvId);
      if (reqId) seenRequestIds.add(reqId);
      const syntheticId = reqEvId || reqId || `plan-${out.length + 1}`;
      out.push({
        key: `plan:${syntheticId}:${Number(plan.revision || 1)}`,
        isDurable: false,
        interaction: {
          interaction_id: syntheticId,
          turn_id: text(plan.turn_id),
          attempt_id: "",
          kind: "ask_user",
          status: "pending",
          revision: Number(plan.revision || 1),
          request_digest: text(plan.request_digest),
          request: plan,
          response: {},
          currentness: {},
          created_at: text(plan.ts),
          updated_at: text(plan.ts),
        },
      });
    }
    return out.filter(({ interaction }) => {
      const req = asRecord(interaction.request);
      return req.subject_type !== "task_workflow" ||
        !matchesDelivery(deliveries, req.workflow_request_id, req.task_id, interaction.created_at);
    });
  }, [deliveries, pendingInteractions, overviewPendingPlans, threadMatches, projectId, conversationId, effectiveThreadId]);

  // 3. Action proposals (unified durable action_approval + Kernel pending-proposals, deduped)
  const proposalItems = useMemo<MainBotActionProposalCardItem[]>(() => {
    const durableByEvent = new Map<string, WebChatInteraction>();
    const durableByProposalId = new Map<string, WebChatInteraction>();
    const consumedDurable = new Set<string>();

    for (const inter of pendingInteractions) {
      if (inter.kind !== "action_approval") continue;
      const req = asRecord(inter.request);
      const peid = text(req.proposal_event_id);
      const pid = text(req.proposal_id);
      if (peid) durableByEvent.set(peid, inter);
      if (pid) durableByProposalId.set(pid, inter);
    }

    const items: MainBotActionProposalCardItem[] = [];
    for (const prop of pendingProposals) {
      if (!threadMatches(prop.thread_key)) continue;
      const linked =
        (prop.proposal_event_id ? durableByEvent.get(prop.proposal_event_id) : undefined)
        || (prop.proposal_id ? durableByProposalId.get(prop.proposal_id) : undefined);
      if (linked) consumedDurable.add(linked.interaction_id);
      items.push({
        key: `prop:${prop.proposal_event_id || prop.proposal_id}`,
        action: text(prop.action) || text(prop.requested_action),
        title: text(prop.title) || text(prop.action),
        reason: text(prop.reason),
        payload: asRecord(prop.payload),
        valid: prop.valid !== false,
        validationError: text(prop.validation_error),
        proposalId: text(prop.proposal_id),
        proposalEventId: text(prop.proposal_event_id),
        revision: prop.revision || 1,
        digest: prop.proposal_digest || "",
        turnId: text(prop.turn_id),
        threadKey: text(prop.thread_key) || effectiveThreadId,
        linkedInteraction: linked,
      });
    }

    for (const inter of pendingInteractions) {
      if (inter.kind !== "action_approval") continue;
      if (consumedDurable.has(inter.interaction_id)) continue;
      const req = asRecord(inter.request);
      const action = text(req.action) || text(req.requested_action) || "action";
      const payload = asRecord(req.payload);
      items.push({
        key: `inter-prop:${inter.interaction_id}:${inter.revision}`,
        action,
        title: text(req.title) || text(payload.title) || action,
        reason: text(req.reason) || text(req.summary),
        payload,
        valid: req.valid !== false,
        validationError: text(req.validation_error),
        proposalId: text(req.proposal_id),
        proposalEventId: text(req.proposal_event_id),
        turnId: inter.turn_id,
        threadKey: text(req.thread_key) || text(req.thread_id) || effectiveThreadId,
        linkedInteraction: inter,
      });
    }
    return items.filter(item => !isWorkflowAction(item.action)
      || !matchesDelivery(deliveries, item.payload.request_id, item.payload.task_id, item.linkedInteraction?.created_at));
  }, [deliveries, pendingInteractions, pendingProposals, threadMatches, effectiveThreadId]);

  const setKeyError = (key: string, message: string) => {
    setErrorsByKey((prev) => ({ ...prev, [key]: message }));
  };

  const onAnswerToolApproval = useCallback(
    async (
      interaction: WebChatInteraction,
      decision: "allow_once" | "allow_session" | "decline",
      declineWords?: string,
    ) => {
      const key = `tool:${interaction.interaction_id}:${interaction.revision}`;
      setBusyKey(key);
      setKeyError(key, "");
      try {
        const result = await answerWebChatInteraction(projectId, interaction.interaction_id, {
          request_digest: interaction.request_digest,
          revision: interaction.revision,
          response: {
            decision,
            approved: decision !== "decline",
            decline_words: declineWords || "",
            note: declineWords || "",
          },
          currentness: interaction.currentness || {},
        });
        onFlashStatus(
          result.consumed === false ? t("Already answered")
            : asRecord(result.resume).status === "resolved_recorded" ? t("Decision recorded. Provider delivery unconfirmed.")
            : decision === "decline"
            ? declineWords
              ? t("Declined with instructions")
              : t("Declined action")
            : decision === "allow_session"
              ? t("Approved for session")
              : t("Approved once"),
        );
        window.dispatchEvent(new Event(decisionChange));
        await Promise.all([onRefreshAll(), loadPendingProposals()]);
      } catch (err) {
        const msg = err instanceof Error ? err.message : t("Failed to answer approval");
        setKeyError(key, msg);
        onFlashStatus(msg);
      } finally {
        setBusyKey("");
      }
    },
    [projectId, onFlashStatus, onRefreshAll, loadPendingProposals, t],
  );

  const onAnswerAskUser = useCallback(
    async (item: MainBotAskUserCardItem, response: Record<string, unknown>) => {
      const { interaction, isDurable, key } = item;
      const req = asRecord(interaction.request);
      setBusyKey(key);
      setKeyError(key, "");
      try {
        const rawAnswers = Array.isArray(response.answers)
          ? (response.answers as Array<Record<string, unknown>>)
          : [];
        const first = rawAnswers[0] ? asRecord(rawAnswers[0]) : {};
        const optionId = text(response.option_id) || text(first.option_id);
        const questionId = text(response.question_id) || text(first.question_id) || text(req.question_id) || "question-1";
        const answerText = text(response.answer) || text(first.answer);
        const isSkipped = response.skipped === true;
        const isCustomOther =
          optionId === "other"
          || rawAnswers.some(a => a.option_id === "other" || (Array.isArray(a.option_ids) && a.option_ids.includes("other")));

        const matchedOpt = findMatchingOption(req, optionId);
        const effect = asRecord(matchedOpt?.effect);
        const submitAction =
          isSkipped || isCustomOther
            ? ""
            : text(effect.action) || text(matchedOpt?.submit_action) || text(req.submit_action);
        const submitMode =
          isSkipped || isCustomOther
            ? "continue"
            : (
                text(effect.mode)
                || text(matchedOpt?.submit_mode)
                || text(req.submit_mode)
                || (submitAction ? "apply" : "continue")
              ).toLowerCase();

        const requestEventId = text(req.request_event_id);
        const requestId = text(req.request_id);
        const skipChannel = isSkipped && req.subject_type === "channel_setup";
        const planResponse = {
          ...(skipChannel ? { skipped: true } : {}),
          request_event_id: requestEventId,
          request_id: requestId,
          revision: Number(req.revision || interaction.revision || 1),
          question_id: questionId,
          option_id: optionId,
          answer: answerText,
          answers: rawAnswers.map((a) => {
            const rec = asRecord(a);
            return {
              question_id: text(rec.question_id) || questionId,
              option_id: text(rec.option_id),
              answer: text(rec.answer),
            };
          }),
        };

        if (requestEventId && (skipChannel || (submitAction && submitMode !== "continue"))) {
          const applyRes = await postAction(
            "kanban-plan-apply",
            {
              project_id: projectId,
              conversation_id: conversationId,
              thread_id: effectiveThreadId,
              task_id: text(req.task_id) || undefined,
              plan_response: planResponse,
            },
            projectId,
          );
          if (applyRes.ok === false) {
            throw new Error(applyRes.reason || applyRes.status || "Failed to apply selected plan option");
          }
          if (isDurable) {
            await answerWebChatInteraction(projectId, interaction.interaction_id, {
              request_digest: interaction.request_digest,
              revision: interaction.revision,
              response: {
                answer: answerText,
                option_id: optionId,
                question_id: questionId,
                answers: planResponse.answers,
                plan_response: planResponse,
                ...(skipChannel ? { skipped: true } : { applied_action: submitAction }),
              },
              currentness: interaction.currentness || {},
              resume: false,
            });
          }
          onFlashStatus(
            skipChannel ? t("Skipped") : submitMode === "propose" && isWorkflowAction(submitAction)
              ? "Workflow route confirmed — approve launch proposal below"
              : submitMode === "propose"
                ? `Proposal ready for ${submitAction} — review & approve below`
                : `Applied ${submitAction}`,
          );
          window.dispatchEvent(new Event(decisionChange));
          await Promise.all([onRefreshAll(), loadPendingProposals()]);
          return;
        }

        if (isDurable) {
          const result = await answerWebChatInteraction(projectId, interaction.interaction_id, {
            request_digest: interaction.request_digest,
            revision: interaction.revision,
            response: {
              ...response,
              ...(requestEventId ? { plan_response: planResponse } : {}),
            },
            currentness: interaction.currentness || {},
          });
          onFlashStatus(result.consumed === false ? "Already answered"
            : ["queued", "accepted"].includes(text(asRecord(result.resume).status))
              ? isSkipped ? "Skipped question — resuming agent" : "Answer submitted — resuming agent"
              : "Answer recorded. Check the turn for its outcome.");
          window.dispatchEvent(new Event(decisionChange));
          await Promise.all([onRefreshAll(), loadPendingProposals()]);
          return;
        }

        // Non-durable Kernel plan answered with "continue" / "other" -> continue conversation
        await postAction(
          "chat-orchestrator",
          {
            project_id: projectId,
            conversation_id: conversationId,
            thread_key: effectiveThreadId,
            backend: provider,
            message: `Plan: ${text(req.question) || "Clarification"}\nAnswer: ${answerText || "Continue without action"}`,
            plan_response: planResponse,
            async_run: true,
          },
          projectId, effectiveThreadId,
        );
        onFlashStatus("Sent answer to Agent");
        window.dispatchEvent(new Event(decisionChange));
        await Promise.all([onRefreshAll(), loadPendingProposals()]);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to submit answer";
        setKeyError(key, msg);
        onFlashStatus(msg);
      } finally {
        setBusyKey("");
      }
    },
    [projectId, conversationId, effectiveThreadId, provider, onFlashStatus, onRefreshAll, loadPendingProposals, t],
  );

  const onApproveProposal = useCallback(
    async (item: MainBotActionProposalCardItem, reviewEvent?: string) => {
      if (!item.valid) return;
      const setLastReceipt = (value: MainBotActionReceipt) => saveReceipt({ scope: receiptScope, value });
      setBusyKey(item.key);
      setKeyError(item.key, "");
      try {
        const actionPayload: Record<string, unknown> = {
          ...item.payload,
          project_id: text(item.payload.project_id) || projectId,
          conversation_id: text(item.payload.conversation_id) || conversationId,
          thread_id: text(item.payload.thread_id) || item.threadKey || effectiveThreadId,
          run_id: text(item.payload.run_id) || item.turnId || undefined,
          proposal_event_id: item.proposalEventId || undefined,
          source: text(item.payload.source) || "main-bot-proposal",
          ...(item.action === "create-task" && item.proposalEventId && {
            idempotency_key: "chat-create-" + encodeURIComponent(JSON.stringify([receiptScope, item.proposalEventId])),
          }),
          ...(isWorkflowAction(item.action) && {
            prd_review_event_id: reviewEvent || undefined,
            idempotency_key: "chat-launch-" + encodeURIComponent(JSON.stringify([
              receiptScope, item.action, item.proposalEventId || item.proposalId || item.key,
              ...(reviewEvent ? [reviewEvent] : []),
            ])),
          }),
        };
        const res = await postAction(item.action, actionPayload, projectId, effectiveThreadId);
        if (res.ok === false || res.status === "duplicate_pending") {
          throw new Error(res.reason || res.status || `Action ${item.action} failed`);
        }

        const preparationId = preparationRequestId(item.action, res);
        if (preparationId) {
          setLastReceipt({
            id: item.proposalEventId || preparationId, action: item.action,
            summary: t("Workflow requested. Review the plan before starting."),
            requestId: preparationId, targetPage: "workflows", ts: new Date().toISOString(),
          });
        }
        if (item.linkedInteraction) {
          await answerWebChatInteraction(projectId, item.linkedInteraction.interaction_id, {
            request_digest: item.linkedInteraction.request_digest,
            revision: item.linkedInteraction.revision,
            response: {
              decision: "approved",
              action: item.action,
              proposal_id: item.proposalId,
              proposal_event_id: item.proposalEventId,
              applied_action: item.action,
            },
            currentness: item.linkedInteraction.currentness || {},
            resume: false,
          });
        }

        const resRec = res as unknown as Record<string, unknown>;
        const wfReq = asRecord(resRec.workflow_request);
        const routeId = text(resRec.route_id) || text(item.payload.route_id);
        const taskId = text(resRec.task_id) || (item.action === "create-task" ? "" : text(item.payload.task_id));
        const requestId = text(resRec.request_id) || text(wfReq.request_id);
        const runId = text(resRec.workflow_run_id) || text(resRec.run_id) || text(resRec.research_id);
        const channelId = text(resRec.channel_id);

        if (isWorkflowAction(item.action)) {
          const refLabel = [routeId && `route ${routeId}`, runId || requestId].filter(Boolean).join(" · ");
          setLastReceipt({
            id: `rcpt-${Date.now()}`,
            action: item.action,
            summary: refLabel ? `Workflow start requested (${refLabel})` : "Workflow start requested",
            routeId,
            taskId,
            requestId,
            runId,
            targetPage: "workflows",
            ts: new Date().toISOString(),
          });
          onFlashStatus(refLabel ? `Workflow start requested · ${refLabel}` : "Workflow start requested");
        } else if (item.action === "create-task") {
          const preparation = asRecord(resRec.workflow_preparation);
          const expected = item.payload.prepare_workflow === true || Object.keys(preparation).length > 0;
          const preparedId = text(preparation.request_id);
          const failed = preparation.ok === false || ["preparation_failed", "preparation_blocked"].includes(text(preparation.status));
          const warning = expected && (failed || !preparedId);
          const step = !expected ? "" : !warning ? t("Workflow requested. Review the plan before starting.")
            : text(preparation.reason).includes("does not match the approved task and origin")
              ? t("Workflow request failed. Return to the original PRD approval and bind this task before retrying.")
              : failed ? t("Workflow request failed. Check the task before retrying.") + " " + text(preparation.reason)
              : t("Workflow request unconfirmed. Check this task before retrying.");
          const summary = [t("Task created") + " (" + (taskId || item.title) + ")", step].filter(Boolean).join(" · ");
          setLastReceipt({
            id: `rcpt-${Date.now()}`,
            action: item.action,
            summary, warning, taskId,
            requestId: preparedId,
            targetPage: "board",
            ts: new Date().toISOString(),
          });
          onFlashStatus(summary);
        } else if (channelId || item.action.startsWith("channel-")) {
          setLastReceipt({
            id: `rcpt-${Date.now()}`,
            action: item.action,
            summary: channelId ? `Channel ready (${channelId})` : `Executed ${item.action}`,
            channelId,
            targetPage: "channels",
            ts: new Date().toISOString(),
          });
          onFlashStatus(channelId ? `Channel ready · ${channelId}` : `Applied ${item.action}`);
        } else if (!preparationId) {
          onFlashStatus(`Executed ${item.action}`);
        }

        window.dispatchEvent(new Event(decisionChange));
        await Promise.all([onRefreshAll(), loadPendingProposals()]);
      } catch (err) {
        const msg = err instanceof Error ? err.message : `Failed to run ${item.action}`;
        setKeyError(item.key, msg);
        onFlashStatus(msg);
      } finally {
        setBusyKey("");
      }
    },
    [projectId, conversationId, effectiveThreadId, receiptScope, t, onFlashStatus, onRefreshAll, loadPendingProposals],
  );

  const onRejectProposal = useCallback(
    async (item: MainBotActionProposalCardItem) => {
      setBusyKey(item.key);
      setKeyError(item.key, "");
      try {
        if (item.proposalEventId) {
          const res = await postAction(
            "kanban-proposal-dismiss",
            {
              project_id: projectId,
              proposal_event_id: item.proposalEventId,
              reason: "rejected from Agent",
            },
            projectId,
          );
          if (res.ok === false) {
            throw new Error(res.reason || res.status || "Failed to dismiss proposal");
          }
        }
        if (item.linkedInteraction) {
          await answerWebChatInteraction(projectId, item.linkedInteraction.interaction_id, {
            request_digest: item.linkedInteraction.request_digest,
            revision: item.linkedInteraction.revision,
            response: {
              decision: "rejected",
              action: item.action,
              proposal_id: item.proposalId,
              proposal_event_id: item.proposalEventId,
              applied_action: "kanban-proposal-dismiss",
            },
            currentness: item.linkedInteraction.currentness || {},
            resume: false,
          });
        }
        onFlashStatus(`Dismissed ${item.action} proposal`);
        window.dispatchEvent(new Event(decisionChange));
        await Promise.all([onRefreshAll(), loadPendingProposals()]);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to dismiss proposal";
        setKeyError(item.key, msg);
        onFlashStatus(msg);
      } finally {
        setBusyKey("");
      }
    },
    [projectId, onFlashStatus, onRefreshAll, loadPendingProposals],
  );

  const controller: MainBotInteractionController = useMemo(
    () => ({
      askUserItems,
      proposalItems,
      toolApprovalItems,
      busyKey,
      errorsByKey,
      lastReceipt,
      dismissReceipt: () => saveReceipt(null),
      onAnswerToolApproval,
      onAnswerAskUser,
      onApproveProposal,
      onRejectProposal,
      onOpenPage,
      onOpenTask,
      onPreviewWorkflow,
    }),
    [
      askUserItems,
      proposalItems,
      toolApprovalItems,
      busyKey,
      errorsByKey,
      lastReceipt,
      onAnswerToolApproval,
      onAnswerAskUser,
      onApproveProposal,
      onRejectProposal,
      onOpenPage,
      onOpenTask,
      onPreviewWorkflow,
    ],
  );

  return {
    controller,
    loadPendingProposals,
    hasPendingCards:
      askUserItems.length > 0
      || proposalItems.length > 0
      || toolApprovalItems.length > 0
      || Boolean(lastReceipt),
  };
}
