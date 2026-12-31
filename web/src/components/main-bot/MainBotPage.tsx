import { useChatSnapshots } from "./useChatSnapshots";
import { TurnDiffContext } from "./TurnDiffSummary";
import { useThreadUnread } from "./useThreadUnread";
import { EMPTY_COUNTS, useThreadOverview } from "./useThreadOverview";
import { DeliveryContext, useThreadDelivery, useThreadDraft, useWorkItemQuote } from "./useThreadDelivery";
import { buildTerminalHandoff, terminalSessionId } from "./terminalHandoff";
import { currentReviewQuotes, reviewComposer } from "./chatReviewActions";
import { useChatReviews } from "./useChatReviews";
import { useThreadPrd } from "./PrdReviewCard";
import { useThreadWorkflows } from "./ThreadWorkflows";
import { useChatPanels, useContextTabs } from "./useChatPanels";
import { useFileWorkspace } from "./useFileWorkspace";
import { reviewNavigation, useReviewDiff } from "./useReviewDiff";
import { isCurrentNote, reviewChip } from "./reviewModel";
import { useRunInput } from "./useRunInput";
import { MainBotReceipts, useDeliveryReceipts } from "./MainBotReceipts";
import { useChatCheckout } from "./CheckoutBar";
import { PageReview } from "./PageReview";
import { currentContextUsage } from "./contextUsage";
import { useUiPreferences } from "../../app/UiPreferences";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelWebChatQueue,
  controlWebChatTurn,
  forkWebChatMessage,
  postAction,
} from "../../api/client";
import {
  clearMainBotThread,
  compactMainBotThread,
  createMainBotThread,
  getMainBotMemory,
  patchMainBotThread,
  type MainBotMemoryResponse,
  type MainBotThreadSummary,
} from "../../api/mainBotClient";
import type { RecentEvent, Snapshot, WebChatInteraction } from "../../api/types";
import { allBoardTasks } from "../../app/shared";
import type { TerminalHandoffRequest } from "../terminal/TerminalDrawer";
import { rememberForkSettings, useAgentModelPicker, useThreadPermission } from "./useAgentModelPicker";
import { canMessage, MemberComposer } from "./MemberComposer";
import { HandoffNotice, MainBotComposer } from "./MainBotComposer";
import { CompareCandidates } from "./CompareCandidates";
import { TeamPanel, TeamSummary } from "./TeamPanel";
import { DecisionFocus } from "./DecisionFocus";
import { SwarmSession } from "./SwarmSession";
import { latest, swarmCommand, useAgentTeam, useSwarmReturn, useTeamText, type SwarmTarget } from "./useAgentTeam";
import { MainBotHeader } from "./MainBotHeader";
import { MainBotRewindModal } from "./MainBotRewindModal";
import { MainBotRightSurface } from "./MainBotRightSurface";
import { MainBotTimeline } from "./MainBotTimeline";
import { NewChatActions } from "./ChatToolsMenu";
import { ThreadAttentionSidebar } from "./ThreadAttentionSidebar";
import { buildRenderedTurns, quoteChip, serializeComposerChips } from "./turnProjection";
import { useChatRuntime, useMainBotEventStream } from "./useMainBotEventStream";
import { useMainBotInteractions } from "./useMainBotInteractions";
import {
  chatTitle, PERMISSION_TIERS,
  type ComposerChip,
  type MainBotRenderedTurn,
  type MainBotWorkflowPreviewTarget,
  type ReviewNote,
  type SideChatMessage,
} from "./types";

export interface MainBotPageProps {
  workspaceTools?: React.ReactNode;
  projectId: string;
  projectName: string;
  defaultBackend?: string;
  snapshot: Snapshot | null;
  events: RecentEvent[];
  onOpenTerminal: (handoff?: TerminalHandoffRequest) => void;
  consumeWorkItem?: () => string;
  consumeTerminalQuote?: (project: string, target: string) => string;
  onOpenPage?: (page: string) => void;
  onOpenTask?: (taskId: string) => void;
  swarmTarget?: SwarmTarget & { consumed: () => void };
  externalThreadId?: string;
  externalThreadNonce?: number;
  externalNewChatNonce?: number;
  openStash: boolean;
  onStashOpened: () => void;
}

