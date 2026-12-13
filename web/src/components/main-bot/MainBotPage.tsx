import { useThreadOverview } from "./useThreadOverview";
import { DeliveryContext, useThreadDelivery, useThreadDraft } from "./useThreadDelivery";
import { buildTerminalHandoff, terminalSessionId } from "./terminalHandoff";
import { useChatReviews } from "./useChatReviews";
import { useThreadPrd } from "./PrdReviewCard";
import { useThreadWorkflows } from "./ThreadWorkflows";
import { useChatPanels, useContextTabs } from "./useChatPanels";
import { useReviewDiff } from "./useReviewDiff";
import { isCurrentNote, reviewChip } from "./reviewModel";
import { useRunInput } from "./useRunInput";
import { MainBotReceipts, useDeliveryReceipts } from "./MainBotReceipts";
import { useChatCheckout } from "./CheckoutBar";
import { PageReview } from "./PageReview";
import { currentContextUsage } from "./contextUsage";
import { chatTitle } from "./types";
import { useUiPreferences } from "../../app/UiPreferences";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelWebChatQueue,
  controlWebChatTurn,
  forkWebChatMessage,
  getWebChatRuntime,
  postAction,
} from "../../api/client";
import {
  clearMainBotThread,
  compactMainBotThread,
  createMainBotThread,
  getMainBotMemory,
  listMainBotCheckpoints,
  patchMainBotThread,
  type MainBotCheckpoint,
  type MainBotMemoryResponse,
  type MainBotThreadSummary,
  type ThreadAttentionBucket,
} from "../../api/mainBotClient";
import type { RecentEvent, Snapshot, WebChatInteraction, WebChatRuntime } from "../../api/types";
import { allBoardTasks } from "../../app/shared";
import type { TerminalHandoffRequest } from "../terminal/TerminalDrawer";
import { useAgentModelPicker } from "./useAgentModelPicker";
import { MainBotComposer } from "./MainBotComposer";
import { MainBotHeader } from "./MainBotHeader";
import { MainBotRewindModal } from "./MainBotRewindModal";
import { MainBotRightSurface } from "./MainBotRightSurface";
import { MainBotTimeline } from "./MainBotTimeline";
import { ThreadAttentionSidebar } from "./ThreadAttentionSidebar";
import { buildRenderedTurns, serializeComposerChips } from "./turnProjection";
import { useMainBotEventStream } from "./useMainBotEventStream";
import { useMainBotInteractions } from "./useMainBotInteractions";
import {
  PERMISSION_TIERS,
  type ComposerChip,
  type MainBotRenderedTurn,
  type MainBotWorkflowPreviewTarget,
  type PermissionTier,
  type ReviewNote,
  type SideChatMessage,
} from "./types";

export interface MainBotPageProps {
  projectId: string;
  projectName: string;
  snapshot: Snapshot | null;
  events: RecentEvent[];
  onOpenTerminal: (handoff?: TerminalHandoffRequest) => void;
  consumeTerminalQuote?: (project: string, target: string) => string;
  onNeedsYouCountChange?: (count: number) => void;
  onOpenPage?: (page: string) => void;
  externalThreadId?: string;
  externalThreadNonce?: number;
  externalNewChatNonce?: number;
  openStash: boolean;
  onStashOpened: () => void;
}

const EMPTY_COUNTS: Record<ThreadAttentionBucket, number> = {
  needs_you: 0,
  working: 0,
  pinned: 0,
  active: 0,
  settled: 0,
  archived: 0,
};

