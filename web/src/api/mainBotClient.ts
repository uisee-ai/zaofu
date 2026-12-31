import { browserReceiptId, receiptFetch, type TrackedRequest } from "./mainBotReceipts.js";
import { webActionAuthHeaders } from "./dashboardLaunch.js";
import { clearGetCache } from "./queryClient.js";
import { uploadWebChatArtifact } from "./client.js";

function projectPrefix(projectId: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}`;
}

export async function mbFetch<T>(
  projectId: string,
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
    body?: Record<string, unknown>;
    signal?: AbortSignal;
    receipt?: TrackedRequest;
    checkReceipt?: boolean;
  } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const response = await receiptFetch(`${projectPrefix(projectId)}/main-bot${path}`, {
    method,
    headers: {
      Accept: "application/json",
      ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...webActionAuthHeaders(),
      ...(options.checkReceipt ? { "X-ZF-Client-Id": browserReceiptId() } : {}),
    },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal,
    cache: "no-store",
  }, options.receipt);
  const data = (await response.json().catch(() => ({}))) as T & {
    detail?: string;
    reason?: string;
    error?: string;
  };
  if (!response.ok) {
    throw Object.assign(new Error(
      String(data.detail || data.reason || data.error || `Agent API failed (${response.status})`),
    ), { status: response.status });
  }
  if (method !== "GET") {
    clearGetCache(`${projectPrefix(projectId)}/webchat`);
  }
  return data;
}

export type ThreadAttentionBucket =
  | "needs_you"
  | "attention"
  | "working"
  | "pinned"
  | "active"
  | "settled"
  | "archived";

export interface MainBotThreadSummary {
  l1_read_only_lock?: { read_only: boolean; task_id: string } | null;
  has_team?: boolean;
  thread_id: string;
  project_id: string;
  conversation_id: string;
  title: string;
  scope_kind: "project" | "task" | "issue" | "scratch" | "side_chat" | "subagent" | string;
  pinned: boolean;
  pin_order: number;
  archived: boolean;
  settled: boolean;
  goal_text: string;
  goal_revision?: number;
  linked_issue?: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
  bucket: ThreadAttentionBucket;
  priority: number;
  turn_count: number;
  pending_count: number;
  latest_turn_id?: string;
  latest_state: string;
  latest_backend: string;
  latest_updated_at: string;
}

export interface MainBotGitHooksStatus {
  has_hooks: boolean;
  digest: string;
  files: Array<{ path: string; sha256: string; bytes: number }>;
}

export interface MainBotProviderDriverStatus {
  effective_driver: string;
  sdk_installed?: boolean;
  fallback_reason?: string;
  pool?: Record<string, unknown>;
}

export interface MainBotOverview {
  thread_permissions?: boolean;
  browser_enabled?: boolean;
  schema_version: string;
  project_id: string;
  conversation_id: string;
  default_thread_id: string;
  counts: Record<ThreadAttentionBucket, number>;
  threads: MainBotThreadSummary[];
  child_activities: Array<Record<string, unknown>>;
  pending_plan_requests?: Array<Record<string, unknown>>;
  provider_drivers?: Record<string, MainBotProviderDriverStatus>;
  git_hooks: MainBotGitHooksStatus;
}

export interface MainBotSearchHit {
  message_id: string;
  thread_id: string;
  thread_title: string;
  role: string;
  snippet: string;
  created_at: string;
}

export interface MainBotModelOption {
  model: string;
  label: string;
  default: boolean;
  default_effort: string;
  efforts: string[];
}

export interface MainBotModelCatalog {
  backend: string;
  provider_label?: string;
  models: MainBotModelOption[];
  session_defaults?: {
    model: string | null;
    effort: string | null;
    source: string;
  };
  cached?: boolean;
}

export interface MainBotCheckpoint {
  checkpoint_id: string;
  message_id?: string;
  checkout_id?: string;
  project_id: string;
  thread_id: string;
  turn_id: string;
  git_ref?: string;
  ref_name?: string;
  tree_sha: string;
  head_sha: string;
  branch?: string;
  prompt_preview?: string;
  created_at: string;
}

export interface MainBotDiffResponse {
  available?: boolean;
  branch: string;
  head?: string;
  head_sha?: string;
  additions?: number;
  insertions?: number;
  deletions: number;
  files: Array<{
    path: string;
    status: string;
    additions?: number;
    insertions?: number;
    preview_blob?: string;
    deletions: number;
  }>;
  diff?: string;
  truncated?: boolean;
}

export interface MainBotMemoryEntry {
  entry_id: string;
  ts: string;
  actor: string;
  reason: string;
  undoable: boolean;
  redacted?: boolean;
  summary?: string;
  diff_preview?: string;
}

export interface MainBotMemoryResponse {
  path: string;
  content: string;
  updated_at: string;
  zombie_guard_days: number;
  recent_deleted_count: number;
  history: MainBotMemoryEntry[];
}

export interface MainBotMemoryWriteResponse extends MainBotMemoryResponse {
  ok: boolean;
  blocked_lines: string[];
  archived_to?: string;
}

export interface MainBotTurnDiagnostics {
  permission_profile?: string;
  web_authorization?: string;
  provider_credentials?: string;
  inference?: string;
  tool_execution?: string;
  remediation?: string;
  turn_id: string;
  state: string;
  backend: string;
  model: string;
  reasoning_effort: string;
  provider_session_id: string;
  error_kind: string;
  error_message: string;
  exit_code: number | null;
  latency_ms: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  context_usage?: {
    session: "fresh" | "resumed" | "recovered";
    bridge: "handoff" | "delta" | "none";
    turns: number;
    prompt_chars: number;
    bridge_chars: number;
    summary_chars: number;
  };
  token_scope?: "turn" | "last_request" | "unavailable";
  stderr_tail: string;
  parts_count: number;
  created_at: string;
  updated_at: string;
}

export interface MainBotSkill {
  name: string;
  id: string;
  kind: string;
  description: string;
  source: string;
  publication: "developer_mirrors" | "explicit_only" | "role_or_on_demand" | "project";
  mirror_status: "matched" | "missing_source" | "missing_mirror" | "drifted" | "undeclared" | "unverified" | "not_applicable";
  provider_source: string;
  mirror_source: string;
}

export interface MainBotSkillsCommands {
  commands: Array<{ name: string; kind: string; description: string }>;
  skills: MainBotSkill[];
  skill_error?: string;
}

export function getMainBotOverview(
  projectId: string,
  includeArchived = false,
  signal?: AbortSignal,
): Promise<MainBotOverview> {
  const qs = new URLSearchParams({ include_needs_you: "false" });
  if (includeArchived) qs.set("include_archived", "true");
  return mbFetch<MainBotOverview>(projectId, `/overview?${qs}`, { signal });
}

export function followUpWorkerReport(
  projectId: string,
  reportId: string,
  payload: {
    thread_id: string;
    checkout_id: string;
    head: string;
    question: string;
    request_id: string;
    backend: string;
    model?: string;
  },
): Promise<{ turn_id?: string; status: string }> {
  return mbFetch(projectId, `/worker-reports/${encodeURIComponent(reportId)}/follow-ups`, {
    method: "POST", body: payload, receipt: { project: projectId, thread: payload.thread_id, kind: "dispatch" },
  });
}

export function createMainBotThread(
  projectId: string,
  payload: {
    title?: string;
    scope_kind?: "project" | "task" | "issue" | "scratch" | "side_chat";
    thread_id?: string;
    linked_issue?: Record<string, unknown>;
  } = {},
): Promise<{ ok: boolean; thread: MainBotThreadSummary }> {
  return mbFetch(projectId, "/threads", { method: "POST", body: payload });
}

export function patchMainBotThread(
  projectId: string,
  threadId: string,
  patch: {
    title?: string;
    pinned?: boolean;
    pin_order?: number;
    archived?: boolean;
    settled?: boolean;
    goal_text?: string;
    promote?: boolean;
    scope_kind?: string;
  },
): Promise<{ ok: boolean; thread: MainBotThreadSummary }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}`, {
    method: "PATCH",
    body: patch,
  });
}

