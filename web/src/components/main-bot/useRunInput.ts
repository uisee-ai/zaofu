import { useRef, useState } from "react";
import { controlWebChatTurn, enqueueWebChatMessage, WebChatMutationError } from "../../api/client";
import type { WebChatTurn } from "../../api/types";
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

  async function submit(mode: Attempt["mode"], turn: WebChatTurn | null, input: Input) {
    const message = input.composedMessage;
    if (busy.current) return;
    let request = pending?.mode === mode && pending.input.composedMessage === message ? pending : null;
    if (!request) {
      if (!turn || (turn.thread_id && turn.thread_id !== threadId)
          || (turn.project_id && turn.project_id !== projectId)
          || (turn.conversation_id && turn.conversation_id !== conversationId)) {
        return { notice: t("The active turn changed. Review your draft."), clearDraft: false };
      }
      if (mode === "steer" && input.attachmentsPayload.length) {
        return { notice: t("Queue attachments for the next turn."), clearDraft: false };
      }
      request = {
        key: crypto.getRandomValues(new Uint32Array(4)).join("-"), scope, mode, input,
        turnId: turn.turn_id, attemptId: turn.current_attempt_id,
      };
    }
    const original = request.input;
    const unchanged = input === original || JSON.stringify(input) === JSON.stringify(original);
    busy.current = true;
    try {
      if (mode === "queue") {
        const response = await enqueueWebChatMessage(projectId, {
          conversation_id: conversationId, thread_id: threadId, checkout_id: checkoutId,
          source_turn_id: request.turnId, idempotency_key: request.key, message,
          backend: original.provider, model: original.model, reasoning_effort: original.effort,
          permission_profile: original.profile, attachments: original.attachmentsPayload,
          image_inputs: original.imageInputs.length ? original.imageInputs : undefined,
        });
        if (!response.item?.queue_id) throw new Error();
        setUncertain(null);
        return { notice: t("Queued for the next turn."), clearDraft: unchanged };
      }
      const response = await controlWebChatTurn(projectId, request.turnId, {
        operation: "steer", native_steer: true, message, idempotency_key: request.key,
        expected_attempt_id: request.attemptId,
      });
      const status = (response.receipt as { status?: string } | undefined)?.status;
      if (status === "delivered") {
        setUncertain(null);
        return { notice: t("Delivered to the active turn."), clearDraft: unchanged };
      }
      if (status === "unavailable" || status === "rejected") {
        setUncertain(null);
        return { notice: status === "rejected" ? t("The provider declined this update. Retry or queue it.")
          : t("This turn is not ready for updates. Retry or queue it."), clearDraft: false };
      }
    } catch (error) {
      if (error instanceof WebChatMutationError && [400, 403, 404, 409, 422].includes(error.status)) {
        setUncertain(null);
        return { notice: error.status === 409 ? t("The active turn changed. Review your draft.") : error.message,
          clearDraft: false };
      }
      // A lost HTTP response can follow a successful submission. Reuse its key.
    } finally {
      busy.current = false;
    }
    setUncertain(request);
    return { notice: t("Delivery unconfirmed. Your draft is saved here."), clearDraft: false };
  }
  return { pending, submit, dismiss: () => setUncertain(null) };
}
