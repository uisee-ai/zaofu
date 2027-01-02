import { receiptFetch, type TrackedRequest } from "./mainBotReceipts.js";
import { webActionAuthHeaders } from "./dashboardLaunch.js";
import type {
  FleetStats,
  MetricsSnapshotProjection,
  OnboardingStatus,
  LoopViewProjection,
  ActionResponse,
  AgentSessionHistoryPage,
  AgentSessionRawOutput,
  AgentProfileCatalog,
  AgentSummary,
  CausationChain,
  ChannelDetail,
  ChannelHistorySearchResult,
  ChannelsPage,
  CostSummary,
  CandidateDetail,
  DeliveryTrace,
  DeliveryFeaturesPage,
  DiagnosticsDetail,
  DiagnosticsLogsPage,
  OperationsObservability,
  EventsPage,
  FanoutDetail,
  IntegrationQueueProjection,
  TaskPipelineProjection,
  LoopProjection,
  LoopActionResponse,
  LoopLearningPromotionResponse,
  MeasureLoopProjection,
  OperatorInputResponse,
  OperatorInboxProjection,
  OperatorOutputPage,
  OperatorSession,
  PlanPreview,
  ProjectNativeSessionsResponse,
  OverviewPulse,
  RecentEvent,
  RepairActionProjection,
  RoleSummary,
  GoalDossier,
  RunDetail,
  RuntimeResourceProjection,
  RuntimeSummary,
  SearchResult,
  SessionCatalogResponse,
  SessionMutationResponse,
  SkillsSummary,
  Snapshot,
  TakeoverLeasesResponse,
  TargetedResumeResult,
  Task,
  TaskDetail,
  TaskDiff,
  TaskTimeline,
  TraceDetail,
  TraceEventDetail,
  TraceIndexPage,
  TraceSpanPage,
  WorkflowGraph,
  WorkflowRequestDetail,
  WorkflowRequestsPage,
  WorkdirSummary,
  WorkspaceProjectsPage,
  WebChatArtifact,
  WebChatChildActivity,
  WebChatRuntime,
  WebChatSearchResult,
} from "./types";
import { cachedGetJson, clearGetCache } from "./queryClient.js";

async function requestJson<T>(
  path: string,
  options: { bypassCache?: boolean; signal?: AbortSignal } = {},
): Promise<T> {
  return cachedGetJson<T>(path, options);
}

function projectPrefix(projectId?: string): string {
  return projectId ? `/api/projects/${encodeURIComponent(projectId)}` : "/api";
}

export function invalidateProjectReadCache(projectId: string): void {
  clearGetCache(projectPrefix(projectId));
}

export interface KanbanModelCatalog {
  backend: string;
  models: Array<{ model: string; label: string; default: boolean; default_effort: string; efforts: string[] }>;
  session_defaults?: { model: string | null; effort: string | null; source: "provider_config" | "provider_session" | "session_baseline" | "runtime_profile" | "unknown" };
}

export class KanbanModelCatalogError extends Error {
  constructor(readonly status: number, readonly reason?: string, readonly lastSuccess?: string) {
    super(reason || `Model catalog unavailable (${status})`);
  }
}

export async function getKanbanModelCatalog(
  projectId: string,
  threadId: string,
  taskId: string,
  signal?: AbortSignal,
  backend = "codex-headless",
  surface = "kanban",
  client?: string,
): Promise<KanbanModelCatalog> {
  const query = new URLSearchParams({ thread_key: threadId, task_id: taskId, backend, surface });
  if (client) query.set("client", client);
  const response = await fetch(`${projectPrefix(projectId)}/webchat/model-catalog?${query}`, {
    headers: webActionAuthHeaders(), signal, cache: "no-store",
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new KanbanModelCatalogError(response.status, detail.error || detail.status, detail.last_success);
  }
  const data = await response.json() as KanbanModelCatalog;
  if (!Array.isArray(data?.models) || data.models.some(item =>
    !item || typeof item.model !== "string" || !Array.isArray(item.efforts)
    || item.efforts.some(effort => typeof effort !== "string"))) {
    throw new KanbanModelCatalogError(502);
  }
  return data;
}

export async function uploadChannelAttachment(projectId: string, channelId: string, threadId: string, file: File): Promise<Record<string, unknown>> {
  const query = new URLSearchParams({ name: file.name, thread_id: threadId });
  const response = await fetch(`${projectPrefix(projectId)}/channels/${encodeURIComponent(channelId)}/attachments?${query}`, {
    method: "POST", headers: { ...webActionAuthHeaders(), "Content-Type": file.type || "application/octet-stream" }, body: file,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(String(result.detail || result.reason || "附件上传失败，请重新选择文件"));
  return result.attachment;
}

export function getWorkspaceProjects(): Promise<WorkspaceProjectsPage> {
  return requestJson<WorkspaceProjectsPage>("/api/workspace/projects");
}

export async function getOnboarding(): Promise<OnboardingStatus> {
  // Gate check must reflect current server state — never the GET cache
  // (a stale completed/skipped read would wrongly show or hide the wizard).
  const response = await fetch("/api/workspace/onboarding", {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!response.ok) throw new Error(`onboarding fetch failed: ${response.status}`);
  return response.json();
}

export interface BootstrapInspect {
  schema_version: string;
  root: string;
  confidence: string;
  stack: string;
  layout: string;
  recommended_flow: string;
  has_config?: boolean;
  candidates: Array<{
    kind: "setup" | "gate" | "doc_fact" | "flow";
    label: string;
    note: string;
    value?: string;
    values?: string[];
    facts?: Record<string, string>;
  }>;
  error?: string;
}

export async function inspectBootstrap(root: string, backend = "claude"): Promise<BootstrapInspect> {
  const response = await fetch(`/api/workspace/bootstrap/inspect?root=${encodeURIComponent(root)}&backend=${encodeURIComponent(backend)}`, {
    headers: { Accept: "application/json", ...webActionAuthHeaders() },
  });
  const data = (await response.json()) as BootstrapInspect & { reason?: string };
  if (!response.ok) throw new Error(data.reason || `inspect failed: ${response.status}`);
  return data;
}

export async function updateOnboarding(payload: {
  action: "step" | "complete" | "skip" | "reset";
  step?: number;
  backend?: string;
  primary_backend?: string;
  verify_backend?: string;
  mixed_enabled?: boolean;
  notifications?: string;
}): Promise<Record<string, unknown>> {
  const response = await fetch("/api/workspace/onboarding", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok) {
    throw new Error(String(data.reason || `onboarding update failed: ${response.status}`));
  }
  return data;
}

export type ProjectAdmissionAction =
  | "open"
  | "register"
  | "initialize_state"
  | "initialize_project"
  | "blocked";

export interface ProjectAdmissionDiagnostic {
  severity: "STOP" | "WARN" | "INFO" | string;
  kind: string;
  message: string;
}

export interface WorkspaceProjectPathInspection {
  schema_version: "workspace.project-admission.v1";
  ok: boolean;
  status: "valid" | "missing" | "invalid";
  root: string;
  root_resolved: string;
  root_exists: boolean;
  config_path: string;
  has_config: boolean;
  config_loadable: boolean;
  state_dir_resolved: string;
  state_dir_exists: boolean;
  state_ready: boolean;
  diagnostics: ProjectAdmissionDiagnostic[];
  project_profile: {
    schema: string;
    layout: string;
    confidence: string;
    languages: string[];
    surfaces: string[];
    gate_cmds: string[];
    units: Array<{
      root: string;
      language: string;
      frameworks: string[];
      surface: string;
      build_cmd: string;
      test_cmd: string;
      gate_cmds: string[];
      has_tests: boolean;
    }>;
  };
  admission: {
    action: ProjectAdmissionAction;
    label: string;
    reason: string;
    project_id: string;
  };
}

export async function validateWorkspaceProjectPath(
  root: string,
  workspace = "default",
): Promise<WorkspaceProjectPathInspection> {
  const response = await fetch("/api/workspace/projects/validate-path", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify({ root, workspace }),
  });
  const data = (await response.json()) as WorkspaceProjectPathInspection & {
    reason?: string;
  };
  if (!response.ok) {
    throw new Error(data.reason || `project inspection returned ${response.status}`);
  }
  return data;
}

export async function registerWorkspaceProject(payload: {
  root: string;
  workspace?: string;
}): Promise<Record<string, unknown>> {
  const response = await fetch("/api/workspace/projects/register", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `workspace register returned ${response.status}`));
  }
  if (response.ok && data.ok !== false) clearGetCache("/api/workspace/projects");
  return data;
}

export interface PresetInfo {
  name: string;
  description: string;
  roleCount: number;
  kind: string;
  backend: string;
}

export async function listPresets(): Promise<PresetInfo[]> {
  const response = await fetch("/api/presets", { headers: { Accept: "application/json" } });
  const data = (await response.json()) as { presets?: PresetInfo[] };
  return Array.isArray(data.presets) ? data.presets : [];
}

export async function recommendProfile(
  root: string,
  intent: string,
  options?: { stack?: string; surface?: string; scale?: string; backend?: string },
): Promise<Record<string, unknown>> {
  const params = new URLSearchParams({ path: root, intent });
  if (options?.stack) params.set("stack", options.stack);
  if (options?.surface) params.set("surface", options.surface);
  if (options?.scale) params.set("scale", options.scale);
  if (options?.backend) params.set("backend", options.backend);
  const response = await fetch(`/api/profile/recommend?${params.toString()}`, {
    headers: { Accept: "application/json" },
  });
  return (await response.json()) as Record<string, unknown>;
}

export async function initWorkspaceProject(payload: {
  create_only?: boolean;
  root: string;
  workspace?: string;
  preset?: string;
  kind?: "multi" | "issue" | "prd" | "refactor";
  name?: string;
  project_name?: string;
  source_ref?: string;
  source_root?: string;
  target_root?: string;
  backend?: string;
  verify_backend?: string;
  mixed_enabled?: boolean;
  lanes?: number;
  strictness?: string;
  parity_scope?: string | string[];
  state_dir?: string;
  force?: boolean;
  apply_profile?: boolean;
  stack?: string;
  surface?: string;
  scale?: string;
  scaffold?: boolean;
  intent?: string;
  description?: string;
  notes?: string;
}): Promise<Record<string, unknown>> {
  const response = await fetch("/api/workspace/projects/init", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `workspace init returned ${response.status}`));
  }
  if (response.ok && data.ok !== false) clearGetCache("/api/workspace/projects");
  return data;
}