export function searchMainBotMessages(
  projectId: string,
  q: string,
  threadId = "",
  limit = 25,
  signal?: AbortSignal,
): Promise<{ query: string; items: MainBotSearchHit[]; engine: string }> {
  const qs = new URLSearchParams({ q, limit: String(limit) });
  if (threadId) qs.set("thread_id", threadId);
  return mbFetch(projectId, `/search?${qs.toString()}`, { signal });
}

export function getMainBotModelCatalog(
  projectId: string,
  backend: string,
  threadKey = "",
  refresh = false,
  signal?: AbortSignal,
): Promise<MainBotModelCatalog> {
  const qs = new URLSearchParams({ backend });
  if (threadKey) qs.set("thread_key", threadKey);
  if (refresh) qs.set("refresh", "true");
  return mbFetch(projectId, `/model-catalog?${qs.toString()}`, { signal });
}

export function compactMainBotThread(
  projectId: string,
  threadId: string,
  payload: { summary?: string; instructions?: string } = {},
): Promise<{
  ok: boolean;
  summary_id: string;
  summary: string;
  covered_count: number;
  reset_backends: string[];
}> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/compact`, {
    method: "POST",
    body: payload,
  });
}

export function clearMainBotThread(
  projectId: string,
  threadId: string,
): Promise<{ ok: boolean; reset_backends: string[] }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/clear`, {
    method: "POST",
    body: {},
  });
}

