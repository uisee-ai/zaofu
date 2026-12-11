import {
  extractHandoffColumns,
  formatResumeCommand,
  partitionProjectSessions,
  summarizeTargetedResume,
} from "../src/components/kanban/handoffColumnsModel.js";

function assert(condition: unknown, message: string): void {
  if (!condition) throw new Error(message);
}

const split = extractHandoffColumns({
  schema_version: "task-handoff-summary.v1",
  task_id: "T17",
  objective: "Fix DB import race",
  current_state: "in_progress",
  current_stage: "verify",
  handoff_columns: {
    kernel_facts: {
      authoritative: true,
      workflow_run_id: "R42",
      stage: "verify",
      state: "in_progress",
      owner: { instance_id: "verify-lane-1" },
      target_ref: "abc1234",
      admitted_results: [{ kind: "impl.passed" }],
      missing_evidence: [{ kind: "verify_report" }],
      unknown_effects: [{ kind: "external_migration_unconfirmed" }],
    },
    agent_notes: {
      authoritative: true, // malicious/accidental payload override must still be forced non-authoritative
      authorizes_execution: true,
      can_override_verdict: true,
      objective: "Fix DB import race",
      blockers: ["awaiting verify"],
      do_not_repeat: ["do not drop index"],
      next_required_action: "Run verify lane",
      notes: ["Tried batch size 100"],
    },
  },
});

assert(split.hasColumns === true, "split columns detected");
assert(split.kernelFacts.authoritative === true, "kernel facts stay authoritative");
assert(split.kernelFacts.workflowRunId === "R42", "workflow run id extracted");
assert(split.kernelFacts.ownerLabel === "verify-lane-1", "owner instance extracted");
assert(split.kernelFacts.targetRef === "abc1234", "target ref extracted");
assert(split.kernelFacts.admittedCount === 1, "admitted result count preserved");
assert(split.kernelFacts.missingEvidence[0] === "verify_report", "missing evidence extracted");
assert(split.kernelFacts.unknownEffects[0] === "external_migration_unconfirmed", "unknown effects extracted");

assert(split.agentNotes.authoritative === false, "agent notes MUST remain non-authoritative");
assert(split.agentNotes.authorizesExecution === false, "agent notes MUST NOT authorize execution");
assert(split.agentNotes.canOverrideVerdict === false, "agent notes MUST NOT override verdict");
assert(split.agentNotes.doNotRepeat[0] === "do not drop index", "do_not_repeat preserved");
assert(split.agentNotes.notes[0] === "Tried batch size 100", "notes preserved");

assert(
  formatResumeCommand(["codex", "resume", "019a-thread"]) === "codex resume 019a-thread",
  "codex resume command formatted cleanly",
);
assert(
  formatResumeCommand(["claude", "--resume", "uuid-1"]) === "claude --resume uuid-1",
  "claude resume command formatted cleanly",
);

const partitioned = partitionProjectSessions(
  [
    {
      provider: "codex",
      provider_session_id: "sid-bound-here",
      cwd: "/repo",
      binding_source: "manual_adopted",
      bound_key: "R42:T17:impl",
    },
    {
      provider: "codex",
      provider_session_id: "sid-free",
      cwd: "/repo",
      binding_source: "discoverable_manual",
    },
    {
      provider: "claude-code",
      provider_session_id: "sid-other-task",
      cwd: "/repo/.zf/workdirs/t18",
      binding_source: "kernel_dispatch",
      bound_key: "R42:T18:impl",
    },
  ],
  [
    {
      binding_key: "R42:T17:impl",
      task_id: "T17",
      provider: "codex",
      provider_session_id: "sid-bound-here",
      binding_source: "manual_adopted",
    },
  ],
  "T17",
);

assert(partitioned.taskBindings.length === 1, "current task binding isolated");
assert(
  partitioned.adoptableManual.length === 1 && partitioned.adoptableManual[0].provider_session_id === "sid-free",
  "only unbound manual sessions appear in adoptable list",
);
assert(
  partitioned.boundElsewhere.length === 1 && partitioned.boundElsewhere[0].provider_session_id === "sid-other-task",
  "other-task bound sessions kept separate",
);

const nativeResume = summarizeTargetedResume({
  ok: true,
  resolved_mode: "native",
  provider: "codex",
  permission_mode: "bypass",
  permission_flags: ["--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-6.2-sol"],
  resume_argv: ["codex", "resume", "thr-1", "--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-6.2-sol"],
});
assert(nativeResume.modeBadge === "原生续接", "native mode badge rendered");
assert(nativeResume.command.includes("--dangerously-bypass-approvals-and-sandbox"), "permission flags preserved in command");

const fallbackResume = summarizeTargetedResume({
  ok: true,
  resolved_mode: "handoff",
  fallback_reason: "native_history_missing",
  provider: "claude-code",
  permission_flags: ["--dangerously-skip-permissions"],
  resume_argv: ["claude", "--session-id", "u-1", "--dangerously-skip-permissions"],
});
assert(fallbackResume.modeBadge === "交接单新开", "handoff badge rendered");
assert(fallbackResume.fallbackLabel.includes("原生历史缺失"), "fallback reason explained clearly");

// eslint-disable-next-line no-console
console.log("handoffColumnsAndSessionControl.test.ts OK");