export async function createWorkflowIntake(
  projectId: string,
  payload: {
    kind: string;
    objective?: string;
    source_root?: string;
    target_root?: string;
    backend?: string;
    lanes?: number;
    request_id?: string;
  },
): Promise<Record<string, unknown>> {
  const response = await fetch(`${projectPrefix(projectId)}/workflow-intake`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `workflow intake returned ${response.status}`));
  }
  return data;
}

export async function touchWorkspaceProject(projectId: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/workspace/projects/${encodeURIComponent(projectId)}/touch`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      ...webActionAuthHeaders(),
    },
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `workspace touch returned ${response.status}`));
  }
  return data;
}

export async function removeWorkspaceProject(projectId: string): Promise<Record<string, unknown>> {
  const response = await fetch(`/api/workspace/projects/${encodeURIComponent(projectId)}`, {
    method: "DELETE",
    headers: {
      Accept: "application/json",
      ...webActionAuthHeaders(),
    },
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `workspace remove returned ${response.status}`));
  }
  return data;
}

export interface ArchivedReport {
  run_id: string;
  automation_id: string;
  at: string;
  event_id: string;
  status: string;
  failure_reason?: string;
  outputs: { summary: string; window?: string }[];
}

export function getReportHistory(projectId: string, signal: AbortSignal) {
  return requestJson<{ project_id: string; runs: ArchivedReport[] }>(
    `${projectPrefix(projectId)}/schedules/report-history`,
    { signal, bypassCache: true },
  );
}

// Scoped trace roll-up: the Event Traces page fetches this (fast read-model
// slim) instead of pulling the full snapshot, which replays the whole log.
export function getProjectTraces(
  projectId?: string,
  params: { limit?: number; cursor?: string; task?: string; role?: string; query?: string; category?: string } = {},
): Promise<TraceIndexPage> {
  const search = new URLSearchParams({
    contract: "v2",
    limit: String(params.limit ?? 50),
  });
  if (params.cursor) search.set("cursor", params.cursor);
  if (params.task) search.set("task_id", params.task);
  if (params.role) search.set("actor", params.role);
  if (params.query) search.set("q", params.query);
  if (params.category) search.set("category", params.category);
  return requestJson<TraceIndexPage>(`${projectPrefix(projectId)}/traces?${search.toString()}`, { bypassCache: !params.cursor });
}

export function getRunContractProjection(projectId?: string): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(`${projectPrefix(projectId)}/run-contract`);
}

export function getFailureCandidatesProjection(projectId?: string): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(`${projectPrefix(projectId)}/failure-candidates`);
}

export function getRealE2eMatrixProjection(projectId?: string): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(`${projectPrefix(projectId)}/real-e2e-matrix`);
}

export function getSnapshot(projectId?: string): Promise<Snapshot> {
  return requestJson<Snapshot>(`${projectPrefix(projectId)}/snapshot`);
}

export function getObservabilitySnapshot(projectId?: string): Promise<Snapshot> {
  return requestJson<Snapshot>(`${projectPrefix(projectId)}/snapshot/observability`);
}

export function getProjectCost(projectId?: string): Promise<CostSummary> {
  return requestJson<CostSummary>(`${projectPrefix(projectId)}/cost`);
}

export interface ProjectHealthSummary {
  schema_version: string;
  runtime_state: string;
  live: boolean;
  seq: number;
  last_event_age_s: number | null;
  task_counts: Record<string, number>;
  active: number;
  queued: number;
  blocked: number;
  projection: { state?: string; lag?: number | null; tail_behind?: boolean };
}

export function getProjectHealth(projectId?: string): Promise<ProjectHealthSummary> {
  return requestJson<ProjectHealthSummary>(`${projectPrefix(projectId)}/health/summary`);
}

export function getSnapshotLight(projectId?: string): Promise<Snapshot> {
  return requestJson<Snapshot>(`${projectPrefix(projectId)}/snapshot/light`);
}

export function getBoardSnapshot(projectId?: string): Promise<Snapshot> {
  return requestJson<Snapshot>(`${projectPrefix(projectId)}/snapshot/board`);
}

export interface BoardTaskBootstrap extends Pick<Snapshot, "tasks" | "archive_tasks"> {
  project_id: string;
  source: "TaskStore";
  derived_state: "pending";
}

export function getBoardTasks(projectId: string, signal?: AbortSignal): Promise<BoardTaskBootstrap> {
  return requestJson<BoardTaskBootstrap>(`${projectPrefix(projectId)}/board-tasks`, { signal });
}

export function getWorkSummary(projectId: string, signal: AbortSignal) {
  return requestJson<BoardTaskBootstrap & Pick<Snapshot, "features">>(
    `${projectPrefix(projectId)}/board-tasks?work_items=true`, { signal },
  );
}

export interface BoardCards extends Pick<Snapshot, "tasks" | "archive_tasks"> {
  project_id: string;
  source: "projection";
  read_projection: { state: string; source_cursor?: { source_seq?: number } };
}

export function getBoardCards(projectId: string, signal?: AbortSignal): Promise<BoardCards> {
  return requestJson<BoardCards>(`${projectPrefix(projectId)}/board-cards`, { signal });
}

export function getProjectDeliveries(
  projectId: string,
  params: {
    scope?: "active" | "archived" | "all";
    view?: "list" | "table" | "board" | "needs_you";
    detail?: "delivery" | "execution";
    iteration?: string;
    work_type?: string;
    source_key?: string;
    receipt_stale?: boolean;
    swimlane?: "none" | "work_type" | "iteration";
    cursor?: string;
    limit?: number;
    board_soft_cap?: number;
  } = {},
  signal?: AbortSignal,
): Promise<import("./types").DeliveryPageResponse> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") qs.set(k, String(v));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<import("./types").DeliveryPageResponse>(`${projectPrefix(projectId)}/deliveries${suffix}`, { signal });
}

export function getDeliveryFeatures(projectId?: string): Promise<DeliveryFeaturesPage> {
  return requestJson<DeliveryFeaturesPage>(`${projectPrefix(projectId)}/delivery-features`);
}

// delivery-trace.v2 — read-only, view-scoped Delivery projection.
export function getDeliveryTrace(
  featureId: string,
  projectId?: string,
  sinceEventId?: string,
  options: {
    bypassCache?: boolean;
    goalId?: string;
    signal?: AbortSignal;
    view?: "overview" | "runs" | "graph" | "work";
  } = {},
): Promise<DeliveryTrace> {
  const { goalId, view, ...requestOptions } = options;
  const params = new URLSearchParams({ contract: "v2" });
  if (view) params.set("view", view);
  if (goalId) params.set("goal_id", goalId);
  if (sinceEventId) params.set("since_event_id", sinceEventId);
  const suffix = `?${params.toString()}`;
  return requestJson<DeliveryTrace>(
    `${projectPrefix(projectId)}/delivery-traces/${encodeURIComponent(featureId)}${suffix}`,
    requestOptions,
  ).then((data) => ({
    ...data,
    trace_id: data.trace_id ?? "",
    synthetic: data.synthetic ?? false,
    diagnostics: data.diagnostics ?? [],
    drift_report: data.drift_report ?? data.drift ?? { status: "unknown", summary: {}, items: [] },
    execution_graph: data.execution_graph ?? {
      task_count: data.task_map?.task_count ?? 0,
      done_count: 0,
      in_progress_count: 0,
      blocked_count: 0,
      waiting_count: data.task_map?.task_count ?? 0,
      nodes: [],
      edges: [],
      waves: [],
    },
  }));
}

export function getLoops(projectId?: string): Promise<LoopProjection> {
  return requestJson<LoopProjection>(`${projectPrefix(projectId)}/loops`);
}

export function getLoopView(
  projectId?: string,
  options: { signal?: AbortSignal } = {},
): Promise<LoopViewProjection> {
  return requestJson<LoopViewProjection>(`${projectPrefix(projectId)}/loop-view`, options);
}

export function getMeasureLoops(
  projectId?: string,
  featureId?: string,
  lens?: string,
): Promise<MeasureLoopProjection> {
  const params = new URLSearchParams();
  if (featureId) params.set("feature_id", featureId);
  if (lens) params.set("lens", lens);
  const suffix = params.toString() ? `?${params.toString()}` : "";
  return requestJson<MeasureLoopProjection>(`${projectPrefix(projectId)}/measure/loops${suffix}`);
}

export async function postLoopAction(
  loopId: string,
  payload: {
    candidate_id: string;
    suggested_action?: string;
    idempotency_key?: string;
  },
  projectId?: string,
): Promise<LoopActionResponse> {
  const response = await fetch(
    `${projectPrefix(projectId)}/loops/${encodeURIComponent(loopId)}/actions`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
        ...(payload.idempotency_key ? { "X-Idempotency-Key": payload.idempotency_key } : {}),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as LoopActionResponse;
  if (!response.ok) {
    throw new Error(String(data.reason || data.status || `loop action returned ${response.status}`));
  }
  return data;
}

export async function postLoopLearningPromotion(
  loopId: string,
  learningId: string,
  payload: {
    target?: string;
    idempotency_key?: string;
  },
  projectId?: string,
): Promise<LoopLearningPromotionResponse> {
  const response = await fetch(
    `${projectPrefix(projectId)}/loops/${encodeURIComponent(loopId)}/learning/${encodeURIComponent(learningId)}/promotions`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
        ...(payload.idempotency_key ? { "X-Idempotency-Key": payload.idempotency_key } : {}),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as LoopLearningPromotionResponse;
  if (!response.ok) {
    throw new Error(String(data.reason || data.status || `loop learning promotion returned ${response.status}`));
  }
  return data;
}

// causation-chain.v1 — walk an event's causation links back to the source
// (used by Run Graph ⛓ causal replay; read-only).
export function getDeliveryCausationChain(
  featureId: string,
  eventId: string,
  projectId?: string,
): Promise<CausationChain> {
  return requestJson<CausationChain>(
    `${projectPrefix(projectId)}/delivery-traces/${encodeURIComponent(featureId)}/causation/${encodeURIComponent(eventId)}`,
  );
}

// doc 82 §8.2/§9 — diagnostics log rows (project-scoped, read-only)
export function getDiagnosticsLogs(
  projectId?: string,
  params?: { limit?: number; level?: string; taskId?: string; role?: string; traceId?: string },
): Promise<DiagnosticsLogsPage> {
  const search = new URLSearchParams();
  if (params?.limit) search.set("limit", String(params.limit));
  if (params?.level) search.set("level", params.level);
  if (params?.taskId) search.set("task_id", params.taskId);
  if (params?.role) search.set("role", params.role);
  if (params?.traceId) search.set("trace_id", params.traceId);
  const suffix = search.toString() ? `?${search.toString()}` : "";
  return requestJson<DiagnosticsLogsPage>(
    `/api/projects/${encodeURIComponent(projectId || "default")}/diagnostics/logs${suffix}`,
  );
}

export function getOperationsObservability(projectId?: string): Promise<OperationsObservability> {
  return requestJson<OperationsObservability>(
    `/api/projects/${encodeURIComponent(projectId || "default")}/observability/operations`,
  );
}

// overview-pulse.v1 — RUN PULSE / TASK FLOW bands (project-scoped, read-only)
export function fetchOverviewPulse(projectId: string): Promise<OverviewPulse> {
  return requestJson<OverviewPulse>(
    `/api/projects/${encodeURIComponent(projectId || "default")}/overview-pulse`,
  );
}

export function getRecentEvents(limit = 60, projectId?: string): Promise<RecentEvent[]> {
  return getRecentEventsPage(limit, projectId).then((page) => page.items);
}

export function getRecentEventsPage(
  limit = 60,
  projectId?: string,
  requireFresh = false,
): Promise<EventsPage> {
  if (projectId) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (requireFresh) params.set("require_fresh", "true");
    return requestJson<EventsPage>(
      `${projectPrefix(projectId)}/events?${params.toString()}`,
      { bypassCache: requireFresh },
    );
  }
  return requestJson<RecentEvent[]>(`/api/views/recent?limit=${limit}`).then((items) => ({
    items,
    next_cursor: null,
    current_seq: items.reduce((maxSeq, event) => Math.max(maxSeq, Number(event.seq || 0)), 0),
    limit,
  }));
}

export function getTaskDetail(taskId: string, projectId?: string, signal?: AbortSignal): Promise<TaskDetail> {
  return requestJson<TaskDetail>(`${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}`, { signal });
}

export function getTaskReadingRecord(taskId: string, projectId: string, signal: AbortSignal): Promise<Task> {
  return requestJson<Task>(`${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/record`, { signal });
}

export function getTaskTimeline(taskId: string, projectId?: string, signal?: AbortSignal): Promise<TaskTimeline> {
  const params = new URLSearchParams({ limit: "200" });
  return requestJson<TaskTimeline>(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/timeline?${params.toString()}`,
    { signal },
  );
}