export function leaseMainBotQueueItem(
  projectId: string,
  queueId: string,
  release = false,
  owner = "web",
): Promise<{ ok: boolean; queue_id: string; leased: boolean }> {
  return mbFetch(projectId, `/queue/${encodeURIComponent(queueId)}/edit-lease`, {
    method: "POST",
    body: { release, owner },
  });
}

export function patchMainBotQueueItem(
  projectId: string,
  queueId: string,
  message: string,
  owner = "web",
): Promise<{ ok: boolean; item: Record<string, unknown> }> {
  return mbFetch(projectId, `/queue/${encodeURIComponent(queueId)}`, {
    method: "PATCH",
    body: { message, owner },
  });
}

export function reorderMainBotQueue(
  projectId: string,
  threadId: string,
  queueIds: string[],
  conversationId?: string,
): Promise<{ ok: boolean; queue_ids: string[] }> {
  return mbFetch(projectId, "/queue/reorder", {
    method: "POST",
    body: { thread_id: threadId, queue_ids: queueIds, conversation_id: conversationId },
  });
}

export function getMainBotTurnDiagnostics(
  projectId: string,
  turnId: string,
): Promise<MainBotTurnDiagnostics> {
  return mbFetch(projectId, `/turns/${encodeURIComponent(turnId)}/diagnostics`);
}

export function listMainBotCheckpoints(
  projectId: string,
  threadId: string,
): Promise<{ thread_id: string; checkpoints: MainBotCheckpoint[] }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/checkpoints`);
}

export function createMainBotCheckpoint(
  projectId: string,
  threadId: string,
  promptPreview = "Manual checkpoint",
  checkoutId?: string,
): Promise<{ ok: boolean; checkpoint: MainBotCheckpoint }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/checkpoints`, {
    method: "POST",
    body: { prompt_preview: promptPreview, checkout_id: checkoutId },
  });
}

export interface MainBotRewindPreview {
  checkpoint_id: string;
  checkout_id: string;
  branch: string;
  head_sha: string;
  overwrite: string[];
  preserve: string[];
  staged: string[];
  messages: number;
  preview_version: string;
}

export function previewMainBotRewind(
  projectId: string, threadId: string, checkpointId: string, checkoutId?: string, signal?: AbortSignal,
): Promise<MainBotRewindPreview> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/rewind/preview`, {
    method: "POST",
    signal,
    body: { checkpoint_id: checkpointId, checkout_id: checkoutId },
  });
}

export function rewindMainBotThread(
  projectId: string,
  threadId: string,
  checkpointId: string,
  restoreFiles: boolean,
  checkoutId?: string,
  previewVersion?: string,
): Promise<{
  ok: boolean;
  checkpoint_id: string;
  restore_files: boolean;
  files_restored: boolean;
  restored_message_count?: number;
}> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/rewind`, {
    method: "POST",
    body: { checkpoint_id: checkpointId, restore_files: restoreFiles, checkout_id: checkoutId, preview_version: previewVersion },
  });
}

