import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUp, CornerUpRight, ListPlus, Loader2, Square } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";

interface ComposerAction {
  activeRunId: string | null;
  hasDraft: boolean;
  hasAttachments: boolean;
  canSteer: boolean;
  checkoutReady: boolean;
  blocked: boolean;
  onSubmit: (mode: "send" | "steer" | "queue") => Promise<void>;
  onStopRun: () => Promise<boolean>;
  onForceStopRun: () => Promise<boolean>;
  flashToast: (message: string) => void;
}

type StopRequest = { id: string; stage: "stopping" | "ready" | "forcing" };

export function useComposerAction({
  activeRunId, hasDraft, hasAttachments, canSteer, checkoutReady, blocked,
  onSubmit, onStopRun, onForceStopRun, flashToast,
}: ComposerAction) {
  const { preferences: { followUpMode }, t } = useUiPreferences();
  const sendQueueHeadRef = useRef<(() => void) | null>(null);
  const pointerAction = useRef<string>();
  const [modified, setModified] = useState(false);
  const [request, setRequest] = useState<StopRequest>();
  const stopping = request?.id === activeRunId ? request : undefined;
  const stops = Boolean(activeRunId && (!hasDraft || stopping));
  const force = stopping?.stage === "ready";

  useEffect(() => {
    const update = (event: globalThis.KeyboardEvent) => setModified(event.ctrlKey || event.metaKey);
    const reset = () => setModified(false);
    window.addEventListener("keydown", update, true);
    window.addEventListener("keyup", update, true);
    window.addEventListener("blur", reset);
    return () => {
      window.removeEventListener("keydown", update, true);
      window.removeEventListener("keyup", update, true);
      window.removeEventListener("blur", reset);
    };
  }, []);

  useEffect(() => { setRequest(undefined); }, [activeRunId]);
  useEffect(() => {
    if (stopping?.stage !== "stopping") return;
    const timer = window.setTimeout(() => setRequest({ ...stopping, stage: "ready" }), 10_000);
    return () => window.clearTimeout(timer);
  }, [stopping]);

  async function stop(escalate: boolean) {
    if (!activeRunId || (stopping && !escalate)) return;
    const next: StopRequest = { id: activeRunId, stage: escalate ? "forcing" : "stopping" };
    setRequest(next);
    const accepted = await (escalate ? onForceStopRun() : onStopRun());
    if (!accepted) setRequest((current) => current === next ? stopping : current);
  }

  const supportsSteer = canSteer && !hasAttachments;
  const fallback = hasAttachments ? t("Queue attachments for the next turn.")
    : t("Live updates unavailable. Queue for the next turn.");
  const alternateMode = followUpMode === "steer" ? "queue" : "steer";

  function dispatch(alternate: boolean) {
    if (!activeRunId) return "send";
    if (!supportsSteer) return "queue";
    return alternate ? alternateMode : followUpMode;
  }

  function canSend(mode: string) {
    return hasDraft && !blocked && !stopping && (mode === "steer" || checkoutReady);
  }

  function send(alternate: boolean) {
    const mode = dispatch(alternate);
    if (!canSend(mode)) return;
    if (mode === "queue" && (alternate ? alternateMode : followUpMode) === "steer") flashToast(fallback);
    void onSubmit(mode);
  }

  function handleActionKey(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Escape" && activeRunId) {
      event.preventDefault();
      void stop(false);
      return;
    }
    if (event.key !== "Enter") return;
    const alternate = event.ctrlKey || event.metaKey;
    if (event.shiftKey && !alternate) return;
    event.preventDefault();
    // An empty alternate chord must never promote the message it just queued.
    if (alternate && (event.shiftKey || !hasDraft)) {
      if (activeRunId && canSteer && !blocked && !stopping && (event.shiftKey || followUpMode === "queue")) {
        sendQueueHeadRef.current?.();
      }
      return;
    }
    send(alternate);
  }

  const mode = dispatch(modified);
  const action = stops ? force ? "force-stop" : "stop" : mode;
  const target = `${activeRunId}:${action}`;
  const preview = modified && activeRunId && supportsSteer;
  const alternateKey = /mac/i.test(navigator.platform) ? "⌘Enter" : "Ctrl+Enter";
  const labels = {
    send: t("Send message"),
    queue: t("Queue follow-up message"),
    steer: t("Steer current run"),
    stop: t(stopping ? "Stopping…" : "Stop current generation"),
    "force-stop": t("Force stop"),
  };
  const name = labels[action];
  let title = `${name} (Enter)`;
  if (force) title = t("Force terminate stuck run immediately");
  else if (stopping) title = t("Stopping… Force stop unlocks after 10s");
  else if (stops) title = `${name} (Esc)`;
  else if (activeRunId && !supportsSteer) title += ` · ${fallback}`;
  else if (activeRunId) {
    const other = labels[dispatch(!modified)];
    title = `${name} (${modified ? alternateKey : "Enter"}) · ${other} (${modified ? "Enter" : alternateKey})`;
  }

  const Icon = preview ? mode === "steer" ? CornerUpRight : ListPlus : ArrowUp;
  const button = (
    <button type="button" className={force ? "mb-send-btn mb-btn-force-stop" : "mb-send-btn"}
      data-testid={`mb-${action}-btn`} aria-label={name} title={title}
      disabled={stops ? Boolean(stopping && !force) : !canSend(mode)}
      onPointerDown={() => { pointerAction.current = target; }}
      onMouseDown={(event) => event.preventDefault()}
      onKeyDown={(event) => { if (event.repeat) event.preventDefault(); }}
      onClick={(event) => {
        // A second click or a late pointer release must never turn Send into Stop.
        if (event.detail > 1 || (event.detail && pointerAction.current !== target)) return;
        if (stops) void stop(force);
        else send(event.ctrlKey || event.metaKey);
      }}>
      {!stops ? <Icon size={18} /> : stopping && !force ? <Loader2 className="composer-submit-spin" size={16} />
        : <Square size={12} fill="currentColor" />}
    </button>
  );
  return { button, handleActionKey, sendQueueHeadRef };
}