export function getTaskDiff(taskId: string, projectId?: string, signal?: AbortSignal): Promise<TaskDiff> {
  return requestJson<TaskDiff>(`${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/diff`, { signal });
}

export function getEventsPage(
  params: URLSearchParams,
  projectId?: string,
  requireFresh = false,
): Promise<EventsPage> {
  const query = new URLSearchParams(params);
  if (requireFresh) query.set("require_fresh", "true");
  return requestJson<EventsPage>(
    `${projectPrefix(projectId)}/events?${query.toString()}`,
    { bypassCache: requireFresh },
  );
}

export interface PendingKanbanProposal {
  proposal_event_id: string;
  proposal_event_ids?: string[];
  proposal_id: string;
  proposal_digest: string;
  revision: number;
  expires_at?: string;
  source?: string;
  ts: string;
  action: string;
  requested_action: string;
  reason: string;
  valid: boolean;
  validation_error: string;
  title: string;
  payload: Record<string, unknown>;
  turn_id: string;
  conversation_id: string;
  thread_key: string;
}

export interface KanbanCapabilities {
  project_id: string;
  allowed: string[];
  agent_surface: Pick<NonNullable<RuntimeSummary["agent_surface"]>,
    "configured_backend" | "model_clients" | "backends" | "permission_profile" | "allowed_actions">;
}