export interface ChatWorktree {
  linked?: boolean;
  id: string;
  path: string;
  name: string;
  branch: string;
  head: string;
}

export interface ChatCheckoutCatalog {
  host: string;
  worktrees: ChatWorktree[];
  branches: string[];
  default_id: string;
}

export function getChatCheckouts(projectId: string, checkoutId = "") {
  return mbFetch<ChatCheckoutCatalog>(projectId, `/checkouts?checkout_id=${encodeURIComponent(checkoutId)}`, {
    signal: AbortSignal.timeout(15000),
  });
}

export function selectChatBranch(projectId: string, source: string, branch: string, create: boolean) {
  return mbFetch<ChatCheckoutCatalog & { selected_id: string }>(projectId, "/checkouts", {
    method: "POST", body: { source, branch, create },
  });
}

export function getMainBotDiff(
  projectId: string,
  baseRef = "",
  checkoutId = "",
): Promise<MainBotDiffResponse> {
  const qs = new URLSearchParams({ base_ref: baseRef, checkout_id: checkoutId });
  return mbFetch(projectId, `/diff?${qs}`);
}

export function listMainBotFiles(
  projectId: string,
  q = "",
  limit = 80,
  checkoutId = "",
): Promise<{ items: Array<{ path: string; size: number; kind: string }> }> {
  const qs = new URLSearchParams({ q, limit: String(limit), checkout_id: checkoutId });
  return mbFetch(projectId, `/files?${qs.toString()}`);
}

export type FilePresentation = { html?: string; media?: string; entry?: string; error?: string };

export function readMainBotFile(
  projectId: string,
  path: string,
  checkoutId = "",
): Promise<{ path: string; content: string; lines: number; truncated: boolean; size: number; preview_blobs?: string[];
  preview?: FilePresentation }> {
  const qs = new URLSearchParams({ path, checkout_id: checkoutId });
  return mbFetch(projectId, `/file?${qs.toString()}`);
}

export function getMainBotMemory(projectId: string): Promise<MainBotMemoryResponse> {
  return mbFetch(projectId, "/memory");
}

export function putMainBotMemory(
  projectId: string,
  payload: {
    content: string;
    actor?: string;
    reason?: string;
    user_prompt_context?: string;
    enforce_zombie_guard?: boolean;
  },
): Promise<MainBotMemoryWriteResponse> {
  return mbFetch(projectId, "/memory", { method: "PUT", body: payload });
}

export function undoMainBotMemory(
  projectId: string,
  entryId: string,
): Promise<MainBotMemoryResponse> {
  return mbFetch(projectId, "/memory/undo", {
    method: "POST",
    body: { entry_id: entryId },
  });
}

export function storeMainBotSecret(
  projectId: string,
  payload: { name: string; value: string; thread_id?: string },
): Promise<{ ok: boolean; name: string; secret_ref: string; path: string; mode: string }> {
  return mbFetch(projectId, "/secrets", { method: "POST", body: payload });
}

export function getMainBotSkillsCommands(
  projectId: string, provider: string, checkoutId: string | undefined, signal: AbortSignal,
): Promise<MainBotSkillsCommands> {
  const qs = new URLSearchParams({ provider, checkout_id: checkoutId ?? "" });
  return mbFetch(projectId, `/skills-commands?${qs}`, { signal });
}

export function previewMainBotHtml(
  projectId: string,
  html: string,
  viewport: "fixed",
): Promise<{ ok: boolean; html: string; csp: string; sandbox: string; warnings?: string[] }> {
  return mbFetch(projectId, "/html-preview", { method: "POST", body: { html, viewport } });
}