export function MainBotPage({
  projectId,
  projectName,
  snapshot,
  events,
  onOpenTerminal,
  consumeTerminalQuote,
  onNeedsYouCountChange,
  onOpenPage,
  externalThreadId,
  externalThreadNonce,
  externalNewChatNonce,
  openStash,
  onStashOpened,
}: MainBotPageProps) {
  const { t } = useUiPreferences();
  const { shell, compact, sidebarOpen, rightOpen, setRightOpen, toggleSidebar, closeThreadList } = useChatPanels();
  const { overview, activeThreadId, setActiveThreadId, includeArchived, setIncludeArchived, loadOverview } =
    useThreadOverview(projectId, onNeedsYouCountChange);
  const [lastRuntime, setRuntime] = useState<{scope: string; data: WebChatRuntime}>();
  const [checkpoints, setCheckpoints] = useState<MainBotCheckpoint[]>([]);
  const [memory, setMemory] = useState<MainBotMemoryResponse | null>(null);

  // Composer state — default provider is Codex per owner preference
  const [pendingChips, setChips] = useState<ComposerChip[]>([]);
  const [permissionTier, setPermissionTier] = useState<PermissionTier>("ask");
  const [sending, setSending] = useState(false);

  // Local transient state (dividers, optimistic turns, rewind modal, review notes, side chat, preview html)
  const [localDividers, setLocalDividers] = useState<MainBotRenderedTurn[]>([]);
  const [optimisticTurns, setOptimisticTurns] = useState<MainBotRenderedTurn[]>([]);
  const [rewindTarget, setRewindTarget] = useState<{
    prompt?: string;
    checkpoint: MainBotCheckpoint | null;
  } | null>(null);
  const [reviewNotes, setReviewNotes] = useState<ReviewNote[]>([]);
  const [sideMessages, setSideMessages] = useState<SideChatMessage[]>([]);
  const [sideBusy, setSideBusy] = useState(false);
  const [previewSourceHtml, setPreviewSourceHtml] = useState("");
  const [statusBanner, setStatusBanner] = useState<string>("");

  const conversationId = overview?.conversation_id || `kanban-agent:${projectId}`;
  const effectiveThreadId = activeThreadId || overview?.default_thread_id || `kanban:${projectId}`;
  const [draft, setDraft] = useThreadDraft(projectId, effectiveThreadId);
  const workflowScope = JSON.stringify([projectId, conversationId, effectiveThreadId]);
  const currentScope = useRef(workflowScope);
  currentScope.current = workflowScope;
  const { rightTab, userActionRevision, openRightTabByUser, selectTool, openWorkflow,
    workflowPreviewTarget, setWorkflowPreviewTarget } = useContextTabs(workflowScope, rightOpen, setRightOpen);
  const prd = useThreadPrd(projectId, effectiveThreadId, events);
  const [matched, setMatched] = useState<MainBotWorkflowPreviewTarget | null>(null);
  const checkout = useChatCheckout(projectId, effectiveThreadId);
  const checkoutId = checkout.selected?.id;
  const delivery = useThreadDelivery(projectId, effectiveThreadId, events, checkout.selected);
  const [submitted, setSubmitted] = useState("");
  const workflowEvent = events.find(event => event.type?.startsWith("workflow."));
  const history = useThreadWorkflows({ projectId, conversationId, threadId: effectiveThreadId },
    JSON.stringify([workflowEvent?.id, submitted, workflowPreviewTarget?.requestId, rightOpen && rightTab === "workflow"]));
  const runtimeScope = JSON.stringify([workflowScope, checkoutId]);
  const runtime = lastRuntime?.scope === runtimeScope ? lastRuntime.data : null;
  const chips = pendingChips.filter((chip) => (!chip.attachmentScope || chip.attachmentScope === workflowScope)
    && (!chip.reviewNotes || chip.reviewNotes.every((note) =>
      note.projectId === projectId && note.threadId === effectiveThreadId && note.checkoutId === checkoutId)));
  const screenshot = chips.find((chip) => chip.kind === "image" && chip.dataUrl);
  const annotation = chips.find(({ pageAnnotation: note }) => note && note.projectId === projectId
    && note.threadId === effectiveThreadId && note.checkoutId === checkoutId);
  const runInput = useRunInput(projectId, conversationId, effectiveThreadId, checkoutId);
  const receipts = useDeliveryReceipts(projectId, effectiveThreadId);
  const uncertain = receipts.items.find((item) => item.kind === runInput.pending?.mode);
  const activeThread: MainBotThreadSummary | null = useMemo(
    () => overview?.threads.find((t) => t.thread_id === effectiveThreadId) ?? null,
    [overview, effectiveThreadId],
  );

  const picker = useAgentModelPicker(projectId, effectiveThreadId, activeThread?.latest_backend, snapshot?.runtime.agent_surface?.backends);
  const { provider, effort: selectedEffort } = picker;
  const selectedModel = picker.model?.model;

  const flashStatus = useCallback((msg: string) => {
    setStatusBanner(msg);
    window.setTimeout(() => setStatusBanner((cur) => (cur === msg ? "" : cur)), 3200);
  }, []);

  // Consume TerminalDrawer quote if user quoted terminal text to Main Bot
  useEffect(() => {
    if (!consumeTerminalQuote || !projectId) return;
    const quoted = consumeTerminalQuote(projectId, "main_bot:default");
    if (quoted) {
      setChips((prev) => [
        ...prev,
        {
          id: `term-quote:${Date.now()}`,
          kind: "quote",
          label: "Terminal quote",
          detail: quoted.slice(0, 120),
          value: quoted,
        },
      ]);
      flashStatus("Terminal selection attached to Composer");
    }
  }, [consumeTerminalQuote, flashStatus]);

  const runtimeRequest = useRef(0);
  const loadRuntime = useCallback(async () => {
    if (!projectId || !effectiveThreadId) return;
    try {
      const request = ++runtimeRequest.current;
      const data = await getWebChatRuntime(projectId, {
        conversationId,
        threadId: effectiveThreadId,
        surface: "kanban_agent",
        checkoutId,
      });
      if (request !== runtimeRequest.current || (data.project_id && data.project_id !== projectId)
        || (data.thread_id && data.thread_id !== effectiveThreadId)
        || (checkoutId && data.checkout_id && data.checkout_id !== checkoutId)) return;
      setRuntime({scope: runtimeScope, data});
      setOptimisticTurns([]);
    } catch {
      /* ignore transient fetch failure */
    }
  }, [projectId, conversationId, effectiveThreadId, checkoutId, runtimeScope]);

  const review = useReviewDiff(projectId, effectiveThreadId, checkoutId);
  const { diff, loadDiff } = review;

  const loadCheckpoints = useCallback(async () => {
    if (!projectId || !effectiveThreadId) return;
    try {
      const res = await listMainBotCheckpoints(projectId, effectiveThreadId);
      setCheckpoints(res.checkpoints || []);
    } catch {
      setCheckpoints([]);
    }
  }, [projectId, effectiveThreadId]);

  const loadMemory = useCallback(async () => {
    if (!projectId) return;
    try {
      setMemory(await getMainBotMemory(projectId));
    } catch {
      /* ignore */
    }
  }, [projectId]);

  // Initial load & project change reset
  useEffect(() => {
    setLocalDividers([]);
    setOptimisticTurns([]);
    void loadMemory();
  }, [projectId, loadMemory]);

  // Reload thread-scoped runtime & checkpoints when switching threads
  useEffect(() => {
    setLocalDividers([]);
    setOptimisticTurns([]);
    setPreviewSourceHtml("");
    setSideMessages([]);
    setMatched(null);
    void loadCheckpoints();
  }, [workflowScope, loadCheckpoints]);

  useEffect(() => { void loadRuntime(); }, [loadRuntime]);

  // Honor external thread switches triggered from global Cmd+K palette
  useEffect(() => {
    if (externalThreadNonce && externalThreadId) {
      setActiveThreadId(externalThreadId);
    }
  }, [externalThreadId, externalThreadNonce]);

  const activeTurn = useMemo(
    () =>
      (runtime?.turns ?? []).find((t) =>
        ["queued", "submitted", "claimed", "running", "streaming", "resume_queued", "retry_wait"].includes(
          String(t.state || ""),
        ),
      ) ?? null,
    [runtime],
  );

  const pendingInteractions = useMemo<WebChatInteraction[]>(
    () => (runtime?.interactions ?? []).filter((i) => String(i.status || "") === "pending"),
    [runtime],
  );

  const refreshCoreAsync = useCallback(async () => {
    await Promise.all([loadOverview(), loadRuntime()]);
  }, [loadOverview, loadRuntime]);

  const {
    controller: interactionController,
    loadPendingProposals,
  } = useMainBotInteractions({
    projectId,
    conversationId,
    effectiveThreadId,
    defaultThreadId: overview?.default_thread_id || `kanban:${projectId}`,
    provider,
    pendingInteractions,
    deliveries: delivery.items,
    overviewPendingPlans: overview?.pending_plan_requests ?? [],
    onRefreshAll: refreshCoreAsync,
    onFlashStatus: flashStatus,
    onOpenPage,
    onPreviewWorkflow: openWorkflow,
  });

  const requestRevision = (title: string, rev: number, sourcePath: string) => {
    const id = `prd-rev:${workflowScope}:${rev}`;
    setChips(prev => prev.some(chip => chip.id === id) ? prev : [...prev, {
      id, kind: "quote", attachmentScope: workflowScope, label: `${t("Revise PRD")} v${rev}`,
      detail: sourcePath || title, value: `${t("Revise PRD")} v${rev} (${sourcePath || title})`,
    }]);
    if (compact) setRightOpen(false);
    requestAnimationFrame(() => shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
  };
  const reviews = useChatReviews({
    controller: interactionController, prd: prd.latest, onOpenPrd: () => selectTool("prd"), onRevise: requestRevision,
    history, matched, openWorkflow, onOperations: () => selectTool("operations"), runs: delivery.items, stale: delivery.error,
  });

  useEffect(() => {
    void loadPendingProposals();
  }, [projectId, effectiveThreadId, loadPendingProposals]);

  const refreshCore = useCallback(() => {
    void loadOverview();
    void loadRuntime();
    void loadPendingProposals();
  }, [loadOverview, loadRuntime, loadPendingProposals]);

  const refreshArtifacts = useCallback(() => {
    void loadDiff();
    void loadCheckpoints();
  }, [loadDiff, loadCheckpoints]);

  const { liveStream, clearLiveStream } = useMainBotEventStream({
    events,
    effectiveThreadId,
    hasActiveRun: Boolean(activeTurn),
    onRefreshCore: refreshCore,
    onRefreshArtifacts: refreshArtifacts,
  });

  // Derived rendered turns, context estimate, prompt history
  const renderedTurns = useMemo(
    () => buildRenderedTurns(runtime, checkpoints, localDividers, optimisticTurns, liveStream),
    [runtime, checkpoints, localDividers, optimisticTurns, liveStream],
  );

  const promptHistory = useMemo(
    () => renderedTurns.filter((t) => t.role === "user" && t.content.trim()).map((t) => t.content),
    [renderedTurns],
  );

  const contextUsage = useMemo(() => {
    const scoped = runtime?.project_id === projectId && runtime.thread_id === effectiveThreadId;
    return currentContextUsage(scoped ? renderedTurns : [], provider, selectedModel, events, projectId, effectiveThreadId);
  }, [renderedTurns, provider, selectedModel, runtime, events, projectId, effectiveThreadId]);

  const tasks = useMemo(
    () =>
      (snapshot ? allBoardTasks(snapshot) : []).map((t) => ({
        id: t.id,
        title: t.title || t.id,
        status: t.status || "todo",
      })),
    [snapshot],
  );

  // Thread lifecycle actions
  const handleCreateThread = useCallback(async (scopeKind: "project" | "scratch") => {
    try {
      const res = await createMainBotThread(projectId, {
        scope_kind: scopeKind,
        title: scopeKind === "scratch" ? "Scratch" : "New chat",
      });
      await loadOverview();
      setActiveThreadId(res.thread.thread_id);
      setLocalDividers([]);
      setOptimisticTurns([]);
      clearLiveStream();
      flashStatus(scopeKind === "scratch" ? "Created scratch chat" : "Created new chat");
      return res.thread.thread_id;
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to create thread");
    }
  }, [projectId, loadOverview, flashStatus, clearLiveStream]);

  useEffect(() => {
    if (externalNewChatNonce) {
      void handleCreateThread("project");
    }
  }, [externalNewChatNonce, handleCreateThread]);

  const handleRenameThread = async (tid: string, title: string) => {
    await patchMainBotThread(projectId, tid, { title });
    await loadOverview();
  };
  const patchThreadFlag = async (tid: string, body: Record<string, unknown>, toast?: string) => {
    await patchMainBotThread(projectId, tid, body);
    await loadOverview();
    if (toast) flashStatus(toast);
  };
  const handleTogglePin = (t: MainBotThreadSummary) => patchThreadFlag(t.thread_id, { pinned: !t.pinned });
  const handlePromoteScratch = (t: MainBotThreadSummary) => patchThreadFlag(t.thread_id, { promote: true }, "Promoted scratch thread to Project scope");
  const handleSettleThread = (t: MainBotThreadSummary) => patchThreadFlag(t.thread_id, { settled: !t.settled });
  const handleArchiveThread = (t: MainBotThreadSummary) => patchThreadFlag(t.thread_id, { archived: !t.archived });

  // Review notes -> Composer
  const scopedNotes = reviewNotes.filter((n) =>
    n.projectId === projectId && n.threadId === effectiveThreadId && n.checkoutId === checkoutId);
  const handleSendReviewNotesToComposer = () => {
    if (!scopedNotes.length) return;
    setChips((prev) => [...prev, reviewChip(scopedNotes)]);
    setReviewNotes((prev) => prev.filter((n) => !scopedNotes.includes(n)));
    flashStatus(t("Review notes attached to the composer"));
  };

  // Side Chat (/btw) isolated execution
  const handleSendSideChat = async (question: string) => {
    if (!picker.agents.length) { flashStatus("No agents available"); return; }
    if (!checkout.ready) { flashStatus(t("Select a Git workspace first.")); return; }
    const userMsg: SideChatMessage = {
      id: `side-u-${Date.now()}`,
      role: "user",
      content: question,
      ts: new Date().toISOString(),
    };
    const botId = `side-a-${Date.now()}`;
    setSideMessages((prev) => [
      ...prev,
      userMsg,
      { id: botId, role: "assistant", content: "", ts: new Date().toISOString(), status: "streaming" },
    ]);
    setSideBusy(true);
    try {
      const sideTid = `btw-${effectiveThreadId}`;
      const res = await postAction(
        "chat-orchestrator",
        {
          project_id: projectId,
          conversation_id: conversationId,
          message: question,
          thread_key: sideTid,
          checkout_id: checkoutId,
          backend: provider,
          model: selectedModel || undefined,
          thinking_level: selectedEffort || undefined,
          reasoning_effort: selectedEffort || undefined,
          permission_profile: "read_only",
          allow_profile_override: true,
          switch_provider: true,
          sync: true,
        },
        projectId,
      );
      if (res.ok === false) throw new Error(res.reason);
      const resRec = res as unknown as Record<string, unknown>;
      const replyObj = resRec.reply as Record<string, unknown> | undefined;
      const resultObj = res.result as Record<string, unknown> | undefined;
      const reply = String(
        replyObj?.answer
          || resultObj?.answer
          || resultObj?.reply
          || res.reason
          || "Side question dispatched to isolated /btw thread.",
      );
      setSideMessages((prev) =>
        prev.map((m) => (m.id === botId ? { ...m, content: reply, status: "completed" } : m)),
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Side chat request failed";
      setSideMessages((prev) =>
        prev.map((m) => (m.id === botId ? { ...m, content: msg, status: "failed" } : m)),
      );
    } finally {
      setSideBusy(false);
    }
  };

  // Compact & Clear handlers
  const handleCompact = async (instructions = "") => {
    try {
      const res = await compactMainBotThread(projectId, effectiveThreadId, { instructions });
      setLocalDividers((prev) => [
        ...prev,
        {
          id: `compact-${res.summary_id || Date.now()}`,
          role: "system",
          content: res.summary,
          ts: new Date().toISOString(),
          state: "completed",
          parts: [],
          dividerKind: "compact",
        },
      ]);
      await loadRuntime();
      flashStatus(`Compacted ${res.covered_count} message(s) · provider sessions reset`);
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Compaction failed");
    }
  };

  const handleClear = async () => {
    try {
      await clearMainBotThread(projectId, effectiveThreadId);
      setLocalDividers((prev) => [
        ...prev,
        {
          id: `clear-${Date.now()}`,
          role: "system",
          content: "",
          ts: new Date().toISOString(),
          state: "completed",
          parts: [],
          dividerKind: "clear",
        },
      ]);
      await loadRuntime();
      flashStatus("Started fresh native session above divider");
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to clear session");
    }
  };

  // Main Composer submit (handles slash commands + normal send/steer/queue + image/chip serialization)
  const handleSubmit = async (mode: "send" | "steer" | "queue") => {
    if (sending) return;
    const rawText = draft.trim();
    if (!rawText && chips.length === 0) return;

    // Built-in slash commands
    if (rawText === "/compact" || rawText.startsWith("/compact ")) {
      setDraft("");
      await handleCompact(rawText.slice("/compact".length).trim());
      return;
    }
    if (rawText === "/clear") {
      setDraft("");
      await handleClear();
      return;
    }
    if (rawText === "/plan") {
      setDraft("");
      setPermissionTier("plan");
      flashStatus("Switched to Plan / Read-only mode");
      return;
    }
    if (rawText.startsWith("/btw ")) {
      const q = rawText.slice(5).trim();
      setDraft("");
      openRightTabByUser("side_chat");
      if (q) await handleSendSideChat(q);
      return;
    }
    if (rawText.startsWith("/goal ")) {
      const goal = rawText.slice(6).trim();
      const clear = ["clear", "off"].includes(goal);
      setSending(true);
      try {
        await patchMainBotThread(projectId, effectiveThreadId, { goal_text: clear ? "" : goal });
        setDraft((value) => value === draft ? "" : value);
        await loadOverview();
        flashStatus(clear ? t("Thread goal cleared.") : t("Thread goal saved for the next turn."));
      } catch (err) {
        flashStatus(err instanceof Error ? err.message : t("Could not save the thread goal."));
      } finally {
        setSending(false);
      }
      return;
    }

    if (mode !== "steer" && !checkout.ready) { flashStatus(t("Select a Git workspace first.")); return; }
    if (mode !== "steer" && !picker.agents.length) { flashStatus("No agents available"); return; }
    const { composedMessage, imageInputs, attachmentsPayload } = serializeComposerChips(rawText, chips);
    const tierMeta = PERMISSION_TIERS.find((t) => t.id === permissionTier) ?? PERMISSION_TIERS[1];

    if (receipts.items.some((item) => item.kind === mode)
      || (uncertain && runInput.pending?.input.composedMessage === composedMessage)) {
      flashStatus(t("Check the unconfirmed request in this chat before sending another."));
      return;
    }
    const pageChip = chips.find((chip) => chip.pageAnnotation);
    const pageNote = pageChip?.pageAnnotation;
    if (pageNote && (mode !== "send" || pageNote.projectId !== projectId
      || pageNote.threadId !== effectiveThreadId || pageNote.checkoutId !== checkoutId)) {
      flashStatus(t("Send page evidence in its original thread and worktree after the current turn."));
      return;
    }
    if (pageChip?.dataUrl) {
      imageInputs.push({ name: "selection.png", mime_type: "image/png", data_url: pageChip.dataUrl });
    }
    const attachedNotes = chips.flatMap((chip) => chip.reviewNotes || []);
    if (attachedNotes.length && mode !== "send") {
      flashStatus(t("Send review notes after the current turn finishes."));
      return;
    }
    if (attachedNotes.some((note) => !isCurrentNote(note, projectId, effectiveThreadId, diff))) {
      flashStatus(t("Review version changed. Refresh the diff and reselect the lines."));
      return;
    }
    if (mode !== "send") {
      setSending(true);
      try {
        const outcome = await runInput.submit(mode, activeTurn, {
          composedMessage, attachmentsPayload, imageInputs, provider,
          model: selectedModel || undefined, effort: selectedEffort || undefined, profile: tierMeta.profile,
        });
        if (!outcome) return;
        if (outcome.clearDraft) {
          setDraft((value) => value === draft ? "" : value);
          setChips((items) => items.filter((item) => !chips.includes(item)));
        }
        flashStatus(outcome.notice);
        await loadRuntime();
      } finally {
        setSending(false);
      }
      return;
    }
    setDraft("");
    setChips((items) => items.filter((item) => !chips.includes(item)));
    setSending(true);

    try {
      // Optimistic user bubble
      setOptimisticTurns([
        {
          id: `opt-${Date.now()}`,
          role: "user",
          content: composedMessage,
          ts: new Date().toISOString(),
          state: "completed",
          parts: [],
        },
      ]);

      const result = await postAction(
        "chat-orchestrator",
        {
          project_id: projectId,
          conversation_id: conversationId,
          message: composedMessage,
          review_notes: attachedNotes.length ? attachedNotes : undefined,
          page_annotation: pageNote ? { key: pageNote.key, service_id: pageNote.service_id } : undefined,
          thread_key: effectiveThreadId,
          checkout_id: checkoutId,
          backend: provider,
          model: selectedModel || undefined,
          thinking_level: selectedEffort || undefined,
          reasoning_effort: selectedEffort || undefined,
          permission_profile: tierMeta.profile,
          dangerous_ack: tierMeta.profile === "dangerous_full" ? true : undefined,
          allow_profile_override: true,
          switch_provider: true,
          image_inputs: imageInputs.length ? imageInputs : undefined,
          attachments: attachmentsPayload.length ? attachmentsPayload : undefined,
          attachment_refs: attachmentsPayload.length ? attachmentsPayload : undefined,
        },
        projectId, effectiveThreadId,
      );
      if (result.ok === false) throw new Error(result.reason);
      await Promise.all([loadOverview(), loadRuntime(), loadPendingProposals(), loadCheckpoints(), loadDiff()]);
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to send message");
      setOptimisticTurns([]);
      setDraft((value) => value || rawText);
      setChips((items) => [...items, ...chips]);
      void checkout.refresh();
    } finally {
      setSending(false);
    }
  };

  const handleStopRun = async () => {
    if (!activeTurn) return;
    try {
      await controlWebChatTurn(projectId, activeTurn.turn_id, { operation: "cancel" });
      flashStatus("Stop signal sent · Force stop unlocks after 10s if unresponsive");
      await loadRuntime();
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to stop turn");
    }
  };

  const handleForceStopRun = async () => {
    if (!activeTurn) return;
    try {
      await controlWebChatTurn(projectId, activeTurn.turn_id, { operation: "force_stop" });
      clearLiveStream();
      flashStatus("Force stop executed — active run terminated");
      await Promise.all([loadRuntime(), loadOverview()]);
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to force stop turn");
    }
  };

  const terminalContext = {
    projectId, conversationId, provider, runtime, checkoutId, threadId: effectiveThreadId, cwd: checkout.selected?.path,
    title: chatTitle(activeThread?.title, effectiveThreadId, projectId, t).slice(0, 28),
  };

  const handleAfterRewind = async (editedPrompt: string | undefined, restoreFiles: boolean) => {
    if (editedPrompt !== undefined) setDraft(editedPrompt);
    setRewindTarget(null);
    if (!rewindTarget?.checkpoint) {
      flashStatus("Prompt loaded into Composer");
      return;
    }
    const content = restoreFiles ? "Conversation and workspace files restored." : "Conversation context rewound.";
    setLocalDividers((prev) => [...prev, {
      id: `rewind-${Date.now()}`, role: "system", content, ts: new Date().toISOString(),
      state: "completed", parts: [], dividerKind: "rewind",
    }]);
    flashStatus(content);
    await Promise.all([loadRuntime(), loadDiff(), loadCheckpoints(), loadOverview()]);
  };

  const handleForkTurn = async (turn: MainBotRenderedTurn) => {
    if (turn.messageId) {
      try {
        const res = await forkWebChatMessage(
          projectId,
          turn.messageId,
          `Fork · ${(activeThread?.title || "Chat").slice(0, 28)}`,
        );
        const newTid = String((res.thread as Record<string, unknown> | undefined)?.thread_id || "");
        await loadOverview();
        if (newTid) setActiveThreadId(newTid);
        flashStatus("Forked conversation into new thread");
        return;
      } catch {
        /* fallback to new thread with quote */
      }
    }
    const target = await handleCreateThread("project");
    if (target) setDraft(turn.content, target);
  };

  return (
    <DeliveryContext.Provider value={delivery}>
    <div
      ref={shell}
      className={`mb-shell ${sidebarOpen ? "has-sidebar" : ""} ${rightOpen ? "has-right" : ""}`}
      data-testid="main-bot-page"
    >
      {/* LEFT RAIL: Attention Sidebar */}
      {sidebarOpen && (
        <ThreadAttentionSidebar
          projectId={projectId}
          threads={overview?.threads ?? []}
          counts={overview?.counts ?? EMPTY_COUNTS}
          activeThreadId={effectiveThreadId}
          gitHooks={overview?.git_hooks}
          includeArchived={includeArchived}
          onToggleIncludeArchived={() => setIncludeArchived((v) => !v)}
          onClose={compact ? closeThreadList : undefined}
          onSelectThread={(tid) => { closeThreadList(); setActiveThreadId(tid); }}
          onCreateThread={(scope) => { closeThreadList(); void handleCreateThread(scope); }}
          onRenameThread={handleRenameThread}
          onTogglePin={handleTogglePin}
          onPromoteScratch={handlePromoteScratch}
          onSettleThread={handleSettleThread}
          onArchiveThread={handleArchiveThread}
        />
      )}

      {/* CENTER: Thread Header + Semantic Timeline + Dock/Composer */}
      <section className="mb-center-column" aria-label={t("Chat")}>
        <MainBotHeader
          sidebarOpen={sidebarOpen}
          rightOpen={rightOpen}
          activeThread={activeThread}
          effectiveThreadId={effectiveThreadId}
          statusBanner={statusBanner}
          diff={diff}
          onToggleSidebar={toggleSidebar}
          onToggleRight={() => setRightOpen(v => !v)}
          onRenameThread={handleRenameThread}
          onPromoteScratch={handlePromoteScratch}
          onOpenDiff={() => openRightTabByUser("diff")}
          activity={reviews.activity}
          onSelectTool={selectTool}
          canResume={checkout.ready && !!terminalSessionId(terminalContext)}
          onOpenTerminal={() => {
            if (!checkout.ready) { flashStatus(t("Select a Git workspace first.")); return; }
            onOpenTerminal(buildTerminalHandoff(terminalContext));
          }}
        />

        <MainBotTimeline
          projectId={projectId}
          projectName={projectName}
          turns={renderedTurns}
          reviewCards={reviews.cards}
          onDeliveryDraft={(text, marker) => {
            setDraft(prev => prev.includes(marker) ? prev : [prev, text].filter(Boolean).join("\n\n"));
            requestAnimationFrame(() => shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
          }}
          onOperations={() => openRightTabByUser("operations")}
          hasActiveRun={Boolean(activeTurn)}
          onReplyTurn={(turn) => {
            setChips((prev) => [
              ...prev,
              {
                id: `reply:${turn.id}`,
                kind: "quote",
                label: `Reply to ${turn.role === "user" ? "your message" : "Agent"}`,
                detail: turn.content.slice(0, 100),
                value: `> ${turn.content.split("\n").slice(0, 4).join("\n> ")}`,
              },
            ]);
          }}
          onForkTurn={(turn) => void handleForkTurn(turn)}
          onEditRewindTurn={(turn) => {
            const matched = checkpoints.find((c) => c.thread_id === effectiveThreadId && (
              (turn.messageId && c.message_id === turn.messageId)
              || (turn.checkpointId && c.checkpoint_id === turn.checkpointId)
              || (turn.turnId && c.turn_id === turn.turnId)
            ));
            setRewindTarget({ prompt: turn.content, checkpoint: matched ?? null });
          }}
          onOpenDiffSurface={() => openRightTabByUser("diff")}
          onOpenCheckpointsSurface={() => openRightTabByUser("checkpoints")}
          onPreviewHtml={(html) => {
            setPreviewSourceHtml(html);
            openRightTabByUser("preview");
          }}
          onStarterSelect={(prompt) => setDraft(prompt)}
          onRetryPrompt={(prompt) => {
            setDraft(prompt);
            flashStatus("Loaded prompt into Composer for retry");
          }}
        />

        <MainBotComposer
          projectId={projectId}
          threadId={effectiveThreadId}
          draft={draft}
          onDraftChange={setDraft}
          chips={chips}
          onAddChip={(chip) =>
            setChips((prev) => (prev.some((c) => c.id === chip.id) ? prev
              : [...prev, chip.kind === "image" ? { ...chip, attachmentScope: workflowScope } : chip]))
          }
          onRemoveChip={(id) => setChips((prev) => prev.filter((c) => c.id !== id))}
          picker={picker}
          checkout={checkout}
          permissionTier={permissionTier}
          onPermissionTierChange={setPermissionTier}
          activeRunId={activeTurn?.turn_id ?? null}
          canSteer={runtime?.capabilities?.native_steer === true}
          sending={sending}
          contextUsage={contextUsage}
          openStash={openStash && !!overview}
          onStashOpened={onStashOpened}
          goalText={activeThread?.goal_text ? [activeThread.goal_revision && `v${activeThread.goal_revision}`, activeThread.goal_text].filter(Boolean).join(" · ") : ""}
          deliveryCheck={Boolean(uncertain && runInput.pending &&
            runInput.pending.input.composedMessage === serializeComposerChips(draft.trim(), chips).composedMessage)}
          receipts={<MainBotReceipts state={receipts}
            dismiss={(item) => { if (item.id === uncertain?.id) runInput.dismiss(); }}
            onConfirmed={(item, result) => {
              if (item.kind === "dispatch" || item.kind === "start") { void loadOverview(); void delivery.refresh(); }
              if (item.id !== uncertain?.id || !runInput.pending) return;
              flashStatus(t(result.status === "provider_received"
                ? "Delivered to the active turn. Verify the final output separately."
                : "Queued for the next turn."));
              if (runInput.pending.input.composedMessage === serializeComposerChips(draft.trim(), chips).composedMessage) {
                setDraft((text) => text === draft ? "" : text);
                setChips((items) => items.filter((chip) => !chips.includes(chip)));
              }
              runInput.dismiss();
            }} />}
          onClearGoal={async () => {
            await patchMainBotThread(projectId, effectiveThreadId, { goal_text: "" });
            await loadOverview();
          }}
          childActivities={(overview?.child_activities ?? []).filter(
            (row) => !row.thread_id || row.thread_id === effectiveThreadId,
          )}
          interactionController={reviews.dock}
          hasPendingInteractions={reviews.hasDock}
          queue={runtime?.queue ?? []}
          onCancelQueueItem={async (qid) => {
            await cancelWebChatQueue(projectId, qid);
            await loadRuntime();
          }}
          onRefreshRuntime={refreshCoreAsync}
          tasks={tasks}
          promptHistory={promptHistory}
          onSubmit={handleSubmit}
          onStopRun={handleStopRun}
          onForceStopRun={handleForceStopRun}
          onQuickCompact={() => handleCompact()}
        />
      </section>

      {/* RIGHT SURFACE: Diff, Files, Checkpoints, Memory, Side /btw, HTML Preview */}
      {rightOpen && (
        <MainBotRightSurface
          key={checkoutId || projectId}
          operations={{
            onThread: (id) => { setActiveThreadId(id); if (compact) setRightOpen(false); },
            backend: provider, model: selectedModel, effort: selectedEffort, draft,
            screenshot: screenshot?.label, screenshotDataUrl: screenshot?.dataUrl,
            pageAnnotation: annotation?.value,
            onDraft: (text) => {
              setDraft((value) => [value.trim(), text].filter(Boolean).join("\n\n"));
              if (compact) setRightOpen(false);
              flashStatus(t("Added to your draft. Review before sending."));
            },
          }}
          checkoutId={checkoutId}
          projectId={projectId}
          conversationId={conversationId}
          threadId={effectiveThreadId}
          events={events}
          activeTab={rightTab}
          userActionRevision={userActionRevision}
          onSelectTab={selectTool}
          workflowHistory={history}
          onPrdListUpdated={prd.onListUpdated}
          onClose={() => setRightOpen(false)}
          review={review}
          checkpoints={checkpoints}
          onRefreshCheckpoints={loadCheckpoints}
          onPreviewRewind={(checkpoint) => setRewindTarget({ checkpoint })}
          memory={memory}
          onMemoryUpdated={setMemory}
          reviewNotes={scopedNotes}
          onAddReviewNote={(note) => setReviewNotes((prev) => [...prev, { ...note, id: `rn-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`, createdAt: new Date().toISOString() }])}
          onRemoveReviewNote={(id) => setReviewNotes((prev) => prev.filter((n) => n.id !== id))}
          onSendReviewNotesToComposer={handleSendReviewNotesToComposer}
          onAttachFileToComposer={(path) => {
            setChips((prev) => (prev.some((c) => c.id === `file:${path}`) ? prev : [...prev, { id: `file:${path}`, kind: "file", label: path.split("/").pop() || path, detail: path, value: path }]));
            flashStatus(`Attached @${path}`);
          }}
          sideMessages={sideMessages}
          sideBusy={sideBusy}
          onSendSideChat={handleSendSideChat}
          onAddSideReplyToMain={(content) => {
            setChips((prev) => [...prev, { id: `btw:${Date.now()}`, kind: "quote", label: "From /btw Side Chat", detail: content.slice(0, 100), value: `Context from /btw side chat:\n${content}` }]);
            flashStatus("Added /btw answer to the composer");
          }}
          previewSourceHtml={previewSourceHtml}
          onChangePreviewSourceHtml={setPreviewSourceHtml}
          workflowPreviewTarget={workflowPreviewTarget}
          onChangeWorkflowPreviewTarget={(target) => {
            setWorkflowPreviewTarget(target);
            if (!target) setRightOpen(false);
          }}
          onPrdApproved={async res => {
            if (currentScope.current !== workflowScope) return;
            const route = res.workflow_preview;
            setMatched(null);
            if (res.matched_routes?.length) {
              setMatched({ routeId: route?.route_id || res.matched_routes[0], taskId: res.task_id,
                title: res.title, objective: route?.objective, parameters: route?.parameters, configDigest: route?.config_digest });
              setRightOpen(false);
            }
            flashStatus(res.workflow_plan_warning || `PRD v${res.revision} · ${t("Approval recorded")}`);
            await Promise.all([loadOverview(), loadRuntime(), loadPendingProposals()]);
          }}
          onRequestPrdRevision={requestRevision}
          onWorkflowSubmitted={async ({ requestId }) => {
            if (currentScope.current !== workflowScope) return;
            setSubmitted(requestId || "");
            void delivery.refresh();
            flashStatus(t("Workflow submitted"));
            await Promise.all([loadOverview(), loadRuntime(), loadPendingProposals()]);
          }}
          onOpenPage={onOpenPage}
        />
      )}

      {checkout.openedService && (
        <PageReview
          key={JSON.stringify([projectId, effectiveThreadId, checkout.openedService.service_id])}
          projectId={projectId} threadId={effectiveThreadId} service={checkout.openedService}
          branch={checkout.selected?.branch || ""}
          onClose={() => checkout.setOpenedService(null)}
          onAttach={(chip) => setChips((prev) => [...prev.filter((c) => !c.pageAnnotation), chip])}
          onReview={() => {
            checkout.setOpenedService(null);
            if (review.selected) review.select("");
            else void loadDiff();
            openRightTabByUser("diff");
          }}
        />
      )}
      {rewindTarget && (
        <MainBotRewindModal
          key={JSON.stringify([projectId, effectiveThreadId, checkoutId, rewindTarget.checkpoint?.checkpoint_id])}
          projectId={projectId}
          threadId={effectiveThreadId}
          checkoutId={checkoutId}
          originalPrompt={rewindTarget.prompt}
          checkpoint={rewindTarget.checkpoint}
          onClose={() => setRewindTarget(null)}
          onRewound={handleAfterRewind}
        />
      )}
    </div>
    </DeliveryContext.Provider>
  );
}