export async function getKanbanCapabilities(projectId: string, signal: AbortSignal): Promise<KanbanCapabilities> {
  const data = await requestJson<KanbanCapabilities>(
    `${projectPrefix(projectId)}/kanban-agent/capabilities`, { signal },
  );
  if (data?.project_id !== projectId || !Array.isArray(data.allowed)
    || !data.allowed.every(action => typeof action === "string") || !Array.isArray(data.agent_surface?.backends)) {
    throw new Error("Invalid project chat capabilities");
  }
  return data;
}

export function getKanbanPendingProposals(
  projectId?: string,
): Promise<{ items: PendingKanbanProposal[] }> {
  // Approval entries are a safety boundary. A short GET cache can otherwise
  // hide a proposal immediately after a Plan answer and leave the operator
  // with no way to approve or reject it in the current session.
  return requestJson<{ items: PendingKanbanProposal[] }>(
    `${projectPrefix(projectId)}/kanban-agent/pending-proposals`,
    { bypassCache: true },
  );
}

export function getAgentSessionHistory(
  projectId: string,
  params: {
    surface?: string;
    threadId: string;
    conversationId?: string;
    backend?: string;
    taskId?: string;
    beforeSeq?: number | null;
    limit?: number;
    requireFresh?: boolean;
  },
): Promise<AgentSessionHistoryPage> {
  const search = new URLSearchParams({
    surface: params.surface ?? "kanban_agent",
    thread_id: params.threadId,
    limit: String(params.limit ?? 160),
  });
  if (params.conversationId) search.set("conversation_id", params.conversationId);
  if (params.backend) search.set("backend", params.backend);
  if (params.taskId) search.set("task_id", params.taskId);
  if (params.beforeSeq) search.set("before_seq", String(params.beforeSeq));
  if (params.requireFresh) search.set("require_fresh", "true");
  return requestJson<AgentSessionHistoryPage>(
    `${projectPrefix(projectId)}/agent-session/history?${search.toString()}`,
    { bypassCache: Boolean(params.requireFresh) },
  );
}

export function getAgentSessionRawOutput(
  projectId: string | undefined,
  rawRef: string,
  params: { offset?: number; limit?: number } = {},
): Promise<AgentSessionRawOutput> {
  const search = new URLSearchParams({ ref: rawRef });
  if (params.offset) search.set("offset", String(params.offset));
  if (params.limit) search.set("limit", String(params.limit));
  return requestJson<AgentSessionRawOutput>(
    `${projectPrefix(projectId || "default")}/agent-session/raw-output?${search.toString()}`,
  );
}

export class WebChatMutationError extends Error {
  constructor(message: string, readonly status: number, readonly kind?: string) {
    super(message);
  }
}

async function webChatMutation<T>(
  projectId: string,
  path: string,
  payload?: Record<string, unknown>,
  method: "POST" | "DELETE" = "POST",
  receipt?: TrackedRequest,
): Promise<T> {
  const response = await receiptFetch(`${projectPrefix(projectId)}/webchat${path}`, {
    method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  }, receipt);
  const data = await response.json() as T & { detail?: string; reason?: string };
  if (!response.ok) {
    throw new WebChatMutationError(String(data.detail || data.reason || `WebChat request failed: ${response.status}`), response.status);
  }
  clearGetCache(`${projectPrefix(projectId)}/webchat`);
  return data;
}

export function getWebChatRuntime(
  projectId: string,
  params: { conversationId: string; threadId: string; surface?: string; checkoutId?: string; includeContextDividers?: boolean },
): Promise<WebChatRuntime> {
  const search = new URLSearchParams({
    conversation_id: params.conversationId,
    thread_id: params.threadId,
    surface: params.surface ?? "kanban_agent",
  });
  if (params.includeContextDividers) search.set("include_context_dividers", "true");
  if (params.checkoutId) search.set("checkout_id", params.checkoutId);
  return requestJson<WebChatRuntime>(
    `${projectPrefix(projectId)}/webchat/runtime?${search.toString()}`,
    { bypassCache: true },
  );
}

export function enqueueWebChatMessage(
  projectId: string,
  payload: Record<string, unknown>,
  receiptThread?: string,
): Promise<{ ok: boolean; created: boolean; item: WebChatRuntime["queue"][number] }> {
  return webChatMutation(projectId, "/queue", payload, "POST",
    receiptThread ? { project: projectId, thread: receiptThread, kind: "queue" } : undefined);
}

export function cancelWebChatQueue(projectId: string, queueId: string): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/queue/${encodeURIComponent(queueId)}`, undefined, "DELETE");
}

export function controlWebChatTurn(
  projectId: string,
  turnId: string,
  payload: Record<string, unknown>,
  receiptThread?: string,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/turns/${encodeURIComponent(turnId)}/control`, payload, "POST",
    receiptThread ? { project: projectId, thread: receiptThread, kind: "steer" } : undefined);
}

export function answerWebChatInteraction(
  projectId: string,
  interactionId: string,
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/interactions/${encodeURIComponent(interactionId)}/answer`, payload);
}

export function searchWebChatMessages(
  projectId: string,
  query: string,
  conversationId: string,
  threadId = "",
): Promise<{ items: WebChatSearchResult[] }> {
  const search = new URLSearchParams({ q: query, conversation_id: conversationId });
  if (threadId) search.set("thread_id", threadId);
  return requestJson(`${projectPrefix(projectId)}/webchat/conversations/search?${search.toString()}`, { bypassCache: true });
}

export function getWebChatMessages(
  projectId: string,
  conversationId: string,
  threadId: string,
): Promise<{ items: Array<WebChatSearchResult & { content: string }> }> {
  return requestJson(
    `${projectPrefix(projectId)}/webchat/conversations/${encodeURIComponent(conversationId)}`
      + `/threads/${encodeURIComponent(threadId)}/messages?limit=500`,
    { bypassCache: true },
  );
}

export function correctWebChatMessage(
  projectId: string,
  messageId: string,
  content: string,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/messages/${encodeURIComponent(messageId)}/correct`, { content });
}