export async function uploadMainBotImageFile(
  projectId: string,
  file: File,
): Promise<{
  artifactRef: string;
  versionId: string;
  name: string;
  mimeType: string;
  dataUrl: string;
}> {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Failed to read image file"));
    reader.readAsDataURL(file);
  });
  const base64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : "";
  const mimeType = file.type || "image/png";
  const uploaded = await uploadWebChatArtifact(projectId, {
    name: file.name || `image-${Date.now()}.png`,
    content_type: mimeType,
    encoding: "base64",
    content: base64,
    kind: "image_attachment",
  });
  const versionId = uploaded.artifact?.version_id || "";
  return {
    artifactRef: versionId ? `artifact://${versionId}` : "",
    versionId,
    name: file.name || "image.png",
    mimeType,
    dataUrl,
  };
}

// --- ZF-SPEC-009: Main Bot PRD Preview / Approve & Unified Workflow Preview ---

export interface MainBotPrdRevisionSummary {
  revision: number;
  event_id: string;
  ts: string;
  title: string;
  source_path: string;
  artifact_ref: string;
  artifact_digest: string;
  byte_count: number;
  turn_id: string;
  summary?: string;
  acceptance?: string[];
  changes?: string;
  exclusions?: string[];
  revises_revision?: number;
  withdrawn?: boolean;
  withdrawable?: boolean;
  approval_state: "draft" | "approved" | "superseded" | "withdrawn" | string;
  approval?: {
    revision: number;
    approval_event_id: string;
    ts: string;
    task_id: string;
    workflow_plan_event_id: string;
    actor?: string;
    matched_routes?: string[];
    workflow_plan_warning?: string;
    full_prd_recommended?: boolean;
    workflow_paused?: boolean;
    workflow_deferred?: boolean;
  } | null;
}

export interface MainBotDetectedPrdFile {
  path: string;
  title: string;
  bytes: number;
  sha256: string;
}

export interface MainBotThreadPrdList {
  schema_version: string;
  project_id: string;
  thread_id: string;
  latest_revision: number;
  latest: MainBotPrdRevisionSummary | null;
  approval_state: "none" | "draft" | "approved" | string;
  approved_revision: number;
  approved_digest: string;
  revisions: MainBotPrdRevisionSummary[];
  linked_task_ids: string[];
  detected_prd_files: MainBotDetectedPrdFile[];
}

export interface MainBotPrdRoutingRecommendation {
  light_conflict?: {
    message: string; criteria_count: number; max_acceptance_criteria?: number;
    scope_count: number; max_scope_files?: number;
  };
  flow_topology?: string;
  schema_version?: string;
  recommended_prd_readiness?: "approved" | "raw" | string;
  recommended_plan_mode?: "task_map_only" | "full" | string;
  recommended_plan_role?: string;
  recommended_skip_scan?: boolean;
  recommended_plan_review?: string;
  detected_change_surface?: string;
  recommended_skip_flow_discovery?: boolean;
  extracted_ac_ids?: string[];
  extracted_ac_count?: number;
  reason?: string;
}

export interface MainBotPrdPreviewDoc {
  schema_version: string;
  project_id: string;
  thread_id: string;
  revision: number;
  latest_revision: number;
  title: string;
  source_path: string;
  artifact_ref: string;
  artifact_digest: string;
  byte_count: number;
  approval_state: string;
  markdown: string;
  read_views?: Record<string, unknown>;
  diff_from_previous: string;
  diff_status?: "initial" | "changed" | "unchanged" | "unavailable";
  previous_revision?: number;
  routing_recommendation?: MainBotPrdRoutingRecommendation | null;
  routing_if_approved?: MainBotPrdRoutingRecommendation | null;
  readiness?: { verdict?: string; gaps?: unknown[]; risks?: unknown[] } | null;
}

export interface MainBotPrdApproveResult {
  ok: boolean;
  status: string;
  revision: number;
  title?: string;
  artifact_ref: string;
  artifact_digest: string;
  approval_event_id: string;
  task_id: string;
  workflow_plan_event_id: string;
  workflow_plan_warning?: string;
  matched_routes?: string[];
  workflow_preview?: {
    route_id?: string;
    objective?: string;
    parameters?: Record<string, unknown>;
    config_digest?: string;
  };
  routing_recommendation?: MainBotPrdRoutingRecommendation | null;
}

