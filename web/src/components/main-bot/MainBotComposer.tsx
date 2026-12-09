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
  Bookmark,
  CornerDownLeft,
  FileCode2,
  KeyRound,
  Paperclip,
  Scissors,
  Send,
  Square,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import type { WebChatInteraction, WebChatQueueItem } from "../../api/types";
import {
  listMainBotFiles,
  uploadMainBotImageFile,
  type MainBotModelCatalog,
  type MainBotSkillsCommands,
} from "../../api/mainBotClient";
import { MainBotDockIsland } from "./MainBotDockIsland";
import { MainBotSecretModal } from "./MainBotSecretModal";
import {
  MAIN_BOT_PROVIDERS,
  PERMISSION_TIERS,
  type ComposerChip,
  type MainBotProviderId,
  type PermissionTier,
  type PromptStashEntry,
} from "./types";

interface MainBotComposerProps {
  projectId: string;
  threadId: string;
  draft: string;
  onDraftChange: (value: string) => void;
  chips: ComposerChip[];
  onAddChip: (chip: ComposerChip) => void;
  onRemoveChip: (id: string) => void;
  provider: MainBotProviderId;
  onProviderChange: (provider: MainBotProviderId) => void;
  modelCatalog: MainBotModelCatalog | null;
  selectedModel: string;
  onModelChange: (model: string) => void;
  selectedEffort: string;
  onEffortChange: (effort: string) => void;
  permissionTier: PermissionTier;
  onPermissionTierChange: (tier: PermissionTier) => void;
  activeRunId: string | null;
  sending: boolean;
  contextTokensUsed: number;
  contextTokensLimit: number;
  goalText: string;
  onClearGoal: () => Promise<void>;
  childActivities: Array<Record<string, unknown>>;
  pendingInteractions: WebChatInteraction[];
  onAnswerInteraction: (
    interaction: WebChatInteraction,
    decision: "allow_once" | "allow_session" | "decline",
    declineWords?: string,
  ) => Promise<void>;
  queue: WebChatQueueItem[];
  onCancelQueueItem: (queueId: string) => Promise<void>;
  onRefreshRuntime: () => Promise<void>;
  skillsCommands: MainBotSkillsCommands | null;
  tasks: Array<{ id: string; title: string; status: string }>;
  promptHistory: string[];
  onSubmit: (mode: "send" | "steer" | "queue") => Promise<void>;
  onStopRun: () => Promise<void>;
  onForceStopRun: () => Promise<void>;
  onQuickCompact: () => Promise<void>;
}

const STASH_STORAGE_KEY = "zf.mainBot.promptStash.v1";
const LARGE_PASTE_BYTES = 32 * 1024;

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
  attachFilePath?: string;
  attachTaskId?: string;
}