export function forkWebChatMessage(
  projectId: string,
  messageId: string,
  title: string,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/messages/${encodeURIComponent(messageId)}/fork`, { title });
}

export function compactWebChatThread(
  projectId: string,
  conversationId: string,
  threadId: string,
  summary: string,
  coveredMessageIds: string[],
): Promise<Record<string, unknown>> {
  return webChatMutation(
    projectId,
    `/conversations/${encodeURIComponent(conversationId)}/threads/${encodeURIComponent(threadId)}/compact`,
    { summary, covered_message_ids: coveredMessageIds },
  );
}

export function webChatExportUrl(
  projectId: string,
  conversationId: string,
  threadId: string,
  format: "markdown" | "json" | "txt" = "markdown",
): string {
  return `${projectPrefix(projectId)}/webchat/conversations/${encodeURIComponent(conversationId)}`
    + `/threads/${encodeURIComponent(threadId)}/export?format=${format}`;
}

export function uploadWebChatArtifact(
  projectId: string,
  payload: Record<string, unknown>,
): Promise<{ ok: boolean; created: boolean; artifact: WebChatArtifact }> {
  return webChatMutation(projectId, "/artifacts", payload);
}

export function getWebChatArtifact(
  projectId: string,
  versionId: string,
): Promise<{ artifact: WebChatArtifact; preview: string; preview_truncated: boolean }> {
  return requestJson(
    `${projectPrefix(projectId)}/webchat/artifacts/${encodeURIComponent(versionId)}`,
    { bypassCache: true },
  );
}

export function webChatArtifactContentUrl(projectId: string, versionId: string): string {
  return `${projectPrefix(projectId)}/webchat/artifacts/${encodeURIComponent(versionId)}/content`;
}

export function compareWebChatArtifacts(
  projectId: string,
  leftVersionId: string,
  rightVersionId: string,
): Promise<{ diff: string }> {
  return requestJson(
    `${projectPrefix(projectId)}/webchat/artifacts/compare/`
      + `${encodeURIComponent(leftVersionId)}/${encodeURIComponent(rightVersionId)}`,
    { bypassCache: true },
  );
}

export function publishWebChatArtifact(
  projectId: string,
  versionId: string,
  digest: string,
): Promise<{ ok: boolean; artifact: WebChatArtifact }> {
  return webChatMutation(projectId, `/artifacts/${encodeURIComponent(versionId)}/publish`, {
    digest,
    principal: "kanban-agent",
  });
}

export function adoptWebChatArtifact(
  projectId: string,
  versionId: string,
  digest: string,
  target: Record<string, unknown>,
): Promise<{ ok: boolean; artifact: WebChatArtifact; controlled: boolean }> {
  return webChatMutation(projectId, `/artifacts/${encodeURIComponent(versionId)}/adopt`, { digest, target });
}

export function getWebChatTaskAdoptionTarget(
  projectId: string,
  taskId: string,
): Promise<Record<string, unknown>> {
  return requestJson(
    `${projectPrefix(projectId)}/webchat/adoption-targets/tasks/${encodeURIComponent(taskId)}`,
    { bypassCache: true },
  );
}

export function getWebChatChildActivities(
  projectId: string,
  parentTurnId = "",
): Promise<{ items: WebChatChildActivity[] }> {
  const search = new URLSearchParams();
  if (parentTurnId) search.set("parent_turn_id", parentTurnId);
  return requestJson(
    `${projectPrefix(projectId)}/webchat/child-activities${search.size ? `?${search.toString()}` : ""}`,
    { bypassCache: true },
  );
}

export function getAgentProfileCatalog(projectId: string): Promise<AgentProfileCatalog> {
  return requestJson(`${projectPrefix(projectId)}/webchat/profiles/catalog`, { bypassCache: true });
}

export function proposeAgentProfile(
  projectId: string,
  profileId: string,
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/profiles/${encodeURIComponent(profileId)}/proposals`, payload);
}

export function applyAgentProfile(
  projectId: string,
  proposalId: string,
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return webChatMutation(projectId, `/profiles/proposals/${encodeURIComponent(proposalId)}/apply`, payload);
}

export function getTraceDetail(
  traceId: string,
  projectId?: string,
  params: { limit?: number; cursor?: string; eventId?: string } = {},
): Promise<TraceDetail> {
  const search = new URLSearchParams({
    contract: "v2",
    limit: String(params.limit ?? 80),
  });
  if (params.cursor) search.set("cursor", params.cursor);
  if (params.eventId) search.set("focus_event_id", params.eventId);
  return requestJson<TraceDetail>(
    `${projectPrefix(projectId)}/traces/${encodeURIComponent(traceId)}?${search.toString()}`,
    { bypassCache: !params.cursor },
  );
}

export function getTraceSpans(
  traceId: string,
  projectId?: string,
  params: { limit?: number; cursor?: string; spanId?: string; eventId?: string; taskId?: string } = {},
): Promise<TraceSpanPage> {
  const search = new URLSearchParams({
    contract: "v1",
    limit: String(params.limit ?? 100),
  });
  if (params.cursor) search.set("cursor", params.cursor);
  if (params.spanId) search.set("focus_span_id", params.spanId);
  if (params.eventId && params.taskId) {
    search.set("focus_event_id", params.eventId);
    search.set("focus_task_id", params.taskId);
  }
  return requestJson<TraceSpanPage>(
    `${projectPrefix(projectId)}/traces/${encodeURIComponent(traceId)}/spans?${search.toString()}`,
    { bypassCache: !params.cursor },
  );
}

export function getTraceEventRaw(eventId: string, projectId?: string): Promise<TraceEventDetail> {
  return requestJson<TraceEventDetail>(
    `${projectPrefix(projectId)}/events/${encodeURIComponent(eventId)}`,
  );
}

export function getCandidateDetail(pddId: string, projectId?: string): Promise<CandidateDetail> {
  return requestJson<CandidateDetail>(`${projectPrefix(projectId)}/candidates/${encodeURIComponent(pddId)}`);
}

export function getFanoutDetail(fanoutId: string, projectId?: string): Promise<FanoutDetail> {
  return requestJson<FanoutDetail>(`${projectPrefix(projectId)}/fanouts/${encodeURIComponent(fanoutId)}`);
}

export function getRunDetail(runId: string, projectId?: string): Promise<RunDetail> {
  return requestJson<RunDetail>(`${projectPrefix(projectId)}/runs/${encodeURIComponent(runId)}`);
}

export function getRunDossier(runId: string, projectId?: string): Promise<GoalDossier> {
  return requestJson<GoalDossier>(
    `${projectPrefix(projectId)}/runs/${encodeURIComponent(runId)}/dossier`,
  );
}

export function getWorkdirs(projectId?: string): Promise<WorkdirSummary[]> {
  return requestJson<WorkdirSummary[]>(`${projectPrefix(projectId)}/workdirs`);
}

export function getIntegrationQueue(projectId?: string): Promise<IntegrationQueueProjection> {
  return requestJson<IntegrationQueueProjection>(`${projectPrefix(projectId)}/integration-queue`);
}

export function getTaskPipeline(projectId?: string): Promise<TaskPipelineProjection> {
  return requestJson<TaskPipelineProjection>(`${projectPrefix(projectId)}/task-pipeline`);
}

export function getRepairActions(projectId?: string): Promise<RepairActionProjection> {
  return requestJson<RepairActionProjection>(`${projectPrefix(projectId)}/repair-actions`);
}

export function getRuntimeResources(projectId?: string): Promise<RuntimeResourceProjection> {
  return requestJson<RuntimeResourceProjection>(`${projectPrefix(projectId)}/runtime/resources`);
}

export function getRoles(projectId?: string): Promise<RoleSummary[]> {
  return requestJson<RoleSummary[]>(`${projectPrefix(projectId)}/roles`);
}

export interface AgentMonitoring {
  execution_usage?: import("./types").MonitorUsage;
  project_id: string;
  source_seq: number;
  source_version: string;
  generated_at: string;
  status: "ready";
  read_projection?: { state: "ready" | "refreshing" | "error"; error?: string; generated_at_epoch?: number };
  agents: AgentSummary[];
  agent_live: Record<string, unknown>;
  agent_cockpit: Record<string, unknown>;
  cost: CostSummary;
  metrics_snapshot: MetricsSnapshotProjection;
  fleet_stats: FleetStats;
}