export function MainBotPage({
  workspaceTools,
  projectId,
  projectName,
  defaultBackend,
  snapshot,
  events,
  onOpenTerminal,
  consumeWorkItem,
  consumeTerminalQuote,
  onOpenPage,
  onOpenTask,
  swarmTarget,
  externalThreadId,
  externalThreadNonce,
  externalNewChatNonce,
  openStash,
  onStashOpened,
}: MainBotPageProps) {
  const { t } = useUiPreferences();
  const { shell, compact, sidebarOpen, rightOpen, setRightOpen, closeMobileList, focused, headerPanels } = useChatPanels();
  const { overview, activeThreadId, setActiveThreadId, includeArchived, setIncludeArchived, loadOverview, recordHandoff } =
    useThreadOverview(projectId);
  const [memory, setMemory] = useState<MainBotMemoryResponse | null>(null);

  const [pendingChips, setChips] = useState<ComposerChip[]>([]);
  const [sending, setSending] = useState(false);

  const [localDividers, setLocalDividers] = useState<MainBotRenderedTurn[]>([]);
  const [optimisticTurns, setOptimisticTurns] = useState<MainBotRenderedTurn[]>([]);
  const [reviewNotes, setReviewNotes] = useState<ReviewNote[]>([]);
  const [sideMessages, setSideMessages] = useState<SideChatMessage[]>([]);
  const [sideBusy, setSideBusy] = useState(false);
  const [previewSourceHtml, setPreviewSourceHtml] = useState("");
  const [statusBanner, setStatusBanner] = useState<string>("");

  const effectiveThreadId = activeThreadId || overview?.default_thread_id || `kanban:${projectId}`;
  const activeThread: MainBotThreadSummary | null = useMemo(
    () => overview?.threads.find(t => t.thread_id === effectiveThreadId) ?? null, [overview, effectiveThreadId],
  );
  const handoffTask = activeThread?.l1_read_only_lock?.read_only ? activeThread.l1_read_only_lock.task_id : null;
  const conversationId = (activeThread?.project_id === projectId && activeThread.conversation_id)
    || overview?.conversation_id || `kanban-agent:${projectId}`;
  const [permissionTier, setPermissionTier] = useThreadPermission(projectId, effectiveThreadId);
  const [draft, setDraft] = useThreadDraft(projectId, effectiveThreadId);
  const workflowScope = JSON.stringify([projectId, conversationId, effectiveThreadId]);
  const currentScope = useRef(workflowScope);
  currentScope.current = workflowScope;
  const { rightTab, prdRevision, prdReply, userActionRevision, openRightTabByUser, selectTool, openWorkflow,
    workflowPreviewTarget, setWorkflowPreviewTarget } = useContextTabs(workflowScope, rightOpen, setRightOpen);
  const [matched, setMatched] = useState<MainBotWorkflowPreviewTarget | null>(null);
  const checkout = useChatCheckout(projectId, effectiveThreadId);
  const checkoutId = checkout.selected?.id;
  const fileScope = JSON.stringify([workflowScope, checkoutId]);
  const delivery = useThreadDelivery(projectId, effectiveThreadId, events, checkout.selected);
  const unread = useThreadUnread(projectId, activeThreadId, overview, delivery.feed, delivery.error);
  const { checkpoints, loadCheckpoints, editFromHere, rewindTarget, setRewindTarget } =
    useChatSnapshots(projectId, effectiveThreadId, checkoutId);
  const [submitted, setSubmitted] = useState("");
  const workflowEvent = events.find(event => event.type?.startsWith("workflow."));
  const history = useThreadWorkflows({ projectId, conversationId, threadId: effectiveThreadId },
    JSON.stringify([workflowEvent?.id, submitted, workflowPreviewTarget?.requestId, rightOpen && rightTab === "workflow"]));
  const boundary = events.find(event => event.payload?.thread_id === effectiveThreadId
    && (event.type === "agent.session.compacted" || event.type === "agent.session.cleared"));
  const { runtime, loadRuntime, reloadHistory, isCurrent } = useChatRuntime(
    projectId, conversationId, effectiveThreadId, checkoutId, setOptimisticTurns, boundary?.id ?? boundary?.ts,
  );
  const finished = runtime?.turns?.find(turn => turn.state === "completed")?.turn_id;
  const prd = useThreadPrd(projectId, effectiveThreadId, events, finished, loadOverview);
  const chips = pendingChips.filter((chip) => (!chip.attachmentScope || chip.attachmentScope === workflowScope)
    && (!chip.fileScope || chip.fileScope === fileScope)
    && (!chip.reviewNotes || chip.reviewNotes.every((note) =>
      note.projectId === projectId && note.threadId === effectiveThreadId && note.checkoutId === checkoutId)));
  const screenshot = chips.find((chip) => chip.kind === "image" && chip.dataUrl);
  const annotation = chips.find(({ pageAnnotation: note }) => note && note.projectId === projectId
    && note.threadId === effectiveThreadId && note.checkoutId === checkoutId);
  const runInput = useRunInput(projectId, conversationId, effectiveThreadId, checkoutId);
  const receipts = useDeliveryReceipts(projectId, effectiveThreadId);
  const uncertain = receipts.items.find((item) => item.kind === runInput.pending?.mode);

  const textOnly = permissionTier === "text";
  const picker = useAgentModelPicker(projectId, effectiveThreadId, { thread: activeThread?.latest_backend, workspace: defaultBackend });
  const { provider, effort: selectedEffort } = picker;
  const selectedModel = picker.model?.model;

  const flashStatus = useCallback((msg: string) => {
    setStatusBanner(msg);
    window.setTimeout(() => setStatusBanner((cur) => (cur === msg ? "" : cur)), 3200);
  }, []);

  useWorkItemQuote(overview && activeThreadId ? workflowScope : "", consumeWorkItem, t("Work item"), setChips);

  // Consume TerminalDrawer quote if user quoted terminal text to Main Bot
  useEffect(() => {
    if (!consumeTerminalQuote || !projectId) return;
    const quoted = consumeTerminalQuote(projectId, "main_bot:default");
    if (quoted) {
      setChips((prev) => [...prev, quoteChip("term-quote", workflowScope, "Terminal quote", quoted)]);
      flashStatus("Terminal selection attached to Composer");
    }
  }, [consumeTerminalQuote, flashStatus]);

  const review = useReviewDiff(projectId, effectiveThreadId, checkoutId,
    runtime?.turns.some(turn => ["running", "streaming"].includes(turn.state)));
  const { diff, loadDiff } = review;
  const { openWorkspaceDiff, turnDiff } = reviewNavigation(review, () => openRightTabByUser("diff"));
  const files = useFileWorkspace(fileScope, workflowScope, () => openRightTabByUser("files"), setChips, () => {
    if (compact) setRightOpen(false);
    flashStatus(t("Added to your draft. Review before sending."));
    requestAnimationFrame(() => shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
  });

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

  // Reset transient tools when switching threads.
  useEffect(() => {
    setLocalDividers([]);
    setOptimisticTurns([]);
    setPreviewSourceHtml("");
    setSideMessages([]);
    setMatched(null);
    setSubmitted("");
    setStatusBanner("");
  }, [workflowScope]);

  useEffect(() => {
    if (externalThreadNonce && externalThreadId) setActiveThreadId(externalThreadId);
  }, [externalThreadId, externalThreadNonce]);

  const activeTurn = useMemo(
    () =>
      (runtime?.turns ?? []).find((t) =>
        ["queued", "submitted", "claimed", "running", "streaming", "resume_queued", "retry_wait", "waiting_input"].includes(
          String(t.state || ""),
        ),
      ) ?? null,
    [runtime],
  );

  const canSteer = !!activeTurn?.current_attempt_id && activeTurn.state === "running"
    && runtime?.capabilities?.native_steer === true;
  const teamText = useTeamText();
  const team = useAgentTeam(projectId, effectiveThreadId,
    !!activeThread?.has_team || !!swarmTarget || (rightOpen && rightTab === "team"), loadOverview);
  useSwarmReturn(team, activeThread ? swarmTarget : undefined, shell,
    () => setRightOpen(false), () => openRightTabByUser("team"));
  const pendingInteractions = useMemo<WebChatInteraction[]>(
    () => [...(runtime?.interactions ?? []).filter(i => i.status === "pending"), ...team.approvals],
    [runtime, team.approvals],
  );

  const refreshCoreAsync = useCallback(async () => {
    await Promise.all([loadOverview(), loadRuntime(), ...(activeThread?.has_team ? [team.refresh()] : [])]);
  }, [loadOverview, loadRuntime, activeThread?.has_team, team.refresh]);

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
    onOpenTask,
    onPreviewWorkflow: openWorkflow,
  });

  const { attachReview, requestRevision } = reviewComposer({
    scope: workflowScope, currentScope, list: prd.list, setChips, label: t("Revise PRD"),
    close: () => {
      setRightOpen(false);
      requestAnimationFrame(() => shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
    },
  });
  const proposal = interactionController.proposalItems.find(item => item.key === workflowPreviewTarget?.proposalKey);
  const routePlan = interactionController.askUserItems.find(item => item.key === workflowPreviewTarget?.planKey);
  const scope = { projectId, threadId: effectiveThreadId, conversationId };
  const reviews = useChatReviews({
    controller: interactionController, prd, scope, onOpenPrd: rev => openRightTabByUser("prd", rev), onRevise: requestRevision,
    refresh: async () => { setMatched(null); await Promise.all([refreshCoreAsync(), loadPendingProposals(), prd.refresh()]); },
    onSubmitted: id => { if (currentScope.current === workflowScope) { setSubmitted(id); void delivery.refresh(); } },
    history, matched, submitted, openWorkflow, onOperations: () => selectTool("operations"), runs: delivery.items, stale: delivery.error,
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
    hasActiveRun: Boolean(activeTurn || runtime?.queue?.some(q => q.state === "queued" || q.steer_status === "pending")),
    onRefreshCore: refreshCore,
    onRefreshArtifacts: refreshArtifacts,
  });

  const confirmationCue = teamText("请在下方确认选项。", "Structured confirmation options are ready below.");
  const renderedTurns = useMemo(
    () => buildRenderedTurns(runtime, checkpoints, localDividers, optimisticTurns, liveStream, confirmationCue),
    [runtime, checkpoints, localDividers, optimisticTurns, liveStream, confirmationCue],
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

  const chatRequestDefaults = {
    project_id: projectId,
    conversation_id: conversationId,
    checkout_id: checkoutId,
    source: "main-bot", backend: provider,
    model: selectedModel || undefined,
    thinking_level: selectedEffort || undefined,
    reasoning_effort: selectedEffort || undefined,
    allow_profile_override: true,
    switch_provider: true,
  };

  // Side Chat (/btw) isolated execution
  const handleSendSideChat = async (question: string) => {
    if (picker.blocked) { flashStatus(picker.blocked); return; }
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
          ...chatRequestDefaults,
          message: question,
          thread_key: sideTid,
          permission_profile: "read_only",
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

  const handleCompact = async (instructions = "") => {
    try {
      const res = await compactMainBotThread(projectId, effectiveThreadId, { instructions });
      await reloadHistory();
      flashStatus(`Compacted ${res.covered_count} message(s) · provider sessions reset`);
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Compaction failed");
    }
  };

  const handleClear = async () => {
    try {
      await clearMainBotThread(projectId, effectiveThreadId);
      await reloadHistory();
      flashStatus(t("Conversation context cleared. History and pinned goals kept."));
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : "Failed to clear session");
    }
  };

  // Main Composer submit (handles slash commands + normal send/steer/queue + image/chip serialization)
  const handleSubmit = async (mode: "send" | "steer" | "queue", followup?: string) => {
    if (handoffTask || sending || !runtime) return;
    if (followup && (activeTurn || draft || chips.length || runtime.thread_id !== effectiveThreadId)) return;
    const rawText = followup || draft.trim();
    if (!rawText && chips.length === 0) return;
    const blocked = runInput.textRestriction(textOnly, picker.supportsText, mode, activeTurn, rawText, chips.length);
    if (blocked) return flashStatus(blocked);

    const addressed = team.members.filter(m=>rawText==="@"+m.name || rawText.startsWith("@"+m.name+" "));
    if (addressed.length && !followup && !chips.length) {
      if (addressed.length!==1 || !canMessage(team,addressed[0]) || mode!=="send" || textOnly)
        return flashStatus(teamText("请选择可私聊的助手。","Choose an available agent."));
      const target=addressed[0];
      team.address(target.id, rawText.slice(target.name.length+1).trim());
      setDraft("");
      return;
    }
    const swarm = !followup && swarmCommand(team, rawText);
    if (swarm) {
      if (chips.length || mode!=="send" || textOnly) return flashStatus(teamText(
        "请使用不含附件的普通消息，并在派工前核对目标。",
        "Use a plain message without attachments and review the goal before dispatch."));
      if (activeThread?.scope_kind === "scratch") return flashStatus(teamText(
        "请先将临时聊天转为项目聊天。", "Promote this scratch chat before delegating."));
      team.suggestSwarm(swarm.text, swarm.intent);
      setDraft("");
      return openRightTabByUser("team");
    }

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
      if (picker.blocked) { flashStatus(picker.blocked); return; }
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
    if (mode !== "steer" && picker.blocked) { flashStatus(picker.blocked); return; }
    if (chips.some(chip => chip.reviewBinding)) {
      setSending(true);
      try {
        const verified = await currentReviewQuotes(chips, scope).catch(() => false);
        if (currentScope.current !== workflowScope) return;
        if (!verified) {
          flashStatus(t("The review source changed or is unavailable. Remove the quote and select it again."));
          return;
        }
      } finally {
        setSending(false);
      }
    }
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
        if (isCurrent()) flashStatus(outcome.notice);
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
          ...chatRequestDefaults,
          message: composedMessage,
          review_notes: attachedNotes.length ? attachedNotes : undefined,
          page_annotation: pageNote ? { key: pageNote.key, service_id: pageNote.service_id } : undefined,
          thread_key: effectiveThreadId,
          text_only: textOnly || undefined,
          permission_profile: tierMeta.profile,
          dangerous_ack: tierMeta.profile === "dangerous_full" ? true : undefined,
          image_inputs: imageInputs.length ? imageInputs : undefined,
          attachments: attachmentsPayload.length ? attachmentsPayload : undefined,
          attachment_refs: attachmentsPayload.length ? attachmentsPayload : undefined,
        },
        projectId, effectiveThreadId,
      );
      if (result.ok === false) throw new Error(result.reason);
      await Promise.all([loadOverview(), loadRuntime(), loadPendingProposals(), loadCheckpoints(), loadDiff()]);
    } catch (err) {
      flashStatus(runInput.sendError(err));
      setOptimisticTurns([]);
      setDraft((value) => value || rawText);
      setChips((items) => [...items, ...chips]);
      void checkout.refresh();
    } finally {
      setSending(false);
    }
  };

  const handleStopRun = async (force = false) => {
    if (!activeTurn) return false;
    try {
      await controlWebChatTurn(projectId, activeTurn.turn_id, {
        operation: force ? "force_stop" : "cancel", expected_attempt_id: activeTurn.current_attempt_id,
      });
      if (!isCurrent()) return true;
      if (force) clearLiveStream();
      await refreshCoreAsync();
      return true;
    } catch (err) {
      if (isCurrent()) flashStatus(err instanceof Error ? err.message : t("Could not stop the turn."));
      return false;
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
    if (!turn.messageId) return flashStatus(t("This reply cannot be forked. Use Quote instead."));
    try {
      const res = await forkWebChatMessage(projectId, turn.messageId, `Fork · ${(activeThread?.title || "Chat").slice(0, 28)}`);
      const id = String((res.thread as Record<string, unknown> | undefined)?.thread_id || "");
      if (!id) throw new Error(t("Fork did not return a thread."));
      rememberForkSettings(projectId, id, { provider, model: selectedModel || "", effort: selectedEffort }, permissionTier);
      await loadOverview();
      setActiveThreadId(id);
    } catch (err) {
      flashStatus(err instanceof Error ? err.message : t("Fork failed. Use Quote instead."));
    }
  };

  const newChat = <NewChatActions key={effectiveThreadId} onCreate={scope => { closeMobileList(); void handleCreateThread(scope); }} />;
  const quoteToMain=(text:string)=>{
    team.address("");
    setDraft(prev=>[prev,text].filter(Boolean).join("\n\n"));
    if(compact) setRightOpen(false);
    requestAnimationFrame(()=>shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
  };
  const activeAgents = team.members.filter(m=>latest(m).active);
  const boards = team.swarms.filter(s=>!s.archived && s.phase==="pending");
  const openAgents = () => {
    team.focus("");
    openRightTabByUser("team");
  };
  const agents = activeAgents.length || boards.length || team.approvals.length ? {
    count: activeAgents.length, pending: team.approvals.length,
    open: () => {
      const board = boards[0];
      if (boards.length===1 && !team.approvals.length && activeAgents.every(m=>board.roster.includes(m.id))) {
        team.viewSwarm(board.id);
        openRightTabByUser("team");
      } else openAgents();
    },
  } : undefined;
  const hasTeamSummary = team.members.length > 0 || team.swarms.some(s => !s.archived)
    || team.groups.length > 0 || team.agenda.some(j => j.phase === "pending");
  const hasTimeline = renderedTurns.length > 0 || delivery.items.length > 0 || !!reviews.cards || hasTeamSummary;
  const showStart = runtime && !hasTimeline && !activeTurn && !reviews.hasDock && !receipts.items.length
    && !runtime.queue?.some(item => item.conversation_id === conversationId);
  return (
    <DeliveryContext.Provider value={{...delivery, team, browserEnabled: overview?.browser_enabled,
      openBrowser: () => { team.visit("browser"); openRightTabByUser("team"); }}}>
    <SwarmSession team={team} showChat={()=>{if(compact)setRightOpen(false);}}>
    <TurnDiffContext.Provider value={{ ...turnDiff, files, projectId, checkoutId, root: checkout.selected?.path, thread: effectiveThreadId }}>
    <div
      ref={shell}
      className={`mb-shell ${sidebarOpen ? "has-sidebar" : ""} ${rightOpen ? "has-right" : ""}`}
      data-testid="main-bot-page" data-focused={focused}
    >
      {/* LEFT RAIL: Attention Sidebar */}
      {sidebarOpen && (
        <ThreadAttentionSidebar
          unread={unread}
          projectId={projectId}
          threads={overview?.threads ?? []}
          counts={overview?.counts ?? EMPTY_COUNTS}
          activeThreadId={effectiveThreadId}
          gitHooks={overview?.git_hooks}
          includeArchived={includeArchived}
          onToggleIncludeArchived={() => setIncludeArchived((v) => !v)}
          onClose={compact ? closeMobileList : undefined}
          onSelectThread={(tid) => { closeMobileList(); setActiveThreadId(tid); }}
          newChatActions={compact && newChat}
          onRenameThread={handleRenameThread}
          onTogglePin={handleTogglePin}
          onPromoteScratch={handlePromoteScratch}
          onSettleThread={handleSettleThread}
          onArchiveThread={handleArchiveThread}
        />
      )}

      {/* CENTER: Thread Header + Semantic Timeline + Dock/Composer */}
      <section className="mb-center-column" aria-label={t("Chat")}>
        <DecisionFocus project={projectId} thread={effectiveThreadId}/>
        <MainBotHeader
          workspaceTools={workspaceTools}
          hasUnread={unread.size > 0}
          agents={agents}
          needsCount={overview?.counts?.needs_you ?? 0}
          newChatActions={!(compact && sidebarOpen) && newChat}
          {...headerPanels}
          activeThread={activeThread}
          effectiveThreadId={effectiveThreadId}
          statusBanner={statusBanner}
          diff={diff}
          onRenameThread={handleRenameThread}
          onPromoteScratch={handlePromoteScratch}
          onOpenDiff={openWorkspaceDiff}
          activity={reviews.activity}
          onSelectTool={tab=>tab==="team" ? openAgents() : selectTool(tab)}
          canResume={checkout.ready && !!terminalSessionId(terminalContext)}
          onOpenTerminal={() => {
            if (!checkout.ready) { flashStatus(t("Select a Git workspace first.")); return; }
            onOpenTerminal(buildTerminalHandoff(terminalContext));
          }}
        />

        {hasTimeline && <MainBotTimeline
          readOnly={Boolean(handoffTask)}
          projectId={projectId}
          turns={renderedTurns}
          onPreparePrd={permissionTier !== "full" && rightTab !== "prd" && !sending && !activeTurn
            ? reply => openRightTabByUser("prd", undefined, reply) : undefined}
          onReviewPermissions={provider === "codex-headless" && permissionTier === "ask" && !sending && !activeTurn
            ? () => picker.setEntry("permissions") : undefined}
          reviewCards={reviews.cards}
          teamSummary={hasTeamSummary ? <TeamSummary key={workflowScope} team={team} quote={quoteToMain}
            open={() => openRightTabByUser("team")} /> : undefined}
          onDeliveryDraft={(text, marker) => {
            setDraft(prev => prev.includes(marker) ? prev : [prev, text].filter(Boolean).join("\n\n"));
            requestAnimationFrame(() => shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
          }}
          onOperations={() => openRightTabByUser("operations")}
          hasActiveRun={Boolean(activeTurn)}
          onSwarm={text => { team.suggestSwarm(text); openRightTabByUser("team"); }}
          onReplyTurn={(turn) => {
            setChips((prev) => [
              ...prev,
              {
                id: `reply:${turn.id}`,
                kind: "quote", attachmentScope: workflowScope,
                label: `Reply to ${turn.role === "user" ? "your message" : "Agent"}`,
                detail: turn.content.slice(0, 100),
                value: `> ${turn.content.split("\n").slice(0, 4).join("\n> ")}`,
              },
            ]);
          }}
          onForkTurn={(turn) => void handleForkTurn(turn)}
          onCompare={turn => team.compare({message_id: turn.messageId || "", checkout_id: checkoutId || "", excerpt: turn.content})}
          onEditRewindTurn={editFromHere}
          onPreviewHtml={(html) => {
            setPreviewSourceHtml(html);
            openRightTabByUser("preview");
          }}
          onAddPromptToDraft={(prompt) => {
            setDraft(current => current.includes(prompt) ? current : [prompt, current].filter(Boolean).join("\n\n"));
            flashStatus(t("Added to your draft. Review before sending."));
          }}
        />}

        {handoffTask ? <HandoffNotice projectId={projectId} taskId={handoffTask} /> : team.recipient ?
          <MemberComposer key={workflowScope+team.recipient} team={team}/> : <MainBotComposer
          recipients={!textOnly && !activeTurn ? team.members.filter(member=>canMessage(team,member)) : undefined}
          onAddress={team.address}
          onBrowserCheck={overview?.browser_enabled ? () => { team.visit("browser"); openRightTabByUser("team"); } : undefined}
          key={workflowScope}
          startProject={showStart ? projectName || t("Workspace") : undefined}
          projectId={projectId}
          threadId={effectiveThreadId}
          draft={draft}
          onDraftChange={setDraft}
          chips={chips}
          onAddChip={(chip) =>
            setChips((prev) => (prev.some((c) => c.id === chip.id && c.attachmentScope === workflowScope) ? prev
              : [...prev, { ...chip, attachmentScope: workflowScope }]))
          }
          onRemoveChip={(id) => setChips((prev) => prev.filter((c) => c.id !== id || !chips.includes(c)))}
          picker={picker}
          checkout={checkout}
          onOpenDiff={openWorkspaceDiff}
          permissionTier={permissionTier}
          onPermissionTierChange={setPermissionTier}
          activeTurn={activeTurn} turns={runtime?.turns}
          blockedFollowup={!!pendingInteractions.length || runtime?.queue?.some(item => item.state === "queued")}
          activeRunId={activeTurn?.current_attempt_id || activeTurn?.turn_id || null}
          canSteer={canSteer}
          sending={sending || !runtime}
          contextUsage={contextUsage}
          openStash={openStash && !!overview}
          onStashOpened={onStashOpened}
          goalText={activeThread?.goal_text ? [activeThread.goal_revision && `v${activeThread.goal_revision}`, activeThread.goal_text].filter(Boolean).join(" · ") : ""}
          deliveryCheck={Boolean(uncertain && runInput.pending &&
            runInput.pending.input.composedMessage === serializeComposerChips(draft.trim(), chips).composedMessage)}
          receipts={<MainBotReceipts state={receipts}
            dismiss={(item) => { if (item.id === uncertain?.id) runInput.dismiss(); }}
            onConfirmed={(item, result) => {
              if (item.kind === "queue" || item.kind === "steer") void loadRuntime();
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
          queue={runtime?.queue?.filter(item => item.conversation_id === conversationId) ?? []}
          leasedQueueIds={runtime?.queue_leased_ids}
          onPromoteQueueItem={canSteer && activeTurn ? async (item) => {
            if (sending) return;
            setSending(true);
            try {
              const notice = await runInput.promote(activeTurn, item);
              if (isCurrent()) flashStatus(notice);
              await loadRuntime();
            } finally {
              setSending(false);
            }
          } : undefined}
          onCancelQueueItem={async (qid) => {
            await cancelWebChatQueue(projectId, qid);
            await loadRuntime();
          }}
          onRefreshRuntime={refreshCoreAsync}
          tasks={tasks}
          promptHistory={promptHistory}
          onSubmit={handleSubmit}
          onStopRun={handleStopRun}
          onForceStopRun={() => handleStopRun(true)}
          onQuickCompact={() => handleCompact()}
        />}
      </section>

      {/* RIGHT SURFACE: Diff, Files, Checkpoints, Memory, Side /btw, HTML Preview */}
      {rightOpen && (
        <MainBotRightSurface
          swarmView={team.section==="members" && !!(team.openedSwarm || team.swarmDraft && team.swarmDraft.intent!=="single")}
          teamPanel={<TeamPanel onWorkflow={openWorkflow} browserEnabled={overview?.browser_enabled} key={workflowScope} team={team} trees={checkout.catalog?.worktrees || []} checkout={checkoutId}
            toDraft={quoteToMain} closePanel={()=>setRightOpen(false)}
            shell={shell} returnToChat={() => { if (compact) setRightOpen(false); }} />}
          key={checkoutId || projectId}
          operations={{
            onWorkflowHandoff: recordHandoff,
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
          onAttachFileToComposer={files.attachFile}
          sideMessages={sideMessages}
          sideBusy={sideBusy || Boolean(picker.blocked)}
          onSendSideChat={handleSendSideChat}
          onAddSideReplyToMain={(content) => {
            setChips((prev) => [...prev, { id: `btw:${Date.now()}`, kind: "quote", attachmentScope: workflowScope, label: "From /btw Side Chat", detail: content.slice(0, 100), value: `Context from /btw side chat:\n${content}` }]);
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
            setRightOpen(false);
            if (res.matched_routes?.length && !res.workflow_plan_event_id) {
              setMatched({ routeId: route?.route_id || res.matched_routes[0], taskId: res.task_id,
                title: res.title, objective: route?.objective, parameters: route?.parameters, configDigest: route?.config_digest });
            }
            flashStatus(res.workflow_plan_warning || `PRD v${res.revision} · ${t("Approval recorded")}`);
            await Promise.all([loadOverview(), loadRuntime(), loadPendingProposals(), prd.refresh()]);
          }}
          prdRevision={prdRevision} prdReply={prdReply} prdList={prd.list}
          onRequestPrdRevision={requestRevision}
          onQuoteStage={attachReview}
          proposalBusy={!!interactionController.busyKey}
          onApproveProposal={proposal?.valid ? id => void interactionController.onApproveProposal(proposal, id) : undefined}
          onSelectRoute={routePlan && workflowPreviewTarget?.optionId ? () => {
            void interactionController.onAnswerAskUser(routePlan, {
              option_id: workflowPreviewTarget.optionId, answer: workflowPreviewTarget.optionId,
            });
            setRightOpen(false);
          } : undefined}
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
            openWorkspaceDiff();
          }}
        />
      )}
      {team.comparison && <CompareCandidates key={workflowScope} team={team} target={team.comparison}
        continueWith={member => { team.focus(member); openRightTabByUser("team"); }} />}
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
    </TurnDiffContext.Provider>
    </SwarmSession>
    </DeliveryContext.Provider>
  );
}
