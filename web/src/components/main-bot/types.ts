import { getUiPreferences, resolvedLanguage } from "../../lib/uiPreferences.js";

export type MainBotSurfaceTab =
  | "team"
  | "operations"
  | "diff"
  | "files"
  | "checkpoints"
  | "memory"
  | "side_chat"
  | "preview"
  | "prd"
  | "workflow";

export type ReviewBinding = { revision: string; digest: string; requestId?: string };
export interface MainBotWorkflowPreviewTarget {
  proposalKey?: string;
  planKey?: string;
  optionId?: string;
  requestId?: string;
  routeId?: string;
  taskId?: string;
  objective?: string;
  parameters?: Record<string, unknown>;
  configDigest?: string;
  title?: string;
}

export type MainBotProviderId =
  | "claude-headless"
  | "codex-headless"
  | "dsh-headless"
  | "qoder-headless"
  | "antigravity-headless";

export function chatTitle(title: string | undefined, threadId: string, projectId: string, t: (label: string) => string) {
  if (!title || title === "New chat" || (title === "Main Bot" && threadId === `kanban:${projectId}`)) return t("New chat");
  return title;
}

export type PermissionTier = "plan" | "ask" | "full" | "text";

export interface ProviderDescriptor {
  id: MainBotProviderId;
  label: string;
  shortLabel: string;
  accent: string;
}

export const MAIN_BOT_PROVIDERS: readonly ProviderDescriptor[] = [
  { id: "codex-headless", label: "Codex", shortLabel: "Codex", accent: "codex" },
  { id: "claude-headless", label: "Claude", shortLabel: "Claude", accent: "claude" },
  { id: "dsh-headless", label: "DSH", shortLabel: "DSH", accent: "dsh" },
  { id: "qoder-headless", label: "Qoder", shortLabel: "Qoder", accent: "qoder" },
  { id: "antigravity-headless", label: "Antigravity", shortLabel: "AGY", accent: "agy" },
] as const;

export interface PermissionTierDescriptor {
  id: PermissionTier;
  label: string;
  shortLabel: string;
  profile: string;
  description: string;
  tone: "ok" | "warn" | "err";
}

export function hasDirectoryGrants(provider: MainBotProviderId): boolean {
  return provider === "codex-headless" || provider === "claude-headless";
}

export function permissionDescription(tier: PermissionTierDescriptor, provider: MainBotProviderId): string {
  return tier.id === "full" && hasDirectoryGrants(provider)
    ? "Run commands and edit this project without asking. Other directories require separate approval."
    : tier.description;
}

export const PERMISSION_TIERS: readonly PermissionTierDescriptor[] = [
  {
    id: "plan",
    label: "Plan",
    shortLabel: "Plan",
    profile: "read_only",
    description: "Read project files and propose changes.",
    tone: "ok",
  },
  {
    id: "ask",
    label: "Ask",
    shortLabel: "Ask",
    profile: "project_writer",
    description: "Write to designated project paths, subject to project gates.",
    tone: "warn",
  },
  {
    id: "full",
    label: "Full Access",
    shortLabel: "Full",
    profile: "workspace_writer",
    description: "Use only in a trusted workspace. The agent can run commands and change files without asking.",
    tone: "err",
  },
  {
    id: "text",
    label: "Text only",
    shortLabel: "Text only",
    profile: "read_only",
    description: "Send just this message without tools, project files or chat history.",
    tone: "ok",
  },
] as const;

export interface ComposerChip {
  id: string;
  kind: "image" | "file" | "task" | "review_notes" | "large_paste" | "secret" | "quote";
  label: string;
  detail?: string;
  value: string;
  dataUrl?: string;
  mimeType?: string;
  artifactRef?: string;
  attachmentScope?: string;
  fileScope?: string;
  reviewBinding?: ReviewBinding;
  lineCount?: number;
  reviewNotes?: ReviewNote[];
  pageAnnotation?: { key: string; service_id: string; projectId: string; threadId: string; checkoutId: string };
}

export interface ReviewNote {
  projectId: string;
  threadId: string;
  checkoutId: string;
  checkpointId: string;
  checkId: string;
  head: string;
  baseTree: string;
  targetTree: string;
  side: "old" | "new";
  id: string;
  file: string;
  lineNumber: number;
  lineText: string;
  note: string;
  createdAt: string;
}

export interface SideChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  ts: string;
  status?: "streaming" | "completed" | "failed";
}

export interface PromptStashEntry {
  id: string;
  text: string;
  savedAt: string;
}

export interface MainBotTurnPart {
  part_id?: string;
  seq?: number;
  kind: string;
  title?: string;
  summary?: string;
  content?: string;
  text?: string;
  tool_name?: string;
  status?: string;
  state?: string;
  command?: string;
  file_path?: string;
  payload?: Record<string, unknown>;
  created_at?: string;
}

export interface MainBotRenderedTurn {
  id: string;
  turnId?: string;
  role: "user" | "assistant" | "system";
  content: string;
  ts: string;
  state: string;
  backend?: string;
  model?: string;
  parts: MainBotTurnPart[];
  usage?: Record<string, unknown>;
  handoff?: { sources: string[]; target: string };
  dividerKind?: "compact" | "clear" | "rewind";
  messageId?: string;
  checkpointId?: string;
  startedAt?: string;
  endedAt?: string;
  waitingApproval?: boolean;
  stoppedByUser?: boolean;
  errorMessage?: string;
}

import type { TerminalProvider } from "../terminal/types";

export function normalizeProviderId(raw: string | undefined): MainBotProviderId {
  const value = String(raw || "").trim().toLowerCase();
  if (value.startsWith("codex")) return "codex-headless";
  if (value.startsWith("claude")) return "claude-headless";
  if (value.startsWith("dsh")) return "dsh-headless";
  if (value.startsWith("qoder")) return "qoder-headless";
  if (value.startsWith("antigravity") || value === "agy") return "antigravity-headless";
  return "codex-headless";
}

export function toTerminalProvider(raw: string | undefined): TerminalProvider {
  const norm = normalizeProviderId(raw);
  if (norm === "claude-headless") return "claude-code";
  if (norm === "dsh-headless") return "dsh";
  if (norm === "qoder-headless") return "qoder";
  if (norm === "antigravity-headless") return "antigravity";
  return "codex";
}

export function providerLabel(raw: string | undefined): string {
  const norm = normalizeProviderId(raw);
  return MAIN_BOT_PROVIDERS.find((p) => p.id === norm)?.label ?? "Codex";
}

export function relativeTimeShort(iso: string | undefined): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return "";
  const diff = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  const zh = resolvedLanguage(getUiPreferences()) === "zh-CN";
  if (diff < 45) return zh ? "刚刚" : "just now";
  if (diff < 3600) return `${Math.max(1, Math.floor(diff / 60))}${zh ? " 分钟" : "m"}`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}${zh ? " 小时" : "h"}`;
  return `${Math.floor(diff / 86400)}${zh ? " 天" : "d"}`;
}