export function getAgentMonitoring(projectId: string, signal?: AbortSignal): Promise<AgentMonitoring> {
  return requestJson<AgentMonitoring>(`${projectPrefix(projectId)}/agent-monitoring`, { bypassCache: true, signal });
}

export function getAgents(projectId?: string, signal?: AbortSignal): Promise<AgentSummary[]> {
  return requestJson<AgentSummary[]>(`${projectPrefix(projectId)}/agents`, { signal });
}

export function getAgentCockpit(projectId?: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(`${projectPrefix(projectId)}/agent-cockpit`, { signal });
}

export function getAgentLive(projectId?: string, signal?: AbortSignal): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>(`${projectPrefix(projectId)}/agent-live`, { signal });
}

export function getRuntime(projectId?: string): Promise<RuntimeSummary> {
  return requestJson<RuntimeSummary>(`${projectPrefix(projectId)}/runtime`);
}

export function getChannels(projectId?: string, requireFresh = false): Promise<ChannelsPage> {
  const suffix = requireFresh ? "?require_fresh=true" : "";
  return requestJson<ChannelsPage>(
    `${projectPrefix(projectId)}/channels${suffix}`,
    { bypassCache: requireFresh },
  ).then((data) => ({
    ...data,
    channels: data.channels ?? [],
  }));
}

export function getChannelDetail(channelId: string, projectId?: string): Promise<ChannelDetail> {
  return requestJson<ChannelDetail>(`${projectPrefix(projectId)}/channels/${encodeURIComponent(channelId)}`);
}

export function getChannelConversation(
  channelId: string,
  projectId?: string,
  options: { before?: string; limit?: number; requireFresh?: boolean } = {},
): Promise<ChannelDetail> {
  const params = new URLSearchParams({ limit: String(options.limit ?? 50) });
  if (options.before) params.set("before", options.before);
  const path = `${projectPrefix(projectId)}/channels/${encodeURIComponent(channelId)}/conversation?${params.toString()}`;
  return requestJson<ChannelDetail>(path, { bypassCache: Boolean(options.requireFresh) });
}

export function searchChannelHistory(
  channelId: string,
  q: string,
  projectId?: string,
  options: { limit?: number; threadId?: string; memberId?: string; mention?: string } = {},
): Promise<ChannelHistorySearchResult> {
  const params = new URLSearchParams({
    q,
    limit: String(options.limit ?? 30),
  });
  if (options.threadId) params.set("thread_id", options.threadId);
  if (options.memberId) params.set("member_id", options.memberId);
  if (options.mention) params.set("mention", options.mention);
  return requestJson<ChannelHistorySearchResult>(
    `${projectPrefix(projectId)}/channels/${encodeURIComponent(channelId)}/history/search?${params.toString()}`,
  );
}

export async function postChannelMessage(
  channelId: string,
  payload: Record<string, unknown>,
  projectId?: string,
): Promise<ActionResponse> {
  if (projectId) {
    return postAction("channel-post-message", { ...payload, channel_id: channelId }, projectId);
  }
  const idempotencyKey = payload.idempotency_key
    ? String(payload.idempotency_key)
    : `web-channel-post-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const response = await fetch(`/api/channels/${encodeURIComponent(channelId)}/messages`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
      "X-Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as ActionResponse;
  if (!response.ok && response.status >= 500) {
    throw new Error(data.reason || `channel message returned ${response.status}`);
  }
  clearGetCache("/api");
  return data;
}

export function getWorkflowGraph(projectId?: string): Promise<WorkflowGraph> {
  return requestJson<WorkflowGraph>(`${projectPrefix(projectId)}/workflow/graph`);
}

export interface PrdAdmission {
  task_id: string;
  task_contract_digest: string;
  prior_terminal_event_id: string;
  request_id: string;
  prepared?: boolean;
  criteria_count: number;
  scope_count: number;
  max_acceptance_criteria?: number;
  max_scope_files?: number;
}

export function getPrdAdmission(projectId: string, taskId: string, signal: AbortSignal) {
  return requestJson<{ review: PrdAdmission | null }>(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/prd-admission`,
    { bypassCache: true, signal },
  );
}

export function getWorkflowTitles(projectId: string, signal: AbortSignal) {
  return requestJson<{ items: WorkflowRequestsPage["items"]; derived_state: string }>(
    `${projectPrefix(projectId)}/workflow-titles`, { signal },
  );
}

export function getWorkflowArchive(projectId: string, signal: AbortSignal) {
  return requestJson<Pick<Snapshot, "project" | "tasks" | "archive_tasks">>(
    `${projectPrefix(projectId)}/workflow-archive`, { signal },
  );
}

export function getWorkflowRequests(projectId?: string, signal?: AbortSignal, observations = false): Promise<WorkflowRequestsPage> {
  return requestJson<WorkflowRequestsPage>(
    `${projectPrefix(projectId)}/workflow-requests${observations ? "?observations=true" : ""}`,
    { signal },
  );
}

export function getWorkflowRequestDetail(
  requestId: string,
  projectId?: string,
    signal?: AbortSignal,
): Promise<WorkflowRequestDetail> {
  return requestJson<WorkflowRequestDetail>(
    `${projectPrefix(projectId)}/workflow-requests/${encodeURIComponent(requestId)}`,
    { signal },
  );
}

export async function clarifyWorkflowRequest(
  projectId: string,
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return mutateWorkflowRequest(projectId, "workflow-clarify", payload);
}

export async function prepareWorkflowProposal(
  projectId: string,
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return mutateWorkflowRequest(projectId, "workflow-submit", {
    ...payload,
    apply: false,
  });
}

export async function reviewWorkflowPreview(
  projectId: string, payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return mutateWorkflowRequest(projectId, "workflow-preview-review", payload);
}

export async function reviewPlanArtifact(
  projectId: string, payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return mutateWorkflowRequest(projectId, "plan-artifact-review", payload);
}

export interface DeliveryCheckpoint {
  phase?: string;
  owner?: string;
  run_id?: string;
  target_commit?: string;
  delivered_commit?: string;
  branch?: string;
  event_id?: string;
  delivery_event_id?: string;
  action?: "request_review" | "confirm_delivery" | "approve_delivery" | "reconcile_delivery";
  original_head?: string;
  final_tag?: string;
  tag_exists?: boolean;
  delivery_operation_id?: string;
  reason?: string;
  unavailable?: string;
  checks?: Record<string, { acceptance_id: string; statement: string }>;
  new_inputs?: {
    candidate_reports?: Array<{ ref: string }>;
    claim_set_correction?: { historical_digest: string; current_pin: { goal_claim_set_digest: string } };
  };
}

export function getDeliveryReview(projectId: string, runId: string, signal: AbortSignal) {
  return requestJson<DeliveryCheckpoint>(
    `${projectPrefix(projectId)}/workflow-delivery-review?run_id=${encodeURIComponent(runId)}`, { signal },
  );
}

export function applyDeliveryReview(projectId: string, payload: Record<string, unknown>) {
  return mutateWorkflowRequest(projectId, "workflow-delivery-review", payload);
}