export interface MainBotWorkflowPreviewResponse {
  prd_blocker?: string;
  prd_review_event_id?: string;
  schema_version: string;
  ok: boolean;
  reason?: string;
  preview_mode: "request_graph" | "static_route";
  project_id: string;
  request_id: string;
  revision: string;
  task_id: string;
  kind: string;
  status: string;
  task_contract_digest?: string;
  run_id?: string;
  origin_binding?: Record<string, unknown>;
  objective?: string;
  scope?: string[];
  acceptance?: string[];
  change_mode?: string;
  proposal_digest?: string;
  compiled_stages?: string[];
  fast_path?: {
    enabled: boolean;
    plan_mode?: string;
    skip_scan?: boolean;
    plan_review?: string;
    change_surface?: string;
  };
  route: {
    route_id?: string;
    family?: string;
    kind?: string;
    tier?: string;
    start_adapter?: string;
    entry_pattern_id?: string;
    topology?: string;
    roles?: string[];
    writer_roles?: string[];
    verify_roles?: string[];
    lane_count?: number;
    output_profile?: string;
    config_digest?: string;
  };
  static_graph: {
    nodes: Array<{ id: string; label: string; kind: string; stage: string }>;
    edges: Array<{ source: string; target: string; label: string }>;
  };
  effective_config_yaml: string;
  config_diff: string;
  can_prepare_request: boolean;
  supports_preview_review: boolean;
  preflight: string;
  preflight_errors: string[];
}

export function getMainBotThreadPrds(
  projectId: string,
  threadId: string,
): Promise<MainBotThreadPrdList> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd`);
}

export function getMainBotPrdPreview(
  projectId: string,
  threadId: string,
  revision: number,
  digest: string,
): Promise<MainBotPrdPreviewDoc> {
  const qs = new URLSearchParams({ revision: String(revision), digest });
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/preview?${qs.toString()}`);
}

export function publishMainBotPrd(
  projectId: string,
  threadId: string,
  payload: {
    title?: string;
    markdown?: string;
    source_path?: string;
    conversation_id?: string;
    turn_id?: string;
    idempotency_key?: string;
    revises_revision?: number;
    revises_digest?: string;
  },
): Promise<MainBotPrdRevisionSummary & { ok: boolean }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/publish`, {
    method: "POST",
    body: payload,
  });
}

type PrdBinding = {
  revision: number;
  artifact_ref: string;
  artifact_digest: string;
  conversation_id?: string;
};

export function approveMainBotPrd(
  projectId: string,
  threadId: string,
  payload: PrdBinding & { task_id?: string; auto_match_workflow?: boolean },
): Promise<MainBotPrdApproveResult> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/approve`, {
    method: "POST",
    body: payload,
  });
}

export function withdrawMainBotPrd(
  projectId: string,
  threadId: string,
  payload: PrdBinding,
): Promise<{ ok: boolean; status: "withdrawn"; revision: number; latest_revision: number }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/withdraw`, { method: "POST", body: payload });
}

export function rematchMainBotPrd(
  projectId: string,
  threadId: string,
  payload: PrdBinding & { workflow_plan_event_id?: string },
): Promise<MainBotPrdApproveResult> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/rematch`, { method: "POST", body: payload });
}

export function deferMainBotPrd(
  projectId: string,
  threadId: string,
  payload: PrdBinding & { workflow_plan_event_id?: string },
): Promise<{ ok: boolean; status: "deferred"; revision: number }> {
  return mbFetch(projectId, `/threads/${encodeURIComponent(threadId)}/prd/defer`, { method: "POST", body: payload });
}

export function previewMainBotWorkflow(
  projectId: string,
  payload: {
    request_id?: string;
    route_id?: string;
    task_id?: string;
    objective?: string;
    parameters?: Record<string, unknown>;
    config_digest?: string;
  },
): Promise<MainBotWorkflowPreviewResponse> {
  return mbFetch(projectId, "/workflow-preview", {
    method: "POST",
    body: payload,
  });
}
