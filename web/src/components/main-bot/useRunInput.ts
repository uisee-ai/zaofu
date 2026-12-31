import { useRef, useState } from "react";
import { controlWebChatTurn, enqueueWebChatMessage, WebChatMutationError } from "../../api/client";
import { pendingReceipts } from "../../api/mainBotReceipts";
import type { WebChatQueueItem, WebChatTurn } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import type { SerializedComposerPayload } from "./turnProjection";

type Input = SerializedComposerPayload & {
  provider: string;
  model?: string;
  effort?: string;
  profile: string;
};

type Attempt = {
  key: string;
  scope: string;
  input: Input;
  mode: "steer" | "queue";
  turnId: string;
  attemptId?: string;
};

export function useRunInput(projectId: string, conversationId: string, threadId: string, checkoutId?: string) {
  const { t } = useUiPreferences();
  const scope = JSON.stringify([projectId, conversationId, threadId, checkoutId]);
  const [uncertain, setUncertain] = useState<Attempt | null>(null);
  const busy = useRef(false);
  const pending = uncertain?.scope === scope ? uncertain : null;

  async function promote(turn: WebChatTurn, item: WebChatQueueItem) {
    if (busy.current || pendingReceipts(projectId, threadId).some(r => r.kind === "steer")) {
      return t("Delivery unconfirmed. Check before resending.");
    }
    if (item.state !== "queued" || item.thread_id !== threadId || item.project_id !== projectId
      || item.conversation_id !== conversationId || !turn.current_attempt_id) {
      return t("The queue changed. Check the latest messages.");
    }
    busy.current = true;
    try {
      // Reserve this exact queue entry on the server. Never cancel and repost its text.
      const response = await controlWebChatTurn(projectId, turn.turn_id, {
        operation: "steer", native_steer: true, queue_id: item.queue_id, message: item.message,
        expected_attempt_id: turn.current_attempt_id, idempotency_key: crypto.getRandomValues(new Uint32Array(4)).join("-"),
      }, threadId);
      const status = (response.receipt as { status?: string } | undefined)?.status;
      if (status === "delivered") return t("Delivered to the active turn. Verify the final output separately.");
      if (status === "rejected" || status === "unavailable") return t("Could not send now. The message is still queued.");
    } catch (error) {
      if (error instanceof WebChatMutationError && [400, 401, 403, 404, 409, 422].includes(error.status)) {
        return error.status === 409 ? t("The queue changed. Check the latest messages.") : error.message;
      }
    } finally {
      busy.current = false;
    }
    return t("Delivery unconfirmed. Check before resending.");
  }

  async function submit(mode: Attempt["mode"], turn: WebChatTurn | null, input: Input) {
    const message = input.composedMessage;
    if (busy.current) return;
    if (pendingReceipts(projectId, threadId).some((item) => item.kind === mode)) {
      return { notice: t("Delivery unconfirmed. Check before resending."), clearDraft: false };
    }
    if (!turn || (turn.thread_id && turn.thread_id !== threadId)
        || (turn.project_id && turn.project_id !== projectId)
        || (turn.conversation_id && turn.conversation_id !== conversationId)) {
      return { notice: t("The active turn changed. Review your draft."), clearDraft: false };
    }
    if (mode === "steer" && input.attachmentsPayload.length) {
      return { notice: t("Queue attachments for the next turn."), clearDraft: false };
    }
    const request = {
      key: crypto.getRandomValues(new Uint32Array(4)).join("-"), scope, mode, input,
      turnId: turn.turn_id, attemptId: turn.current_attempt_id,
    };
    busy.current = true;
    try {
      if (mode === "queue") {
        const response = await enqueueWebChatMessage(projectId, {
          conversation_id: conversationId, thread_id: threadId, checkout_id: checkoutId,
          source_turn_id: request.turnId, idempotency_key: request.key, message,
          backend: input.provider, model: input.model, reasoning_effort: input.effort,
          permission_profile: input.profile, attachments: input.attachmentsPayload,
          image_inputs: input.imageInputs.length ? input.imageInputs : undefined,
        }, threadId);
        if (!response.item?.queue_id) throw new Error();
        setUncertain(null);
        return { notice: t("Queued for the next turn."), clearDraft: true };
      }
      const response = await controlWebChatTurn(projectId, request.turnId, {
        operation: "steer", native_steer: true, message, idempotency_key: request.key,
        expected_attempt_id: request.attemptId,
      }, threadId);
      const status = (response.receipt as { status?: string } | undefined)?.status;
      if (status === "delivered") {
        setUncertain(null);
        return { notice: t("Delivered to the active turn. Verify the final output separately."), clearDraft: true };
      }
      if (status === "unavailable" || status === "rejected") {
        setUncertain(null);
        return { notice: status === "rejected" ? t("The provider declined this update. Retry or queue it.")
          : t("This turn is not ready for updates. Retry or queue it."), clearDraft: false };
      }
    } catch (error) {
      if (error instanceof WebChatMutationError && [400, 401, 403, 404, 409, 422].includes(error.status)) {
        setUncertain(null);
        return { notice: error.status === 409 ? t("The active turn changed. Review your draft.") : error.message,
          clearDraft: false };
      }
      // The scoped handle survives refresh. Checking it must not repeat the write.
    } finally {
      busy.current = false;
    }
    setUncertain(request);
    return { notice: t("Delivery unconfirmed. Your draft is saved here."), clearDraft: false };
  }

  function textRestriction(enabled: boolean, supported: boolean, mode: "send" | "steer" | "queue",
                           active: WebChatTurn | null, message: string, attachments: number) {
    if (enabled && !supported) return t("Text only is unavailable for this agent.");
    if ((enabled && (mode !== "send" || active || attachments || message.startsWith("/")))
      || (active?.request?.payload?.text_only && mode !== "send")) {
      return t("Send plain text after the current turn, without attachments or commands.");
    }
    return "";
  }

  function sendError(error: unknown) {
    if (error instanceof WebChatMutationError) {
      if (error.kind === "web_authorization") return t("Dashboard authorization failed. Check your web session or action token.");
      if (error.kind === "provider_credentials") return t("Check the selected agent’s login or provider credentials.") + " " + error.message;
      if (error.kind === "unsupported_text_only") return t("Text only is unavailable for this agent.");
    }
    return error instanceof Error ? error.message : "Failed to send message";
  }
  return { pending, submit, promote, textRestriction, sendError, dismiss: () => setUncertain(null) };
}