export function MainBotComposer({
  projectId,
  threadId,
  draft,
  onDraftChange,
  chips,
  onAddChip,
  onRemoveChip,
  provider,
  onProviderChange,
  modelCatalog,
  selectedModel,
  onModelChange,
  selectedEffort,
  onEffortChange,
  permissionTier,
  onPermissionTierChange,
  activeRunId,
  sending,
  contextTokensUsed,
  contextTokensLimit,
  goalText,
  onClearGoal,
  childActivities,
  pendingInteractions,
  onAnswerInteraction,
  queue,
  onCancelQueueItem,
  onRefreshRuntime,
  skillsCommands,
  tasks,
  promptHistory,
  onSubmit,
  onStopRun,
  onForceStopRun,
  onQuickCompact,
}: MainBotComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [toast, setToast] = useState<string>("");
  const [historyCursor, setHistoryCursor] = useState<number>(-1);
  const [stopRequestedAt, setStopRequestedAt] = useState<number | null>(null);
  const [forceStopReady, setForceStopReady] = useState(false);

  // Reset 2-stage stop escalation whenever active run settles or switches
  useEffect(() => {
    setStopRequestedAt(null);
    setForceStopReady(false);
  }, [activeRunId]);

  useEffect(() => {
    if (!stopRequestedAt) return;
    const timer = window.setTimeout(() => setForceStopReady(true), 10_000);
    return () => window.clearTimeout(timer);
  }, [stopRequestedAt]);

  // Popover & modal states
  const [contextPopoverOpen, setContextPopoverOpen] = useState(false);
  const [stashPopoverOpen, setStashPopoverOpen] = useState(false);
  const [stashes, setStashes] = useState<PromptStashEntry[]>(() => loadStashes(projectId));
  const [secretModalOpen, setSecretModalOpen] = useState(false);

  // Autocomplete (@ / $ #)
  const [fileSuggestions, setFileSuggestions] = useState<Array<{ path: string }>>([]);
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

  useEffect(() => {
    if (activeTrigger?.symbol !== "@" || !projectId) return;
    const timer = window.setTimeout(() => {
      void listMainBotFiles(projectId, activeTrigger.query, 20)
        .then((res) => setFileSuggestions(res.items || []))
        .catch(() => setFileSuggestions([]));
    }, 100);
    return () => window.clearTimeout(timer);
  }, [activeTrigger?.symbol, activeTrigger?.query, projectId]);

  const candidates = useMemo<AutocompleteCandidate[]>(() => {
    if (!activeTrigger) return [];
    const { symbol, query } = activeTrigger;
    if (symbol === "/") {
      return (skillsCommands?.commands ?? [])
        .filter((c) => !query || c.name.toLowerCase().includes(query) || c.description.toLowerCase().includes(query))
        .slice(0, 8)
        .map((c) => ({
          id: `cmd:${c.name}`,
          trigger: "/",
          insertText: `${c.name} `,
          label: c.name,
          description: c.description,
        }));
    }
    if (symbol === "$") {
      return (skillsCommands?.skills ?? [])
        .filter((s) => !query || s.name.toLowerCase().includes(query) || s.description.toLowerCase().includes(query))
        .slice(0, 8)
        .map((s) => ({
          id: `skill:${s.id}`,
          trigger: "$",
          insertText: `${s.name} `,
          label: s.name,
          description: s.description || s.source,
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
    // '@' mixes workspace files + tasks
    const fileItems: AutocompleteCandidate[] = fileSuggestions.slice(0, 6).map((f) => ({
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
    return [...fileItems, ...taskItems];
  }, [activeTrigger, skillsCommands, tasks, fileSuggestions]);

  useEffect(() => {
    setAcIndex(0);
  }, [activeTrigger?.symbol, activeTrigger?.query]);

  const applyCandidate = (cand: AutocompleteCandidate) => {
    const replaced = draft.replace(/(?:^|\s)([@/$#])([^\s]*)$/, (full) => {
      const leading = full.startsWith(" ") || full.startsWith("\n") ? full[0] : "";
      return `${leading}${cand.insertText}`;
    });
    onDraftChange(replaced);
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
      setStashPopoverOpen((v) => !v);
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

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Mod+S -> Prompt Stash
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      stashCurrentDraft();
      return;
    }

    // Autocomplete keyboard control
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
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        applyCandidate(candidates[acIndex] ?? candidates[0]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setAcDismissed(true);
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

    // Enter submits (Shift+Enter inserts newline)
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (!draft.trim() && chips.length === 0) return;
      void onSubmit(activeRunId ? "queue" : "send");
    }
  };

  // Context Ring calculations (16px SVG)
  const contextPct = Math.min(
    100,
    Math.max(0, Math.round((contextTokensUsed / Math.max(1, contextTokensLimit)) * 100)),
  );
  const contextTone = contextPct >= 90 ? "err" : contextPct >= 70 ? "warn" : "ok";
  const ringRadius = 6;
  const ringCircumference = 2 * Math.PI * ringRadius;
  const ringOffset = ringCircumference * (1 - contextPct / 100);

  const activeTierMeta =
    PERMISSION_TIERS.find((t) => t.id === permissionTier) ?? PERMISSION_TIERS[1];
  const models = modelCatalog?.models ?? [];
  const activeModelObj = models.find((m) => m.model === selectedModel) ?? models[0];
  const efforts = activeModelObj?.efforts ?? [];

  return (
    <div
      className={`mb-composer-dock ${dragActive ? "is-drag-over" : ""}`}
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
        goalText={goalText}
        onClearGoal={onClearGoal}
        childActivities={childActivities}
        pendingInteractions={pendingInteractions}
        onAnswerInteraction={onAnswerInteraction}
        queue={queue}
        onCancelQueueItem={onCancelQueueItem}
        onRefreshRuntime={onRefreshRuntime}
        onFlashToast={flashToast}
      />

      {/* COMPOSER CARD */}
      <div className="mb-composer-card" data-testid="mb-composer">
        {/* Autocomplete popover (@ / $ #) */}
        {candidates.length > 0 && (
          <div
            className="mb-ac-popover"
            role="listbox"
            aria-label="Suggestions"
            data-testid="mb-autocomplete-popover"
          >
            {candidates.map((cand, idx) => (
              <button
                key={cand.id}
                type="button"
                role="option"
                aria-selected={idx === acIndex}
                className={`mb-ac-item ${idx === acIndex ? "is-active" : ""}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  applyCandidate(cand);
                }}
              >
                <span className="mb-ac-label mono">{cand.label}</span>
                <span className="mb-ac-desc">{cand.description}</span>
              </button>
            ))}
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

        <textarea
          ref={textareaRef}
          className="mb-composer-input"
          aria-label="Message Main Bot"
          data-testid="mb-composer-textarea"
          rows={2}
          placeholder="Ask Main Bot…  (@file, /command, $skill, #task · Paste image · Mod+S stash)"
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
        <div className="mb-control-bar">
          <div className="mb-control-left">
            {/* 5-Provider Selector */}
            <select
              className="mb-control-select"
              aria-label="Provider"
              data-testid="mb-provider-select"
              value={provider}
              onChange={(e) => onProviderChange(e.target.value as MainBotProviderId)}
            >
              {MAIN_BOT_PROVIDERS.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>

            {/* Cached Model Picker (all 5 providers) */}
            <select
              className="mb-control-select mb-model-select"
              aria-label="Model"
              data-testid="mb-model-select"
              value={selectedModel}
              onChange={(e) => onModelChange(e.target.value)}
            >
              {models.length ? (
                models.map((m) => (
                  <option key={m.model} value={m.model}>
                    {m.label || m.model}
                  </option>
                ))
              ) : (
                <option value="">Default model</option>
              )}
            </select>

            {/* Reasoning Effort Picker (shown when model exposes efforts) */}
            {efforts.length > 0 && (
              <select
                className="mb-control-select mb-effort-select"
                aria-label="Reasoning effort"
                data-testid="mb-effort-select"
                value={selectedEffort}
                onChange={(e) => onEffortChange(e.target.value)}
              >
                {efforts.map((eff) => (
                  <option key={eff} value={eff}>
                    {eff}
                  </option>
                ))}
              </select>
            )}

            {/* Visible 3-Tier Permission Picker */}
            <div className={`mb-perm-wrap tone-${activeTierMeta.tone}`}>
              <span className={`mb-perm-dot tone-${activeTierMeta.tone}`} aria-hidden="true" />
              <select
                className="mb-control-select mb-perm-select"
                aria-label="Permission tier"
                data-testid="mb-permission-select"
                title={activeTierMeta.description}
                value={permissionTier}
                onChange={(e) => onPermissionTierChange(e.target.value as PermissionTier)}
              >
                {PERMISSION_TIERS.map((tier) => (
                  <option key={tier.id} value={tier.id}>
                    {tier.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="mb-control-right">
            {toast && <span className="mb-composer-toast" role="status">{toast}</span>}

            {/* 16px SVG Context Ring + 1-click /compact Popover */}
            <div className="mb-popover-anchor">
              <button
                type="button"
                className={`mb-context-ring-btn tone-${contextTone}`}
                aria-label={`Context usage ${contextPct}%`}
                data-testid="mb-context-ring-btn"
                title={`Context ~${contextPct}% · Click to inspect or compact`}
                onClick={() => {
                  setContextPopoverOpen((v) => !v);
                  setStashPopoverOpen(false);
                }}
              >
                <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                  <circle
                    cx="8"
                    cy="8"
                    r={ringRadius}
                    fill="none"
                    stroke="currentColor"
                    strokeOpacity="0.22"
                    strokeWidth="2"
                  />
                  <circle
                    cx="8"
                    cy="8"
                    r={ringRadius}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeDasharray={ringCircumference}
                    strokeDashoffset={ringOffset}
                    strokeLinecap="round"
                    transform="rotate(-90 8 8)"
                  />
                </svg>
                <span className="mono">{contextPct}%</span>
              </button>
              {contextPopoverOpen && (
                <div className="mb-mini-popover" data-testid="mb-context-popover">
                  <div className="mb-mini-popover-head">
                    <span>Context Window</span>
                    <span className="mono">{contextPct}%</span>
                  </div>
                  <p className="mb-muted">
                    ~{contextTokensUsed.toLocaleString()} / {contextTokensLimit.toLocaleString()} est. tokens
                  </p>
                  <button
                    type="button"
                    className="mb-btn-primary mb-btn-sm mb-full-width"
                    data-testid="mb-quick-compact-btn"
                    onClick={() => {
                      setContextPopoverOpen(false);
                      void onQuickCompact();
                    }}
                  >
                    <Scissors size={12} /> Compact context (/compact)
                  </button>
                </div>
              )}
            </div>

            {/* Prompt Stash Button */}
            <div className="mb-popover-anchor">
              <button
                type="button"
                className="mb-icon-btn"
                title="Prompt Stash (Mod+S)"
                aria-label="Prompt stash"
                data-testid="mb-stash-btn"
                onClick={() => {
                  setStashPopoverOpen((v) => !v);
                  setContextPopoverOpen(false);
                }}
              >
                <Bookmark size={14} />
                {stashes.length > 0 && <span className="mb-micro-dot" />}
              </button>
              {stashPopoverOpen && (
                <div className="mb-mini-popover mb-stash-popover" data-testid="mb-stash-popover">
                  <div className="mb-mini-popover-head">
                    <span>Prompt Stash</span>
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-xs"
                      disabled={!draft.trim()}
                      onClick={stashCurrentDraft}
                    >
                      Save draft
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
                              setStashPopoverOpen(false);
                              textareaRef.current?.focus();
                            }}
                          >
                            {entry.text.slice(0, 72)}
                          </button>
                          <button
                            type="button"
                            className="mb-icon-btn"
                            aria-label="Delete stash"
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
                    <p className="mb-muted">Press Mod+S to stash a draft for later.</p>
                  )}
                </div>
              )}
            </div>

            {/* Secret Vault (0600 Zero-Transcript) */}
            <button
              type="button"
              className="mb-icon-btn"
              title="Store secret safely (0600 vault · never written to chat transcript)"
              aria-label="Secret vault"
              data-testid="mb-secret-vault-btn"
              onClick={() => setSecretModalOpen(true)}
            >
              <KeyRound size={14} />
            </button>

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
            <button
              type="button"
              className="mb-icon-btn"
              title="Attach image or file"
              aria-label="Attach file"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
            >
              <Paperclip size={14} />
            </button>

            {/* Primary Action Cluster: During-run Stop / 10s Force Stop / Steer / Queue OR Send */}
            {activeRunId ? (
              <div className="mb-during-run-actions">
                {forceStopReady ? (
                  <button
                    type="button"
                    className="mb-btn-force-stop mb-btn-sm"
                    data-testid="mb-force-stop-btn"
                    title="Force terminate stuck run immediately"
                    onClick={() => void onForceStopRun()}
                  >
                    <Square size={11} /> Force stop
                  </button>
                ) : (
                  <button
                    type="button"
                    className="mb-btn-danger-ghost mb-btn-sm"
                    data-testid="mb-stop-btn"
                    title={
                      stopRequestedAt
                        ? "Stopping… Force stop unlocks after 10s"
                        : "Stop current generation"
                    }
                    onClick={() => {
                      if (!stopRequestedAt) setStopRequestedAt(Date.now());
                      void onStopRun();
                    }}
                  >
                    <Square size={11} /> {stopRequestedAt ? "Stopping…" : "Stop"}
                  </button>
                )}
                <button
                  type="button"
                  className="mb-btn-ghost mb-btn-sm"
                  data-testid="mb-steer-btn"
                  disabled={!draft.trim() && chips.length === 0}
                  title="Interrupt & steer running turn"
                  onClick={() => void onSubmit("steer")}
                >
                  <Zap size={12} /> Steer
                </button>
                <button
                  type="button"
                  className="mb-btn-primary mb-btn-sm"
                  data-testid="mb-queue-btn"
                  disabled={!draft.trim() && chips.length === 0}
                  title="Queue follow-up message"
                  onClick={() => void onSubmit("queue")}
                >
                  <CornerDownLeft size={12} /> Queue
                </button>
              </div>
            ) : (
              <button
                type="button"
                className="mb-send-btn"
                data-testid="mb-send-btn"
                aria-label="Send message"
                disabled={sending || (!draft.trim() && chips.length === 0)}
                onClick={() => void onSubmit("send")}
              >
                <Send size={14} />
              </button>
            )}
          </div>
        </div>
      </div>

      {secretModalOpen && (
        <MainBotSecretModal
          projectId={projectId}
          threadId={threadId}
          onClose={() => setSecretModalOpen(false)}
          onStored={(chip, mode) => {
            onAddChip(chip);
            flashToast(`Stored in private vault (${mode}) · ref inserted`);
          }}
          onError={(msg) => flashToast(msg)}
        />
      )}
    </div>
  );
}
