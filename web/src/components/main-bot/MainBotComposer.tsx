import { usePermissionChange } from "./PermissionChange";
import { CheckoutBar, type ChatCheckoutState } from "./CheckoutBar";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import {
  ArrowRight,
  Check,
  LockKeyhole,
  Paperclip,
  MonitorCheck,
  FileCode2,
  GitPullRequest,
  KeyRound,
  ListChecks,
  Map as MapIcon,
  MessagesSquare,
  Plus,
  Scissors,
  Shield,
  ShieldOff,
  Trash2,
  X,
} from "lucide-react";
import type { WebChatQueueItem, WebChatTurn } from "../../api/types";
import {
  getMainBotSkillsCommands,
  listMainBotFiles,
  uploadMainBotImageFile,
  type MainBotSkill,
  type MainBotSkillsCommands,
} from "../../api/mainBotClient";
import { DirectoryAccess } from "./DirectoryAccess";
import { AgentModelPicker } from "./AgentModelPicker";
import type { AgentModelPickerState } from "./useAgentModelPicker";
import { useComposerAction } from "./useComposerAction";
import { MainBotDockIsland } from "./MainBotDockIsland";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ContextUsage } from "./contextUsage";
import type { MainBotInteractionController } from "./useMainBotInteractions";
import {
  PERMISSION_TIERS,
  hasDirectoryGrants,
  permissionDescription,
  type ComposerChip,
  type PermissionTier,
  type PromptStashEntry,
} from "./types";

interface MainBotComposerProps {
  recipients?: {id:string;name:string}[];
  onAddress?: (id:string)=>void;
  startProject?: string;
  projectId: string;
  threadId: string;
  draft: string;
  onDraftChange: (value: string) => void;
  chips: ComposerChip[];
  onAddChip: (chip: ComposerChip) => void;
  onRemoveChip: (id: string) => void;
  picker: AgentModelPickerState;
  checkout: ChatCheckoutState;
  onOpenDiff: () => void;
  permissionTier: PermissionTier;
  onBrowserCheck?: () => void;
  onPermissionTierChange: (tier: PermissionTier) => void;
  activeRunId: string | null;
  activeTurn?: WebChatTurn | null;
  turns?: WebChatTurn[];
  blockedFollowup?: boolean;
  canSteer: boolean;
  sending: boolean;
  contextUsage: ContextUsage;
  openStash: boolean;
  onStashOpened: () => void;
  goalText: string;
  deliveryCheck?: boolean;
  receipts?: React.ReactNode;
  onClearGoal: () => Promise<void>;
  childActivities: Array<Record<string, unknown>>;
  interactionController: MainBotInteractionController;
  hasPendingInteractions: boolean;
  queue: WebChatQueueItem[];
  onCancelQueueItem: (queueId: string) => Promise<void>;
  onPromoteQueueItem?: (item: WebChatQueueItem) => Promise<void>;
  leasedQueueIds?: string[];
  onRefreshRuntime: () => Promise<void>;
  tasks: Array<{ id: string; title: string; status: string }>;
  promptHistory: string[];
  onSubmit: (mode: "send" | "steer" | "queue", followup?: string) => Promise<void>;
  onStopRun: () => Promise<boolean>;
  onForceStopRun: () => Promise<boolean>;
  onQuickCompact: () => Promise<void>;
}

const STASH_STORAGE_KEY = "zf.mainBot.promptStash.v1";
const LARGE_PASTE_BYTES = 32 * 1024;

const STARTERS = [
  { icon: MapIcon, label: "Explore project",
    prompt: "Walk me through the main modules and entry points. Which three files should I read first?" },
  { icon: GitPullRequest, label: "Review changes",
    prompt: "Review my uncommitted changes for regressions and missing tests. If the working tree is clean, review the latest code commit." },
  { icon: ListChecks, label: "Plan a task",
    prompt: "Break the following requirement into tasks with acceptance checks. Wait for my confirmation before implementing." },
  { icon: MessagesSquare, label: "Discuss options",
    prompt: "$zf-committee Compare the following options from development, testing and maintenance perspectives. Explain the trade-offs and recommend one." },
] as const;