async function mutateWorkflowRequest(
  projectId: string,
  action: "workflow-clarify" | "workflow-submit" | "workflow-preview-review" | "plan-artifact-review" | "workflow-delivery-review",
  payload: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  const response = await fetch(`${projectPrefix(projectId)}/${action}`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as Record<string, unknown>;
  if (!response.ok && response.status >= 500) {
    throw new Error(String(data.reason || `${action} returned ${response.status}`));
  }
  invalidateProjectReadCache(projectId);
  return data;
}

export async function getWebSession(): Promise<NonNullable<RuntimeSummary["web_session"]>> {
  const response = await fetch("/api/web-session", {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (response.status === 401) window.location.reload();
  if (!response.ok) throw new Error(`web session fetch returned ${response.status}`);
  return response.json();
}

export interface RegressionCase {
  case_id: string;
  source_task_id: string;
  feature_id?: string;
  assertions?: string[];
  command?: string;
}

export function getRegressionCases(
  projectId?: string,
  featureId?: string,
): Promise<{ cases: RegressionCase[] }> {
  const q = featureId ? `?feature_id=${encodeURIComponent(featureId)}` : "";
  return requestJson<{ cases: RegressionCase[] }>(
    `${projectPrefix(projectId)}/regression-cases${q}`,
  );
}

export async function unlockWebSession(passcode: string): Promise<{
  ok: boolean;
  status: string;
  reason?: string;
  session?: RuntimeSummary["web_session"];
}> {
  const response = await fetch("/api/web-session/unlock", {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ passcode }),
  });
  const data = (await response.json()) as {
    ok: boolean;
    status: string;
    reason?: string;
    session?: RuntimeSummary["web_session"];
  };
  if (!response.ok && response.status >= 500) {
    throw new Error(data.reason || `web session unlock returned ${response.status}`);
  }
  return data;
}

export async function lockWebSession(): Promise<{
  ok: boolean;
  status: string;
  session?: RuntimeSummary["web_session"];
}> {
  const response = await fetch("/api/web-session/lock", {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  return (await response.json()) as {
    ok: boolean;
    status: string;
    session?: RuntimeSummary["web_session"];
  };
}

export function getOperatorSession(projectId?: string): Promise<OperatorSession> {
  return requestJson<OperatorSession>(`${projectPrefix(projectId)}/operator/session`);
}

export function getOperatorOutput(cursor = 0, limit = 200, projectId?: string): Promise<OperatorOutputPage> {
  return requestJson<OperatorOutputPage>(
    `${projectPrefix(projectId)}/operator/output?cursor=${cursor}&limit=${limit}`,
  );
}

// Scoped to one project and credential revision. A denied private read must
// never suppress the public inbox or keep retrying on every focus and poll.
export class ChatReadAccess {
  // React keys may identify a read scope, but must never contain the credential.
  private static nextRevision = 0;
  readonly revision = ++ChatReadAccess.nextRevision;
  private denied = new Set<string>();
  private decisionObservers = new Set<(ids: Set<string> | null) => void>();

  // The rail already reads pending IDs on events, reconnect and its fallback poll.
  // Only notify mounted readers in the same project and credential scope.
  observeDecisionIds(observer: (ids: Set<string> | null) => void) {
    this.decisionObservers.add(observer);
    return () => { this.decisionObservers.delete(observer); };
  }

  publishDecisionIds(pending: { id: string }[]) {
    if (!this.decisionObservers.size || !this.allows("decision-links")) return;
    const ids = new Set(pending.map(row => row.id));
    for (const observe of this.decisionObservers) observe(ids);
  }

  constructor(readonly ready: boolean) {}

  allows(resource: string) {
    return this.ready && !this.denied.has(resource);
  }

  reject(resource: string, response: unknown) {
    if (response && typeof response === "object" && "status" in response
      && (response.status === 401 || response.status === 403)) {
      this.denied.add(resource);
      if (resource === "decision-links") for (const observe of this.decisionObservers) observe(null);
    }
  }
}

async function readDecisionLinks(prefix: string, access: ChatReadAccess, signal?: AbortSignal, headers?: Record<string, string>) {
  if (!access.allows("decision-links")) return null;
  return fetch(prefix + "/main-bot/decision-links", { signal, cache: "no-store", headers: { ...headers, ...webActionAuthHeaders() } })
    .then(response => {
      if (!signal?.aborted) access.reject("decision-links", response);
      return response.ok ? response.json() : null;
    }).catch(() => null);
}

export async function getInboxCount(projectId: string, signal: AbortSignal, access = new ChatReadAccess(true)): Promise<number> {
  const prefix = projectPrefix(projectId);
  const headers = { "X-ZF-View": "count", Accept: "application/json" };
  const [response, personal] = await Promise.all([
    fetch(prefix + "/operator/inbox", { signal, headers, cache: "no-store" }),
    readDecisionLinks(prefix, access, signal, headers),
  ]);
  if (!signal.aborted && Array.isArray(personal?.pending)) access.publishDecisionIds(personal.pending);
  if (!response.ok) throw new Error("Inbox count unavailable");
  const data = await response.json();
  const existing = new Set(data.ids ?? data.items?.map((row: { id: string }) => row.id));
  const extra = personal?.pending?.filter((row: { id: string }) => !existing.has(row.id)).length || 0;
  return (data.summary.action_required_pending ?? data.summary.pending) + (data.summary.workflow_waits ?? 0) + extra;
}

export async function getOperatorInbox(projectId?: string, signal?: AbortSignal, access = new ChatReadAccess(true)): Promise<OperatorInboxProjection> {
  const prefix = projectPrefix(projectId);
  const base = requestJson<OperatorInboxProjection>(prefix + "/operator/inbox", { signal, bypassCache: true });
  if (!projectId) return base;
  const links = readDecisionLinks(prefix, access, signal);
  const [inbox, personal] = await Promise.all([base, links]);
  if (!Array.isArray(personal?.pending)) return inbox;
  const existing = new Set(inbox.items.map(item=>item.id));
  const extra = personal.pending.filter((item: {id:string})=>!existing.has(item.id));
  const recent = (Array.isArray(personal.recent) ? personal.recent : []).filter((item: {id:string}) => !existing.has(item.id));
  const pending = [...inbox.pending, ...extra];
  const summary = { ...inbox.summary, total: inbox.summary.total + extra.length + recent.length,
    approvals: (inbox.summary.approvals || 0) + extra.filter((item: {kind: string}) => item.kind === "approval").length, pending: pending.length, action_required_pending: (inbox.summary.action_required_pending ?? inbox.pending.length) + extra.length };
  return { ...inbox, summary, pending, items: [...inbox.items, ...extra, ...recent] };
}

export function getPlanPreview(planId: string, projectId?: string, summary = false, signal?: AbortSignal): Promise<PlanPreview> {
  return requestJson<PlanPreview>(
    `${projectPrefix(projectId)}/plans/${encodeURIComponent(planId)}/preview${summary ? "/summary" : ""}`,
    { signal, bypassCache: true },
  );
}

export function getSkills(): Promise<SkillsSummary> {
  return requestJson<SkillsSummary>("/api/skills");
}

export function getDiagnostics(traceId: string): Promise<DiagnosticsDetail> {
  return requestJson<DiagnosticsDetail>(`/api/diagnostics/${encodeURIComponent(traceId)}`);
}

export function search(q: string, limit = 50, projectId?: string): Promise<SearchResult> {
  const params = new URLSearchParams({ q, limit: String(limit) });
  return requestJson<SearchResult>(`${projectPrefix(projectId)}/search?${params.toString()}`);
}

export async function postAction(
  action: string,
  payload: Record<string, unknown>,
  projectId?: string,
  receiptThread?: string,
): Promise<ActionResponse> {
  const idempotencyKey = payload.idempotency_key
    ? String(payload.idempotency_key)
    : `web-${action}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const body = projectId
    ? {
      project_id: projectId,
      idempotency_key: idempotencyKey,
      actor: "web",
      payload,
    }
    : payload;
  const kind = action === "chat-orchestrator" ? "send"
    : ["create-task", "workflow-request"].includes(action) ? "dispatch"
    : ["workflow-config-apply", "workflow-submit", "workflow-start", "task-workflow-start"].includes(action) ? "start" : undefined;
  const response = await receiptFetch(`${projectPrefix(projectId)}/actions/${encodeURIComponent(action)}`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
      "X-Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  }, receiptThread && projectId && kind ? { project: projectId, thread: receiptThread, kind } : undefined);
  const data = (await response.json()) as ActionResponse & { detail?: string; error_kind?: string };
  // Runtime launch can fail after the workflow submission has been persisted.
  if (action === "workflow-submit" && response.status === 503) clearGetCache(projectPrefix(projectId));
  if (receiptThread && kind && (!response.ok || data.status === "duplicate_pending" || data.status === "interrupted_by_server_restart")) {
    if (kind === "send" && data.error_kind) {
      throw new WebChatMutationError(data.detail || data.reason, response.status, data.error_kind);
    }
    const blocker = action === "workflow-request" && Array.isArray(data.blockers) ? data.blockers[0] : undefined;
    const guidance = typeof blocker === "string" ? blocker : [blocker?.message || blocker?.title, blocker?.fix_it]
      .filter(part => typeof part === "string" && part.trim()).join(" ");
    throw new Error(data.detail || data.reason || guidance || "Check the request in this chat before retrying.");
  }
  if (!response.ok && response.status >= 500 && action !== "chat-orchestrator") {
    throw new Error(data.reason || `${action} returned ${response.status}`);
  }
  clearGetCache(projectPrefix(projectId));
  return data;
}

export async function postOperatorInput(text: string, projectId?: string): Promise<OperatorInputResponse> {
  const response = await fetch(`${projectPrefix(projectId)}/operator/input`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify({ text }),
  });
  const data = (await response.json()) as OperatorInputResponse;
  if (!response.ok && response.status >= 500) {
    throw new Error(data.reason || `operator input returned ${response.status}`);
  }
  clearGetCache(projectPrefix(projectId));
  return data;
}

export async function startOperator(
  payload: Record<string, unknown>,
  projectId?: string,
): Promise<OperatorInputResponse> {
  const response = await fetch(`${projectPrefix(projectId)}/operator/start`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify(payload),
  });
  const data = (await response.json()) as OperatorInputResponse;
  if (!response.ok && response.status >= 500) {
    throw new Error(data.reason || `operator start returned ${response.status}`);
  }
  clearGetCache(projectPrefix(projectId));
  return data;
}

export async function stopOperator(reason = "web stop requested", projectId?: string): Promise<OperatorInputResponse> {
  const response = await fetch(`${projectPrefix(projectId)}/operator/stop`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...webActionAuthHeaders(),
    },
    body: JSON.stringify({ reason }),
  });
  const data = (await response.json()) as OperatorInputResponse;
  if (!response.ok && response.status >= 500) {
    throw new Error(data.reason || `operator stop returned ${response.status}`);
  }
  clearGetCache(projectPrefix(projectId));
  return data;
}

export async function listProjectNativeSessions(
  projectId: string,
  options: { provider?: string; taskId?: string; signal?: AbortSignal } = {},
): Promise<ProjectNativeSessionsResponse> {
  const qs = new URLSearchParams();
  if (options.provider) qs.set("provider", options.provider);
  if (options.taskId) qs.set("task_id", options.taskId);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<ProjectNativeSessionsResponse>(
    `${projectPrefix(projectId)}/native-sessions${query}`,
    { bypassCache: true, signal: options.signal },
  );
}

export async function adoptTaskNativeSession(
  projectId: string,
  taskId: string,
  payload: {
    provider: string;
    provider_session_id: string;
    cwd: string;
    stage?: string;
    workflow_run_id?: string;
    display_title?: string;
  },
): Promise<SessionMutationResponse> {
  const response = await fetch(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/adopt-session`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as SessionMutationResponse;
  if (response.ok) clearGetCache(projectPrefix(projectId));
  return data;
}

export async function listTakeoverLeases(
  projectId: string,
  options: { roleInstance?: string; signal?: AbortSignal } = {},
): Promise<TakeoverLeasesResponse> {
  const query = options.roleInstance
    ? `?role_instance=${encodeURIComponent(options.roleInstance)}`
    : "";
  return requestJson<TakeoverLeasesResponse>(
    `${projectPrefix(projectId)}/takeover-leases${query}`,
    { bypassCache: true, signal: options.signal },
  );
}

export async function requestRoleTakeover(
  projectId: string,
  roleInstance: string,
  payload: { owner?: string; reason?: string; task_id?: string } = {},
): Promise<SessionMutationResponse> {
  const response = await fetch(
    `${projectPrefix(projectId)}/roles/${encodeURIComponent(roleInstance)}/takeover`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as SessionMutationResponse;
  if (response.ok) clearGetCache(projectPrefix(projectId));
  return data;
}

export async function releaseRoleTakeover(
  projectId: string,
  roleInstance: string,
  payload: { expected_generation: number; task_id?: string },
): Promise<SessionMutationResponse> {
  const response = await fetch(
    `${projectPrefix(projectId)}/roles/${encodeURIComponent(roleInstance)}/takeover/release`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as SessionMutationResponse;
  if (response.ok) clearGetCache(projectPrefix(projectId));
  return data;
}

export async function getTaskResumePlan(
  projectId: string,
  taskId: string,
  options: { stage?: string; workflowRunId?: string; mode?: string; provider?: string; signal?: AbortSignal } = {},
): Promise<TargetedResumeResult> {
  const qs = new URLSearchParams();
  if (options.stage) qs.set("stage", options.stage);
  if (options.workflowRunId) qs.set("workflow_run_id", options.workflowRunId);
  if (options.mode) qs.set("mode", options.mode);
  if (options.provider) qs.set("provider", options.provider);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<TargetedResumeResult>(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/resume-plan${query}`,
    { bypassCache: true, signal: options.signal },
  );
}

export async function listProjectSessionCatalog(
  projectId: string,
  options: { scope?: "all" | "workflow" | "agent" | "terminal"; taskId?: string; activeOnly?: boolean; signal?: AbortSignal } = {},
): Promise<SessionCatalogResponse> {
  const qs = new URLSearchParams();
  if (options.scope) qs.set("scope", options.scope);
  if (options.taskId) qs.set("task_id", options.taskId);
  if (options.activeOnly) qs.set("active_only", "true");
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<SessionCatalogResponse>(
    `${projectPrefix(projectId)}/sessions/catalog${query}`,
    { bypassCache: true, signal: options.signal },
  );
}

export async function resumeTaskSession(
  projectId: string,
  taskId: string,
  payload: {
    stage?: string;
    workflow_run_id?: string;
    role_instance?: string;
    mode?: "auto" | "native" | "handoff";
    provider?: string;
    force_takeover?: boolean;
  } = {},
): Promise<TargetedResumeResult> {
  const response = await fetch(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/resume`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as TargetedResumeResult;
  if (response.ok) clearGetCache(projectPrefix(projectId));
  return data;
}

export interface TaskWorktreeFollowup {
  ok: boolean;
  task_id: string;
  has_worktree: boolean;
  worktree_path: string;
  target_branch: string;
  dirty_files: string[];
  ahead_commits: string[];
  has_changes: boolean;
  verification_command: string;
  integrated_commit?: string;
  error?: string;
  reason?: string;
}

export async function getTaskWorktreeFollowup(
  projectId: string,
  taskId: string,
  options: { signal?: AbortSignal } = {},
): Promise<TaskWorktreeFollowup> {
  return requestJson<TaskWorktreeFollowup>(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/worktree-followup`,
    { bypassCache: true, signal: options.signal },
  );
}

export async function reintegrateTaskWorktree(
  projectId: string,
  taskId: string,
  payload: { target_branch?: string; verification_command?: string; commit_message?: string } = {},
): Promise<TaskWorktreeFollowup> {
  const response = await fetch(
    `${projectPrefix(projectId)}/tasks/${encodeURIComponent(taskId)}/worktree-reintegrate`,
    {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        ...webActionAuthHeaders(),
      },
      body: JSON.stringify(payload),
    },
  );
  const data = (await response.json()) as TaskWorktreeFollowup;
  if (response.ok) clearGetCache(projectPrefix(projectId));
  return data;
}
