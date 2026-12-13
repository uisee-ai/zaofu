import type {
  HandoffSummaryProjection,
  NativeSessionCandidate,
  TargetedResumeResult,
  TaskStageSessionBinding,
} from "../../api/types";

export interface KernelFactsColumnModel {
  authoritative: true;
  workflowRunId: string;
  stage: string;
  state: string;
  ownerLabel: string;
  targetRef: string;
  admittedCount: number;
  missingEvidence: string[];
  unknownEffects: string[];
}

export interface AgentNotesColumnModel {
  authoritative: false;
  authorizesExecution: false;
  canOverrideVerdict: false;
  objective: string;
  blockers: string[];
  doNotRepeat: string[];
  nextRequiredAction: string;
  notes: string[];
}

export interface SplitHandoffColumnsModel {
  hasColumns: boolean;
  kernelFacts: KernelFactsColumnModel;
  agentNotes: AgentNotesColumnModel;
}

function cleanText(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function cleanStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    if (typeof item === "string") return item.trim();
    if (item && typeof item === "object") {
      const rec = item as Record<string, unknown>;
      return cleanText(rec.kind || rec.label || rec.reason || rec.id || rec.path || "");
    }
    return "";
  }).filter(Boolean);
}

export function extractHandoffColumns(
  summary?: HandoffSummaryProjection | null,
): SplitHandoffColumnsModel {
  const cols = summary?.handoff_columns;
  const facts = cols?.kernel_facts;
  const notes = cols?.agent_notes;
  const ownerRec = (facts?.owner ?? summary?.owner ?? {}) as Record<string, unknown>;
  const ownerLabel =
    cleanText(ownerRec.instance_id)
    || cleanText(ownerRec.role)
    || cleanText(ownerRec.actor)
    || "未分配";
  const kernelFacts: KernelFactsColumnModel = {
    authoritative: true,
    workflowRunId: cleanText(facts?.workflow_run_id || summary?.pipeline?.workflow_run_id),
    stage: cleanText(facts?.stage || summary?.pipeline?.pipeline_stage || summary?.current_stage),
    state: cleanText(facts?.state || summary?.current_state),
    ownerLabel,
    targetRef: cleanText(facts?.target_ref || summary?.pipeline?.target_ref),
    admittedCount: Array.isArray(facts?.admitted_results)
      ? facts.admitted_results.length
      : Array.isArray(summary?.completed) ? summary.completed.length : 0,
    missingEvidence: cleanStringList(facts?.missing_evidence ?? summary?.missing_evidence),
    unknownEffects: cleanStringList(facts?.unknown_effects),
  };

  // Agent semantic notes are strictly non-authoritative regardless of payload values.
  const agentNotes: AgentNotesColumnModel = {
    authoritative: false,
    authorizesExecution: false,
    canOverrideVerdict: false,
    objective: cleanText(notes?.objective ?? summary?.objective),
    blockers: cleanStringList(notes?.blockers ?? summary?.blockers),
    doNotRepeat: cleanStringList(notes?.do_not_repeat ?? summary?.do_not_repeat),
    nextRequiredAction: cleanText(notes?.next_required_action ?? summary?.next_required_action),
    notes: cleanStringList(notes?.notes),
  };

  const hasColumns = Boolean(
    cols
    || kernelFacts.targetRef
    || kernelFacts.admittedCount > 0
    || kernelFacts.missingEvidence.length > 0
    || kernelFacts.unknownEffects.length > 0
    || agentNotes.blockers.length > 0
    || agentNotes.doNotRepeat.length > 0
    || agentNotes.notes.length > 0,
  );

  return { hasColumns, kernelFacts, agentNotes };
}

export function formatResumeCommand(argv?: string[]): string {
  if (!Array.isArray(argv) || argv.length === 0) return "";
  return argv
    .map((part) => (/^[A-Za-z0-9_./:-]+$/.test(part) ? part : JSON.stringify(part)))
    .join(" ");
}

export function partitionProjectSessions(
  sessions: NativeSessionCandidate[],
  bindings: TaskStageSessionBinding[],
  taskId: string,
): {
  taskBindings: TaskStageSessionBinding[];
  adoptableManual: NativeSessionCandidate[];
  boundElsewhere: NativeSessionCandidate[];
} {
  const taskBindings = bindings.filter((b) => (b.task_id || "") === taskId);
  const taskBoundIds = new Set(taskBindings.map((b) => b.provider_session_id || "").filter(Boolean));
  const adoptableManual: NativeSessionCandidate[] = [];
  const boundElsewhere: NativeSessionCandidate[] = [];
  for (const session of sessions) {
    if (taskBoundIds.has(session.provider_session_id)) continue;
    if (session.binding_source === "discoverable_manual") {
      adoptableManual.push(session);
    } else {
      boundElsewhere.push(session);
    }
  }
  return { taskBindings, adoptableManual, boundElsewhere };
}

export function summarizeTargetedResume(result?: TargetedResumeResult | null): {
  modeBadge: string;
  tone: "ok" | "warn" | "info";
  command: string;
  fallbackLabel: string;
  permissionSummary: string;
} {
  if (!result || !result.ok) {
    return {
      modeBadge: "未恢复",
      tone: "warn",
      command: "",
      fallbackLabel: result?.error || result?.reason || "",
      permissionSummary: "",
    };
  }
  const isNative = result.resolved_mode === "native";
  const fallbackMap: Record<string, string> = {
    native_history_missing: "原生历史缺失，已自动降级为双栏交接单新开会话",
    provider_switched: "跨 Provider 切换，已自动生成双栏交接单新开会话",
    no_persisted_session: "尚无原生会话记录，已按双栏交接单新开会话",
    worktree_cwd_missing: "原任务 worktree 缺失，已退回项目目录并挂载交接单",
    explicit_handoff_requested: "按指定以双栏交接单新开会话",
  };
  const rawFallback = result.fallback_reason || "";
  return {
    modeBadge: isNative ? "原生续接" : "交接单新开",
    tone: isNative ? "ok" : "info",
    command: formatResumeCommand(result.resume_argv),
    fallbackLabel: rawFallback ? (fallbackMap[rawFallback] || rawFallback) : "",
    permissionSummary: (result.permission_flags ?? []).join(" ") || (result.permission_mode || ""),
  };
}