function loadStashes(projectId: string): PromptStashEntry[] {
  try {
    const raw = window.localStorage.getItem(`${STASH_STORAGE_KEY}:${projectId}`);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function saveStashesSync(projectId: string, list: PromptStashEntry[]): boolean {
  try {
    const key = `${STASH_STORAGE_KEY}:${projectId}`;
    const serialized = JSON.stringify(list);
    window.localStorage.setItem(key, serialized);
    return window.localStorage.getItem(key) === serialized;
  } catch {
    return false;
  }
}

interface AutocompleteCandidate {
  id: string;
  trigger: "@" | "/" | "$" | "#";
  insertText: string;
  label: string;
  description: string;
  memberId?: string;
  attachFilePath?: string;
  attachTaskId?: string;
  skill?: MainBotSkill;
}

const MIRROR_LABELS: Record<MainBotSkill["mirror_status"], string> = {
  matched: "Mirror matches",
  drifted: "Files differ",
  missing_source: "Missing source",
  missing_mirror: "Missing mirror",
  undeclared: "Undeclared",
  unverified: "Unverified",
  not_applicable: "",
};

export function HandoffNotice({ projectId, taskId }: { projectId: string; taskId: string }) {
  const { t } = useUiPreferences();
  return (
    <div className="mb-handoff-notice" role="status">
      <LockKeyhole size={16} aria-hidden="true" />
      <span>{t("This chat is read-only. Continue in the assigned task.")}</span>
      <a href={`?page=task&project=${encodeURIComponent(projectId)}&task=${encodeURIComponent(taskId)}`}>
        {taskId} <ArrowRight size={15} aria-hidden="true" />
      </a>
    </div>
  );
}

export function MainBotComposer({
  recipients, onAddress,
  startProject,
  projectId,
  threadId,
  draft,
  onDraftChange,
  chips,
  onAddChip,
  onRemoveChip,
  picker,
  checkout,
  onOpenDiff,
  permissionTier,
  onPermissionTierChange,
  onBrowserCheck,
  activeRunId,
  activeTurn, turns = [], blockedFollowup,
  canSteer,
  sending,
  contextUsage,
  openStash,
  onStashOpened,
  goalText,
  deliveryCheck,
  receipts,
  onClearGoal,
  childActivities,
  interactionController,
  hasPendingInteractions,
  queue,
  onCancelQueueItem,
  onPromoteQueueItem,
  leasedQueueIds,
  onRefreshRuntime,
  tasks,
  promptHistory,
  onSubmit,
  onStopRun,
  onForceStopRun,
  onQuickCompact,
}: MainBotComposerProps) {
  const { t, language } = useUiPreferences();
  const browserLabel = language === "zh-CN" ? "浏览器验证" : "Browser check";
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [toast, setToast] = useState<string>("");
  const [historyCursor, setHistoryCursor] = useState<number>(-1);

  // Popover & modal states
  const [morePanel, setMorePanel] = useState<"actions" | "brief" | "credential" | "permissions" | "context" | "stash" | null>(null);
  const moreRef = useRef<HTMLDivElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const contextButton = useRef<HTMLButtonElement>(null);
  const shieldButton = useRef<HTMLButtonElement>(null);
  useEffect(() => { setMorePanel(null); }, [projectId, threadId]);
  useEffect(() => {
    if (openStash) {
      setMorePanel("stash");
      onStashOpened();
    }
  }, [openStash, onStashOpened]);
  useEffect(() => {
    if (!morePanel) return;
    const dismiss = (event: Event) => {
      if (event.target instanceof Node && !moreRef.current?.contains(event.target)) setMorePanel(null);
    };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || event.keyCode === 229) return;
      setMorePanel(null);
      const trigger = morePanel === "permissions" ? shieldButton : morePanel === "context" ? contextButton
        : morePanel === "stash" ? textareaRef : addButton;
      trigger.current?.focus();
    };
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("focusin", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("focusin", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [morePanel]);
  const [stashes, setStashes] = useState<PromptStashEntry[]>(() => loadStashes(projectId));
  const [credentialRef, setCredentialRef] = useState("");
  const validRef = /^secret-ref:[0-9a-f]{32}$/.test(credentialRef.trim());

  // Autocomplete (@ / $ #)
  const [files, setFiles] = useState<{ scope: string; items: Array<{ path: string }> }>();
  const [acIndex, setAcIndex] = useState(0);
  const [acDismissed, setAcDismissed] = useState(false);

  const flashToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((cur) => (cur === msg ? "" : cur)), 2400);
  }, []);

  useEffect(() => {
    setStashes(loadStashes(projectId));
  }, [projectId]);

  // Auto-grow textarea cleanly
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(200, Math.max(44, el.scrollHeight))}px`;
  }, [draft]);

  // Detect active trigger token at end of draft (@, /, $, #)
  const activeTrigger = useMemo(() => {
    if (acDismissed) return null;
    const match = draft.match(/(?:^|\s)([@/$#])([^\s]*)$/);
    if (!match) return null;
    return {
      symbol: match[1] as "@" | "/" | "$" | "#",
      query: match[2].toLowerCase(),
      rawMatch: match[0],
    };
  }, [draft, acDismissed]);

  const checkoutId = checkout.selected?.id;
  const provider = picker.provider;
  const scope = JSON.stringify([projectId, checkoutId, checkout.selected?.head, provider]);
  const [catalog, setCatalog] = useState<{ scope: string; data: MainBotSkillsCommands }>();
  const skillsCommands = checkout.ready && catalog?.scope === scope ? catalog.data : null;
  const needsCatalog = activeTrigger?.symbol === "/" || /(?:^|\s)\$/.test(draft);

  useEffect(() => {
    if (!needsCatalog || !projectId || !checkout.ready) {
      setCatalog(undefined);
      return;
    }
    const controller = new AbortController();
    void getMainBotSkillsCommands(projectId, provider, checkoutId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setCatalog({ scope, data });
      })
      .catch(() => {
        if (!controller.signal.aborted) setCatalog({ scope, data: { skills: [], commands: [], skill_error: "unavailable" } });
      });
    return () => controller.abort();
  }, [needsCatalog, scope, projectId, provider, checkoutId, checkout.ready]);

  const fileQuery = activeTrigger?.symbol === "@" ? activeTrigger.query : undefined;
  const fileScope = JSON.stringify([projectId, threadId, checkoutId, fileQuery]);
  const fileSuggestions = files?.scope === fileScope ? files.items : undefined;
  const catalogPending = (!skillsCommands && (activeTrigger?.symbol === "$" || activeTrigger?.symbol === "/"))
    || (fileQuery !== undefined && !fileSuggestions);
  const references = useMemo(() => {
    const words = new Set(draft.split(/\s+/));
    return (skillsCommands?.skills ?? []).filter((s) => words.has(s.name)).map((s) => s.name);
  }, [draft, skillsCommands]);

  useEffect(() => {
    if (fileQuery === undefined || !projectId) return;
    let current = true;
    const timer = window.setTimeout(() => {
      void listMainBotFiles(projectId, fileQuery, 20, checkoutId)
        .then((res) => { if (current) setFiles({ scope: fileScope, items: res.items || [] }); })
        .catch(() => { if (current) setFiles({ scope: fileScope, items: [] }); });
    }, 100);
    return () => { current = false; window.clearTimeout(timer); };
  }, [fileScope, fileQuery, projectId, checkoutId]);

  const candidates = useMemo<AutocompleteCandidate[]>(() => {
    if (!activeTrigger) return [];
    const { symbol, query } = activeTrigger;
    if (symbol === "/") {
      const local: AutocompleteCandidate[] = onBrowserCheck && "browser".startsWith(query)
        ? [{id: "browser:preview", trigger: "/", insertText: "", label: "/browser", description: browserLabel}] : [];
      if (!chips.length && !activeTurn && permissionTier !== "text" && draft.trimStart() === activeTrigger.rawMatch.trimStart()) {
        for (const [label, description] of [
          ["/swarm", language==="zh-CN" ? "并行协作与独立复核" : "Coordinate parallel work and verification"],
          ["/assign", language==="zh-CN" ? "委托一位独立助手" : "Delegate to a single subagent"],
        ]) {
          if (label.startsWith("/"+query)) local.push({id:"agent:"+label, trigger:"/", label, insertText:label+" ", description});
        }
      }
      return [...local, ...(skillsCommands?.commands ?? [])
        .filter((c) => !query || c.name.toLowerCase().includes(query) || c.description.toLowerCase().includes(query))
        .slice(0, 8)
        .map<AutocompleteCandidate>((c) => ({
          id: `cmd:${c.name}`,
          trigger: "/",
          insertText: `${c.name} `,
          label: c.name,
          description: c.description,
        }))];
    }
    if (symbol === "$") {
      return (skillsCommands?.skills ?? [])
        .filter((s) => query
          ? s.name.toLowerCase().includes(query) || s.description.toLowerCase().includes(query)
          : s.publication !== "explicit_only" && s.publication !== "role_or_on_demand")
        .map((s) => ({
          skill: s,
          id: `skill:${s.id}`,
          trigger: "$",
          insertText: `${s.name} `,
          label: s.name,
          description: s.description,
        }));
    }
    if (symbol === "#") {
      return tasks
        .filter((t) => !query || t.id.toLowerCase().includes(query) || t.title.toLowerCase().includes(query))
        .slice(0, 8)
        .map((t) => ({
          id: `task:${t.id}`,
          trigger: "#",
          insertText: `#${t.id} `,
          label: `#${t.id}`,
          description: `${t.title} (${t.status})`,
          attachTaskId: t.id,
        }));
    }
    // A recipient must be the entire draft. Inline mentions still complete files and tasks.
    const matches=draft===activeTrigger.rawMatch && draft.startsWith("@") && !chips.length
      ? recipients?.filter(m=>m.name.toLowerCase().startsWith(query)) || [] : [];
    const memberItems=matches.sort((a,b)=>Number(b.name.toLowerCase()===query)-Number(a.name.toLowerCase()===query))
      .slice(0,5).map<AutocompleteCandidate>(m=>({
        id:"member:"+m.id,trigger:"@",insertText:"",label:"@"+m.name,memberId:m.id,
        description:language==="zh-CN" ? "切换到成员私聊" : "Private message",
      }));
    const fileItems: AutocompleteCandidate[] = (fileSuggestions ?? []).slice(0, 6).map((f) => ({
      id: `file:${f.path}`,
      trigger: "@",
      insertText: `@${f.path} `,
      label: `@${f.path}`,
      description: "Workspace file",
      attachFilePath: f.path,
    }));
    const taskItems: AutocompleteCandidate[] = tasks
      .filter((t) => !query || t.id.toLowerCase().includes(query) || t.title.toLowerCase().includes(query))
      .slice(0, 4)
      .map((t) => ({
        id: `at-task:${t.id}`,
        trigger: "@",
        insertText: `@${t.id} `,
        label: `@${t.id}`,
        description: `Task · ${t.title}`,
        attachTaskId: t.id,
      }));
    return [...memberItems, ...fileItems, ...taskItems];
  }, [activeTrigger, skillsCommands, tasks, fileSuggestions, onBrowserCheck, browserLabel, draft, recipients, chips.length, language, activeTurn, permissionTier]);

  const skillError = activeTrigger?.symbol === "$" && skillsCommands?.skill_error;
  const showSkillHint = activeTrigger?.symbol === "$" && skillsCommands && !skillError && !candidates.length;
  useEffect(() => {
    setAcIndex(0);
  }, [activeTrigger?.symbol, activeTrigger?.query, scope]);
  const selectedOption = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    selectedOption.current?.scrollIntoView({ block: "nearest" });
  }, [acIndex, candidates.length]);

  const applyCandidate = (cand: AutocompleteCandidate) => {
    if(cand.memberId && onAddress) {
      onDraftChange("");
      onAddress(cand.memberId);
      return;
    }
    const replaced = draft.replace(/(?:^|\s)([@/$#])([^\s]*)$/, (full) => {
      const leading = full.startsWith(" ") || full.startsWith("\n") ? full[0] : "";
      return `${leading}${cand.insertText}`;
    });
    onDraftChange(replaced);
    if (cand.id === "browser:preview") onBrowserCheck?.();
    if (cand.attachFilePath) {
      onAddChip({
        id: `file:${cand.attachFilePath}`,
        kind: "file",
        label: cand.attachFilePath.split("/").pop() || cand.attachFilePath,
        detail: cand.attachFilePath,
        value: cand.attachFilePath,
      });
    } else if (cand.attachTaskId) {
      onAddChip({
        id: `task:${cand.attachTaskId}`,
        kind: "task",
        label: cand.attachTaskId,
        detail: cand.description,
        value: cand.attachTaskId,
      });
    }
    textareaRef.current?.focus();
  };

  const handleFilesAdded = async (files: FileList | File[]) => {
    const list = Array.from(files);
    if (!list.length) return;
    setUploading(true);
    try {
      for (const file of list) {
        if (file.type.startsWith("image/")) {
          const uploaded = await uploadMainBotImageFile(projectId, file);
          onAddChip({
            id: `img:${uploaded.versionId || Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
            kind: "image",
            label: uploaded.name,
            value: uploaded.artifactRef || uploaded.dataUrl,
            artifactRef: uploaded.artifactRef,
            dataUrl: uploaded.dataUrl,
            mimeType: uploaded.mimeType,
          });
        } else {
          const text = await file.text();
          onAddChip({
            id: `file-up:${file.name}-${Date.now()}`,
            kind: "large_paste",
            label: file.name,
            detail: `${Math.max(1, Math.round(file.size / 1024))} KiB`,
            value: text.slice(0, 64000),
            lineCount: text.split("\n").length,
          });
        }
      }
      flashToast(`Attached ${list.length} item(s)`);
    } catch (err) {
      flashToast(err instanceof Error ? err.message : "Attachment failed");
    } finally {
      setUploading(false);
    }
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const items = Array.from(e.clipboardData?.items ?? []);
    const imageFiles = items
      .filter((item) => item.type.startsWith("image/"))
      .map((item) => item.getAsFile())
      .filter((f): f is File => Boolean(f));
    if (imageFiles.length > 0) {
      e.preventDefault();
      void handleFilesAdded(imageFiles);
      return;
    }
    const text = e.clipboardData?.getData("text/plain") || "";
    if (new Blob([text]).size > LARGE_PASTE_BYTES) {
      e.preventDefault();
      const lines = text.split("\n").length;
      onAddChip({
        id: `paste:${Date.now()}`,
        kind: "large_paste",
        label: `Pasted snippet (${lines} lines)`,
        detail: `${Math.round(new Blob([text]).size / 1024)} KiB`,
        value: text,
        lineCount: lines,
      });
      flashToast("Large paste captured as compact chip");
    }
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragActive(false);
    if (e.dataTransfer?.files?.length) {
      void handleFilesAdded(e.dataTransfer.files);
    }
  };

  const stashCurrentDraft = () => {
    const trimmed = draft.trim();
    if (!trimmed) {
      setMorePanel((panel) => panel === "stash" ? null : "stash");
      return;
    }
    const entry: PromptStashEntry = {
      id: `stash-${Date.now()}`,
      text: trimmed,
      savedAt: new Date().toISOString(),
    };
    const next = [entry, ...stashes].slice(0, 15);
    if (saveStashesSync(projectId, next)) {
      setStashes(next);
      onDraftChange("");
      flashToast("Draft stashed (Mod+S)");
    } else {
      flashToast("Unable to write prompt stash");
    }
  };

  const { button, handleActionKey, sendQueueHeadRef } = useComposerAction({
    activeRunId, hasDraft: Boolean(draft.trim() || chips.length), canSteer,
    hasAttachments: chips.length > 0,
    canStartTurn: checkout.ready && (!picker.blocked || draft.trimStart().startsWith("/")),
    blocked: sending || uploading || Boolean(deliveryCheck),
    onSubmit, onStopRun, onForceStopRun, flashToast,
  });

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.defaultPrevented || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229 || morePanel || picker.open) return;
    if (e.repeat && (e.key === "Enter" || e.key === "Escape")) {
      e.preventDefault();
      return;
    }
    // Mod+S -> Prompt Stash
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      stashCurrentDraft();
      return;
    }

    // An exact agent command opens a local draft even while the remote catalog loads.
    if (!e.shiftKey && e.key==="Enter" && /^\/(assign|swarm)$/i.test(draft.trim())) {
      handleActionKey(e);
      return;
    }
    // A pending completion must not fall through to normal chat submission.
    if (catalogPending && !candidates[acIndex]?.id.startsWith("agent:") && !candidates[acIndex]?.memberId && !e.shiftKey && (e.key === "Enter" || e.key === "Tab")) {
      e.preventDefault();
      return;
    }
    if ((catalogPending || candidates.length > 0 || showSkillHint || skillError) && e.key === "Escape") {
      e.preventDefault();
      setAcDismissed(true);
      return;
    }
    if (candidates.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setAcIndex((i) => (i + 1) % candidates.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setAcIndex((i) => (i - 1 + candidates.length) % candidates.length);
        return;
      }
      if (!e.shiftKey && (e.key === "Enter" || e.key === "Tab")) {
        e.preventDefault();
        applyCandidate(candidates[acIndex] ?? candidates[0]);
        return;
      }
    }

    // Empty-input ArrowUp / ArrowDown history recall
    if (!draft.trim() && e.key === "ArrowUp" && promptHistory.length > 0) {
      e.preventDefault();
      const nextIdx = Math.min(promptHistory.length - 1, historyCursor + 1);
      setHistoryCursor(nextIdx);
      onDraftChange(promptHistory[promptHistory.length - 1 - nextIdx] || "");
      return;
    }
    if (historyCursor >= 0 && e.key === "ArrowDown") {
      e.preventDefault();
      const nextIdx = historyCursor - 1;
      setHistoryCursor(nextIdx);
      onDraftChange(nextIdx < 0 ? "" : promptHistory[promptHistory.length - 1 - nextIdx] || "");
      return;
    }

    handleActionKey(e);
  };

  const { used, limit, estimated } = contextUsage;
  const contextPct = used !== null && limit ? Math.min(100, Math.round(100 * used / limit)) : null;
  const percentLabel = contextPct === null ? "" : `${estimated ? "≈" : ""}${contextPct}%`;
  const permission = usePermissionChange(activeTurn, turns, checkout.selected?.id, permissionTier,
    onPermissionTierChange, !!(sending || uploading || draft || chips.length || blockedFollowup), onSubmit);
  const ShieldIcon = permissionTier === "full" ? ShieldOff : Shield;
  const activeTierMeta =
    PERMISSION_TIERS.find((t) => t.id === permissionTier) ?? PERMISSION_TIERS[1];
  const canSuggest = !draft && !chips.length && !uploading && !sending;

  function insertStarter(text: string) {
    if (!canSuggest) return;
    setAcDismissed(false);
    setHistoryCursor(-1);
    onDraftChange(text);
    textareaRef.current?.focus();
  }

  return (
    <div
      className={`mb-composer-dock${startProject ? " is-start" : ""}${dragActive ? " is-drag-over" : ""}`}
      data-dock-fit="adaptive"
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={() => setDragActive(false)}
      onDrop={handleDrop}
    >
      <MainBotDockIsland
        projectId={projectId}
        threadId={threadId}
        workerContext={{
          backend: picker.provider, model: picker.model?.model,
          checkoutId: checkout.selected?.id,
          busy: Boolean(activeRunId || sending || checkout.busy || picker.blocked),
        }}
        goalText={goalText}
        onClearGoal={onClearGoal}
        childActivities={childActivities}
        interactionController={interactionController}
        hasPendingInteractions={hasPendingInteractions}
        activeTurn={activeTurn}
        queue={queue}
        onCancelQueueItem={onCancelQueueItem}
        onPromoteQueueItem={onPromoteQueueItem}
        leasedQueueIds={leasedQueueIds}
        queueBusy={sending}
        sendQueueHeadRef={sendQueueHeadRef}
        onRefreshRuntime={onRefreshRuntime}
        onFlashToast={flashToast}
      />

      {receipts}
      {startProject && (
        <div className="mb-start-project" data-testid="mb-start-project">
          <img src="/assets/zaofu-steed-48.png" width={26} height={26} alt="" />
          <span title={startProject}>{startProject}</span>
        </div>
      )}
      {permission.notice}
      <div className="mb-composer-card" data-testid="mb-composer">
        {/* Autocomplete popover (@ / $ #) */}
        {candidates.length > 0 && (
          <div
            className="mb-ac-popover"
            role="listbox"
            aria-label={t("Suggestions")}
            data-testid="mb-autocomplete-popover"
          >
            {candidates.map((cand, idx) => (
              <button
                key={cand.id}
                type="button"
                role="option"
                aria-selected={idx === acIndex}
                ref={idx === acIndex ? selectedOption : undefined}
                className={`mb-ac-item ${cand.skill ? "mb-ac-skill" : ""} ${idx === acIndex ? "is-active" : ""}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  applyCandidate(cand);
                }}
              >
                <span className="mb-ac-label mono">{cand.label}</span>
                <span className="mb-ac-desc">{cand.description}</span>
                {cand.skill && (
                  <small title={[...new Set([cand.skill.source, cand.skill.mirror_source, cand.skill.provider_source].filter(Boolean))].join("\n")}>
                    {[
                      cand.skill.source,
                      cand.skill.publication === "explicit_only" && t("Explicit invocation only"),
                      cand.skill.publication === "role_or_on_demand" && t("Role or on demand"),
                      MIRROR_LABELS[cand.skill.mirror_status] && t(MIRROR_LABELS[cand.skill.mirror_status]),
                      picker.label,
                      cand.skill.provider_source ? t("Project entry found")
                        : cand.skill.mirror_source?.startsWith(".codex/skills/") ? ".codex/skills"
                        : t("No project entry"),
                    ].filter(Boolean).join(" · ")}
                  </small>
                )}
              </button>
            ))}
          </div>
        )}

        {catalogPending && (
          <div className="mb-skill-references" role="status">{t("Loading suggestions… Esc to dismiss")}</div>
        )}
        {showSkillHint && (
          <div className="mb-skill-references mb-skill-hint" role="status" data-testid="mb-skill-hint">
            <span>{!skillsCommands.skills.length
              ? t("No skills available for this checkout and provider.")
              : activeTrigger.query ? t("No matching skills.") : t("Type a skill name to search.")}</span>
            <kbd>Esc</kbd>
          </div>
        )}
        {skillError && (
          <div className="mb-skill-references" role="status">{t("Skill list unavailable for this checkout.")}</div>
        )}
        {references.length > 0 && (
          <div className="mb-skill-references" role="status" data-testid="mb-skill-references">
            {t("Referenced")} · {references.join(", ")} · {t("Loading unconfirmed")}
          </div>
        )}

        {/* Context Chips Row */}
        {chips.length > 0 && (
          <div className="mb-chips-row" data-testid="mb-composer-chips">
            {chips.map((chip) => (
              <span key={chip.id} className={`mb-chip kind-${chip.kind}`}>
                {chip.kind === "image" && chip.dataUrl ? (
                  <img src={chip.dataUrl} alt={chip.label} className="mb-chip-thumb" />
                ) : chip.kind === "secret" ? (
                  <KeyRound size={12} />
                ) : (
                  <FileCode2 size={12} />
                )}
                <span className="mb-chip-label" title={chip.detail || chip.label}>
                  {chip.label}
                </span>
                <button
                  type="button"
                  className="mb-chip-remove"
                  aria-label={`Remove ${chip.label}`}
                  onClick={() => onRemoveChip(chip.id)}
                >
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        )}

        {permissionTier !== "full" && /\bprd\b|需求文档/i.test(draft) && (
          <small className="mb-muted" role="status">
            {t("This mode can draft a PRD. Review and publish it manually.")}
          </small>
        )}
        <textarea
          ref={textareaRef}
          className="mb-composer-input"
          aria-label={t("Message ZaoFu")}
          data-testid="mb-composer-textarea"
          rows={2}
          placeholder={startProject ? t("Describe a task or ask a question…") : t("Message ZaoFu, @ to add files, / for commands")}
          value={draft}
          onChange={(e) => {
            setAcDismissed(false);
            setHistoryCursor(-1);
            onDraftChange(e.target.value);
          }}
          onPaste={handlePaste}
          onKeyDown={handleKeyDown}
        />

        {/* SINGLE CALM BOTTOM CONTROL BAR */}
        <div ref={moreRef} className="mb-control-bar">
          <div className="mb-control-left">
            {/* Upload Image / File */}
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              accept="image/*,.txt,.md,.json,.py,.ts,.tsx,.yaml,.yml,.log"
              onChange={(e) => {
                if (e.target.files?.length) void handleFilesAdded(e.target.files);
                e.target.value = "";
              }}
            />
            <button type="button" ref={addButton} className="mb-icon-btn agent-attach-btn"
              title={t("Add to message")} aria-label={t("Add to message")} aria-expanded={morePanel === "actions" || morePanel === "credential" || morePanel === "brief"}
              onClick={() => setMorePanel(morePanel === "actions" || morePanel === "credential" || morePanel === "brief" ? null : "actions")}>
              <Plus size={18} />
            </button>
            <button type="button" ref={shieldButton} className="mb-icon-btn" data-testid="mb-permission-trigger"
              aria-label={`${t("Permissions")} · ${t(activeTierMeta.label)}`} title={`${t("Permissions")} · ${t(activeTierMeta.label)}`}
              aria-haspopup="dialog" aria-expanded={morePanel === "permissions"}
              onClick={() => {
                picker.setEntry(null);
                setMorePanel(morePanel === "permissions" ? null : "permissions");
              }}>
              <ShieldIcon size={16} />
            </button>
            {permissionTier === "full" && <small className="mb-full-access" data-testid="mb-full-access"
              title={t(permissionDescription(activeTierMeta, provider))}>{t(activeTierMeta.label)}</small>}
            {permissionTier === "text" && <small title={t(permissionDescription(activeTierMeta, provider))}>{t(activeTierMeta.label)}</small>}
            {startProject && canSuggest && (
              <div className="mb-start-hints">
                <button type="button" onClick={() => insertStarter("@")}>@ {t("Files")}</button>
                <button type="button" onClick={() => insertStarter("/")}>/ {t("Commands")}</button>
              </div>
            )}
            {morePanel === "permissions" && (
              <div className="mb-mini-popover mb-more-actions" role="dialog" aria-label={t("Permissions")}>
                {PERMISSION_TIERS.map((tier) => <button key={tier.id} type="button" autoFocus={tier.id === permissionTier} aria-pressed={tier.id === permissionTier}
                  disabled={tier.id === "text" && !picker.supportsText}
                  title={tier.id === "text" && !picker.supportsText ? t("Text only is unavailable for this agent.") : t(permissionDescription(tier, provider))}
                  onClick={() => { permission.choose(tier.id); setMorePanel(null); shieldButton.current?.focus(); }}>
                  <span>{t(tier.label)}</span>{tier.id === permissionTier && <Check size={14} />}
                </button>)}
                {hasDirectoryGrants(provider) && permissionTier !== "text" &&
                  <DirectoryAccess projectId={projectId} threadId={threadId} root={checkout.selected?.path}/>}
              </div>
            )}
            {morePanel === "actions" && (
              <div className="mb-mini-popover mb-more-actions" role="group" aria-label={t("Add to message")}>
                <button type="button" disabled={uploading} onClick={() => { setMorePanel(null); fileInputRef.current?.click(); }}>
                  <Paperclip size={15} />{t("Attach file")}
                </button>
                <button type="button" data-testid="brief-open" onClick={() => setMorePanel("brief")}>
                  <ListChecks size={15}/>{language === "zh-CN" ? "补齐需求" : "Clarify requirements"}
                </button>
                {onBrowserCheck && <button type="button" data-testid="browser-open" onClick={() => {
                  setMorePanel(null); onBrowserCheck();
                }}><MonitorCheck size={15} />{browserLabel}</button>}
                <button type="button" onClick={() => { setCredentialRef(""); setMorePanel("credential"); }}>
                  <KeyRound size={15} />{t("Attach credential reference")}
                </button>
              </div>
            )}
            {morePanel === "brief" && <BriefForm key={JSON.stringify([projectId,threadId])}
              zh={language === "zh-CN"} apply={text => {
                onDraftChange([draft, text].filter(Boolean).join("\n\n"));
                setMorePanel(null);
                textareaRef.current?.focus();
              }} />}
            {morePanel === "credential" && (
              <form className="mb-mini-popover mb-credential-ref" onSubmit={(event) => {
                event.preventDefault();
                if (!validRef) return;
                const ref = credentialRef.trim();
                onAddChip({ id: `secret:${ref}`, kind: "secret", label: t("Credential"), detail: ref, value: ref });
                setCredentialRef("");
                setMorePanel(null);
                textareaRef.current?.focus();
              }}>
                <label className="mb-field">{t("Credential reference")}
                  <input autoFocus className="mb-inline-input" value={credentialRef} autoComplete="off" spellCheck={false}
                    placeholder="secret-ref:…" onChange={(event) => setCredentialRef(event.target.value)} />
                </label>
                <small className="mb-muted">{t("Copy a reference from Settings → Credentials.")}</small>
                <button type="submit" className="mb-btn-primary mb-btn-sm" disabled={!validRef}>{t("Attach reference")}</button>
              </form>
            )}
          </div>
          <div className="mb-control-right">
            {toast && <span className="mb-composer-toast" role="status">{toast}</span>}
            <AgentModelPicker picker={picker} onModelEntry={() => setMorePanel(null)}
              permissionTier={permissionTier} onPermissionTierChange={onPermissionTierChange} />
            <div className="mb-popover-anchor">
              <button type="button" ref={contextButton} className="mb-icon-btn mb-context-ring"
                aria-label={[t("Context usage"), percentLabel].filter(Boolean).join(" · ")} aria-expanded={morePanel === "context"}
                title={[t("Context usage"), percentLabel].filter(Boolean).join(" · ")}
                onClick={() => setMorePanel(morePanel === "context" ? null : "context")}>
                <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" fill="none" strokeWidth="2.5">
                  <circle cx="10" cy="10" r="7.5" className="mb-ring-track" />
                  {contextPct !== null && contextPct > 0 && <circle cx="10" cy="10" r="7.5" pathLength="100" stroke="currentColor"
                    strokeDasharray={`${contextPct} 100`} transform="rotate(-90 10 10)" />}
                </svg>
              </button>
              {morePanel === "context" && (
                <div className="mb-mini-popover" data-testid="mb-context-popover">
                  <div className="mb-mini-popover-head"><span>{t("Context usage")}</span><span>{percentLabel}</span></div>
                  <span className="mb-muted">{used === null ? t("No usage reported yet") :
                    `${t(estimated ? "Estimated" : "Last reported") + " "}${used.toLocaleString()}${limit ? " / " + limit.toLocaleString() : ""} tokens`}</span>
                  {!limit && <small className="mb-muted">{t("Context window size unknown")}</small>}
                  <button type="button" className="mb-btn-ghost mb-btn-sm" data-testid="mb-quick-compact-btn"
                    onClick={() => { setMorePanel(null); void onQuickCompact(); }}>
                    <Scissors size={12} /> {t("Compact context")}
                  </button>
                </div>
              )}
              {morePanel === "stash" && (
                <div className="mb-mini-popover mb-stash-popover" data-testid="mb-stash-popover">
                  <div className="mb-mini-popover-head">
                    <span>{t("Prompt stash")}</span>
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-xs"
                      disabled={!draft.trim()}
                      onClick={stashCurrentDraft}
                    >
                      {t("Save draft")}
                    </button>
                  </div>
                  {stashes.length ? (
                    <div className="mb-stash-list">
                      {stashes.map((entry) => (
                        <div key={entry.id} className="mb-stash-row">
                          <button
                            type="button"
                            className="mb-stash-pick"
                            onClick={() => {
                              onDraftChange(entry.text);
                              setMorePanel(null);
                              textareaRef.current?.focus();
                            }}
                          >
                            {entry.text.slice(0, 72)}
                          </button>
                          <button
                            type="button"
                            className="mb-icon-btn"
                            aria-label={t("Delete stash")}
                            onClick={() => {
                              const next = stashes.filter((s) => s.id !== entry.id);
                              if (saveStashesSync(projectId, next)) setStashes(next);
                            }}
                          >
                            <Trash2 size={11} />
                          </button>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="mb-muted">{t("Use ⌘/Ctrl+S to save a draft.")}</p>
                  )}
                </div>
              )}
            </div>

            {button}
          </div>
        </div>
      </div>
      <CheckoutBar key={JSON.stringify([projectId, threadId])} state={checkout} onOpenDiff={onOpenDiff} disabled={Boolean(activeRunId) || sending} />
      {startProject && (
        <div className="mb-start-actions" role="group" aria-label={t("Conversation starters")}
          data-testid="mb-start-actions" aria-hidden={!canSuggest}>
          {STARTERS.map(({ icon: Icon, label, prompt }) => (
            <button key={label} type="button" disabled={!canSuggest} onClick={() => insertStarter(t(prompt))}>
              <Icon size={15} aria-hidden="true" />{t(label)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function BriefForm({zh,apply}: {zh:boolean; apply:(text:string)=>void}) {
  const fields = zh ? ["使用者", "改动范围与限制", "验收标准"] : ["Users", "Scope and constraints", "Acceptance criteria"];
  return <form className="mb-mini-popover mb-brief-form" data-testid="brief-form" onSubmit={event=>{
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const lines = fields.flatMap((field,index)=>{
      const value = String(data.get(String(index)) || "").trim();
      return value ? [`- ${field} · ${value}`] : [];
    });
    if (lines.length) apply(lines.join("\n"));
  }}>
    <strong>{zh ? "补齐需求" : "Clarify requirements"}</strong>
    {fields.map((field,index)=><label key={field} className="mb-field">{field}
      <input className="mb-inline-input" name={String(index)} maxLength={800} autoFocus={!index} autoComplete="off"/>
    </label>)}
    <small className="mb-muted">{zh ? "已有信息可跳过，加入草稿后再发送。" : "Skip known details. Review the draft before sending."}</small>
    <button type="submit" className="mb-btn-primary mb-btn-sm">{zh ? "加入草稿" : "Add to draft"}</button>
  </form>;
}
