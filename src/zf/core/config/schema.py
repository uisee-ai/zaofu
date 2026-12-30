"""ZfConfig — typed config schema for zf.yaml."""

from __future__ import annotations

from zf.core.config.browser import BrowserConfig
from zf.core.config.browser_recovery import BrowserRecoveryConfig, ReaderBrowserConfig
from zf.core.config.durable_mailbox import DurableMailboxConfig
from zf.core.config.host_verification import HostVerificationConfig
from zf.core.config.execution_preflight import ExecutionPreflightConfig
from zf.core.config.task_publication import TaskPublicationConfig

from dataclasses import dataclass, field, fields

from zf.core.config.controller import ControllerObservationConfig


@dataclass
class ProjectConfig:
    name: str = ""
    description: str = ""
    workspace: str = "."
    state_dir: str = ".zf"
    # project.scripts.setup:项目自声明的 worktree 就绪脚本,workdir 铸造
    # provision 后在 worktree 内执行。内容属项目语义(pnpm install /
    # uv sync ...),kernel 只负责执行、超时、幂等与失败上浮。
    setup_script: str = ""
    setup_steps: list[str] = field(default_factory=list)
    teardown_script: str = ""
    teardown_timeout_seconds: int = 60
    setup_inputs: list[str] = field(default_factory=list)
    setup_scope: str = "workspace"
    setup_trust_policy: str = "trust"  # trust | approve | local_only
    local_setup_script: str = ""
    python_setup_extras: list[str] = field(default_factory=lambda: ["dev"])
    terminal_providers: list[str] = field(default_factory=list)


@dataclass
class SessionConfig:
    tmux_session: str = "zf"
    # layout strategy. "pane_grid" collapses all roles into panes of a single
    # window for single-glance observability; "window_per_role" is the legacy
    # one-window-per-role behavior. Default is pane_grid (2026-07-09): configs
    # that omit tmux_layout used to fall back to the legacy multi-window layout
    # — a recurring "wrong tmux layout" trap. Still overridable per config /
    # profile (set tmux_layout: window_per_role to opt back into legacy).
    tmux_layout: str = "pane_grid"
    # Private server isolation mode: "private" runs an isolated per-project
    # tmux server via `-S <short_socket> -f /dev/null`; "legacy" uses the
    # host default tmux server (or TMUX_TMPDIR when set).
    tmux_socket_mode: str = "private"
    tmux_socket_path: str = ""


@dataclass
class LoopConfig:
    max_iterations: int = 20
    idle_exit_after: int = 3


@dataclass
class OrchestratorConfig:
    backend: str = "python"
    # P-Y1: empty == use backend CLI default (claude / codex etc).
    # Legacy "placeholder" still accepted by backend.py adapters for
    # backward compat with old yaml configs.
    model: str = ""
    loop: LoopConfig = field(default_factory=LoopConfig)
    # B9/B11 — stream-json transport reliability (Run 3 post-mortem)
    transport_timeout_s: float = 120.0      # per-call SDK timeout
    max_turns: int = 30                      # Claude CLI --max-turns; default cap is too low
    rate_limit_cooldown_s: float = 60.0      # cool-down after agent.api_blocked
    # Min seconds between Layer-2 wakes. A burst of trigger events within this
    # window coalesces into one leading wake + one trailing flush instead of N
    # back-to-back briefings (the orchestrator rebuilds full state from disk
    # each wake, so coalescing loses no decision context). 0 disables.
    wake_min_interval_s: float = 5.0


@dataclass
class WorkflowOrchestrationFlowPolicyConfig:
    """Checkpoint authority for one normalized workflow kind."""

    mode: str = "exception_advisor"
    checkpoints: list[str] = field(default_factory=list)
    checkpoint_policies: dict[str, str] = field(default_factory=dict)
    pilot_id: str = ""
    shadow_sample_percent: int = 100
    # None preserves legacy checkpoint policy; [] forbids autonomous execution.
    autonomous_actions: list[str] | None = None
    review_blocked_tasks: bool = False


@dataclass
class WorkflowOrchestrationConfig(WorkflowOrchestrationFlowPolicyConfig):
    """Agent-owned semantic control policy for Product Flow.

    Role presence and semantic authority are deliberately separate.  The
    root policy is the fallback; flow policies can narrow authority for a
    specific route without turning preparatory Research into Product Flow.
    """

    flow_policies: dict[str, WorkflowOrchestrationFlowPolicyConfig] = field(
        default_factory=dict,
    )
    # Optional semantic OA role binding. Empty preserves the 194
    # ``orchestrator`` role fallback; this does not activate authority.
    oa_profile: str = ""
    # Normal frontier ownership is an explicit migration contract. The
    # current default keeps the 194 Run Manager continuation path.
    normal_frontier_owner: str = "run_manager"
    max_plan_revisions: int = 2
    no_progress_limit: int = 2


@dataclass
class ConstraintsConfig:
    allowed_paths: list[str] = field(default_factory=list)
    blocked_paths: list[str] = field(default_factory=list)
    max_steps: int = 0


@dataclass
class ExecutionConfig:
    command: str = ""
    default_profile: str = "direct-v1"
    profile_allowlist: list[str] = field(
        default_factory=lambda: ["direct-v1"],
    )


@dataclass(frozen=True)
class ExecutionProfileLimitsConfig:
    max_children: int = 0
    max_depth: int = 0
    timeout_seconds: float = 0.0
    max_usage_samples: int = 0
    max_provider_turns: int = 0
    token_budget: int = 0
    non_cache_token_budget: int = 0
    cost_budget_usd: float = 0.0

    def __post_init__(self) -> None:
        if not 0 <= self.max_children <= 16:
            raise ValueError(
                "execution profile max_children must be between 0 and 16"
            )
        if not 0 <= self.max_depth <= 1:
            raise ValueError(
                "execution profile max_depth must be between 0 and 1"
            )
        if not 0 <= self.timeout_seconds <= 86_400:
            raise ValueError(
                "execution profile timeout_seconds must be between 0 and 86400"
            )
        if not 0 <= self.max_usage_samples <= 1_000:
            raise ValueError(
                "execution profile max_usage_samples must be between 0 and 1000"
            )
        if not 0 <= self.max_provider_turns <= 10_000:
            raise ValueError(
                "execution profile max_provider_turns must be between 0 and 10000"
            )
        if not 0 <= self.token_budget <= 10_000_000:
            raise ValueError(
                "execution profile token_budget must be between 0 and 10000000"
            )
        if not 0 <= self.non_cache_token_budget <= 10_000_000:
            raise ValueError(
                "execution profile non_cache_token_budget must be between 0 and 10000000"
            )
        if not 0 <= self.cost_budget_usd <= 10_000:
            raise ValueError(
                "execution profile cost_budget_usd must be between 0 and 10000"
            )


@dataclass(frozen=True)
class ExecutionProfileConfig:
    schema_version: str = "execution-profile.v1"
    strategy: str = "direct"
    continuation: str = "turn"
    collaboration: str = "single"
    access: str = "read_only"
    capability_policy: str = "require"
    limits: ExecutionProfileLimitsConfig = field(
        default_factory=ExecutionProfileLimitsConfig,
    )

    def __post_init__(self) -> None:
        if self.schema_version != "execution-profile.v1":
            raise ValueError(
                "execution profile schema_version must be execution-profile.v1"
            )
        if self.strategy not in {"direct", "provider_native"}:
            raise ValueError(
                "execution profile strategy must be direct or provider_native"
            )
        if self.continuation not in {"turn", "goal"}:
            raise ValueError(
                "execution profile continuation must be turn or goal"
            )
        if self.collaboration not in {"single", "adaptive"}:
            raise ValueError(
                "execution profile collaboration must be single or adaptive"
            )
        if self.access != "read_only":
            raise ValueError(
                "execution profile access must be read_only"
            )
        if self.capability_policy not in {"require", "fallback_direct"}:
            raise ValueError(
                "execution profile capability_policy must be require or "
                "fallback_direct"
            )
        if self.strategy == "direct" and (
            self.continuation != "turn"
            or self.collaboration != "single"
            or self.limits.max_children != 0
            or self.limits.max_depth != 0
        ):
            raise ValueError(
                "direct execution profiles require turn/single and zero "
                "child limits"
            )
        if self.collaboration == "single" and (
            self.limits.max_children != 0 or self.limits.max_depth != 0
        ):
            raise ValueError(
                "single execution profiles require zero child limits"
            )
        if self.collaboration == "adaptive" and (
            self.strategy != "provider_native"
            or self.limits.max_children < 1
            or self.limits.max_depth != 1
        ):
            raise ValueError(
                "adaptive execution profiles require provider_native, "
                "max_children >= 1, and max_depth = 1"
            )


@dataclass(frozen=True)
class ProviderSessionConfig:
    """Optional provider-native settings frozen for one role session."""

    effort: str = ""
    agent: str = ""
    max_parallel_agents: int | None = None  # 0: no harness result ceiling; provider default.
    native_delegation: bool | None = None
    sandbox: str = ""  # Explicit provider sandbox ("workspace-write" | "read-only"); empty preserves legacy policy.

    def __post_init__(self) -> None:
        if self.sandbox not in ("", "workspace-write", "read-only"):
            raise ValueError(
                "ProviderSessionConfig.sandbox must be workspace-write, read-only, or empty"
            )
        if self.native_delegation is not None and not isinstance(self.native_delegation, bool):
            raise ValueError("ProviderSessionConfig.native_delegation must be boolean")
        if self.max_parallel_agents is not None:
            if self.max_parallel_agents < 0:
                raise ValueError(
                    "ProviderSessionConfig.max_parallel_agents must be >= 0"
                )
            if self.max_parallel_agents > 6:
                raise ValueError(
                    "ProviderSessionConfig.max_parallel_agents must be <= 6"
                )


@dataclass(frozen=True)
class RoleLifecycleConfig:
    """Physical provider-process lifecycle for one logical role instance."""

    mode: str = "eager"  # eager | resident | on_demand
    idle_seconds: float = 900.0
    cooldown_seconds: float = 180.0
    preserve_session: bool = True
    preserve_workdir: bool = True
    reader_context_scope: str = "workflow"  # workflow | dispatch

    def __post_init__(self) -> None:
        if self.reader_context_scope not in ("workflow", "dispatch"):
            raise ValueError("reader_context_scope must be workflow or dispatch")
        if self.reader_context_scope == "dispatch" and self.mode != "on_demand":
            raise ValueError("reader_context_scope=dispatch requires on_demand")
        if self.mode not in {"eager", "resident", "on_demand"}:
            raise ValueError(
                "RoleLifecycleConfig.mode must be eager, resident, or on_demand"
            )
        if self.idle_seconds < 0:
            raise ValueError("RoleLifecycleConfig.idle_seconds must be >= 0")
        if self.cooldown_seconds < 0:
            raise ValueError("RoleLifecycleConfig.cooldown_seconds must be >= 0")
        if self.mode == "on_demand" and (
            not self.preserve_session or not self.preserve_workdir
        ):
            raise ValueError(
                "RoleLifecycleConfig on_demand requires preserve_session=true "
                "and preserve_workdir=true"
            )


@dataclass
class RoleAutoscaleConfig:
    enabled: bool = False
    min_replicas: int = 1
    max_replicas: int = 1
    target_ready_tasks_per_worker: int = 1
    scale_up_pending_seconds: float = 0.0
    scale_down_idle_seconds: float = 900.0
    cooldown_seconds: float = 180.0
    drain_before_stop: bool = True

    def __post_init__(self) -> None:
        if self.min_replicas < 1:
            raise ValueError("RoleAutoscaleConfig.min_replicas must be >= 1")
        if self.max_replicas < self.min_replicas:
            raise ValueError(
                "RoleAutoscaleConfig.max_replicas must be >= min_replicas"
            )
        if self.max_replicas > 6:
            raise ValueError("RoleAutoscaleConfig.max_replicas must be <= 6")
        if self.target_ready_tasks_per_worker < 1:
            raise ValueError(
                "RoleAutoscaleConfig.target_ready_tasks_per_worker must be >= 1"
            )
        if self.scale_up_pending_seconds < 0:
            raise ValueError(
                "RoleAutoscaleConfig.scale_up_pending_seconds must be >= 0"
            )
        if self.scale_down_idle_seconds < 0:
            raise ValueError(
                "RoleAutoscaleConfig.scale_down_idle_seconds must be >= 0"
            )
        if self.cooldown_seconds < 0:
            raise ValueError("RoleAutoscaleConfig.cooldown_seconds must be >= 0")


_MODEL_REASONING_EFFORTS = frozenset({
    "",
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
})


def _normalize_model_reasoning_effort(value: object, *, owner: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in _MODEL_REASONING_EFFORTS:
        allowed = ", ".join(repr(item) for item in sorted(_MODEL_REASONING_EFFORTS))
        raise ValueError(
            f"{owner}.model_reasoning_effort must be one of {allowed}"
        )
    return normalized


@dataclass
class RoleConfig:
    name: str = ""
    backend: str = "python"
    role_kind: str = "auto"  # auto | writer | reader
    reader_workspace_tier: str = "auto"  # auto | source_only | runnable | exclusive
    # Flow-generated roles are bound to their declaring route. Empty keeps
    # manually declared control-plane and legacy roles resident.
    flow_kind: str = ""  # "" | issue | prd | refactor | workflow
    # B-MIXEDBACKEND-01 (2026-04-23): optional per-replica backend
    # override. When set, its length must equal `replicas` and each entry
    # is the backend for the corresponding instance (dev-1 gets backends[0],
    # dev-2 gets backends[1], ...). When empty, every replica shares
    # `backend`. Mutually exclusive with `backend` in yaml (loader
    # enforces); `backend` here keeps the pre-expansion "typed parent"
    # value for backward-compat tooling that inspects RoleConfig.backend.
    backends: list[str] = field(default_factory=list)
    # P-Y1: empty == use backend CLI default. Don't pin a model in zf.yaml
    # unless the project specifically needs to — backends evolve faster
    # than configs and a stale pinned model is a silent regression.
    model: str = ""
    # Optional Codex CLI override. When a workflow pins a model, inheriting
    # model_reasoning_effort from the operator's global config can make that
    # model/provider combination invalid. Empty preserves CLI inheritance.
    model_reasoning_effort: str = ""
    allowed_tools: list[str] = field(default_factory=list)
    # B/C sprint: removed refresh_policy field — 0 runtime references
    # (Orchestrator._refresh_policy is a separate object with its own
    # max_turns/max_failures defaults, unrelated to RoleConfig).
    permission_mode: str = "bypass"  # "bypass" | "allowlist"
    transport: str = "tmux"  # "tmux" | "stream-json"
    stuck_threshold_seconds: float = 300.0  # G-LIFE-3: seconds of unchanged pane output → worker.stuck
    # 2026-05-15 (r5 discovery): pane cold-boot may exceed the default 30s,
    # causing _wait_role_ready to time out and the watchdog to enter a
    # respawn loop. This knob (seconds) overrides the 120s default in
    # _wait_role_ready. 0 (or unset) → use the default.
    spawn_ready_timeout_seconds: float = 0.0
    # G-INST-1: multi-instance support. `name` is the role *type* (dev/review/...);
    # `instance_id` is the per-worker unique id. Defaults to `name` when
    # replicas == 1 so single-instance configs stay backward-compatible.
    instance_id: str = ""
    replicas: int = 1
    # G-RECYCLE-2 / doc 59: context window tracking. Warning/checkpoint,
    # provider-native compact, and hard-cap recycle are separate thresholds.
    context_window_tokens: int = 200_000   # Claude fallback; codex self-reports
    context_warning_threshold: float | None = None
    context_compact_threshold: float | None = None
    context_hard_cap: float | None = None
    # Legacy aliases. Kept for old zf.yaml files and tests; __post_init__
    # normalizes them onto the context_* fields.
    recycle_threshold: float | None = None
    recycle_hard_cap: float | None = None
    # LH-0.T1: max reworks per task before dispatch is refused and
    # task.rework.capped fires. Counted by review.rejected / test.failed
    # / judge.failed / gate.failed / discriminator.failed events.
    max_rework_attempts: int = 3
    # LH-0.T3: orphan timeouts. After this many seconds without a
    # stage-progress event (dev.build.done, review.approved, test.passed,
    # judge.passed) while the task is in_progress, emit task.orphan_warning;
    # double that → task.orphaned + human.escalate + requeue.
    orphan_warning_seconds: float = 900.0
    orphan_escalate_seconds: float = 1800.0
    # LH-0.T4: after context ratio crosses context_hard_cap, keep
    # refusing new dispatch to this instance for at most this long
    # before force-recycling (even if busy). Prevents infinite
    # pending_recycle when a worker is always busy on long tasks.
    drain_hold_seconds: float = 180.0
    # G-COST-BLOCK-1: per-role hard cost cap. None = no cap.
    budget_usd: float | None = None
    # Provider-native controls are optional. None means the YAML omitted the
    # block and the provider defaults remain authoritative.
    provider_session: ProviderSessionConfig | None = None
    lifecycle: RoleLifecycleConfig = field(default_factory=RoleLifecycleConfig)
    # Agent View / autoscale: zf.yaml remains the control plane. Runtime
    # instances may be added up to max_replicas when this block is enabled.
    autoscale: RoleAutoscaleConfig = field(default_factory=RoleAutoscaleConfig)
    constraints: ConstraintsConfig = field(default_factory=ConstraintsConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    stages: list[str] = field(default_factory=list)
    triggers: list[str] = field(default_factory=list)
    publishes: list[str] = field(default_factory=list)
    # V4:单句提示列表,briefing 注入,
    # **不参与任何门判定**——规则必须有机器门,guardrails 只是提示
    # (doc 90 rev2.1 边界)。
    guardrails: list[str] = field(default_factory=list)
    # P-Y2: optional Claude-only extensions. Codex backends ignore these
    # (loader emits a one-line warning on load — see _build_role).
    #   plugins — directories passed via `claude --plugin-dir <path>`
    #             (repeatable). Each path is loaded for the spawn session.
    #   skills  — names of skills the role should leverage. Not a CLI
    #             flag; rendered into the role's instructions so Claude
    #             auto-resolves via /skill-name on demand.
    #   agent   — single Claude agent name passed via `claude --agent`.
    plugins: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    agent: str = ""
    skill_loading: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.skill_loading, dict) or any(
            name not in self.skills or mode not in ("required", "on_demand")
            for name, mode in self.skill_loading.items()
        ):
            raise ValueError(f"role {self.name!r}: skill_loading requires enabled skills and required/on_demand modes")
        self.skill_loading = dict(self.skill_loading)
        self.model_reasoning_effort = _normalize_model_reasoning_effort(
            self.model_reasoning_effort,
            owner=f"RoleConfig(name={self.name!r})",
        )
        self.flow_kind = str(self.flow_kind or "").strip().lower()
        if self.lifecycle.reader_context_scope == "dispatch" and self.role_kind != "reader":
            raise ValueError("reader_context_scope=dispatch requires role_kind=reader")
        if self.flow_kind not in {"", "issue", "prd", "refactor", "workflow"}:
            raise ValueError(
                f"RoleConfig(name={self.name!r}).flow_kind must be one of "
                "'', issue, prd, refactor, workflow"
            )
        if self.replicas < 1:
            raise ValueError(
                f"RoleConfig(name={self.name!r}).replicas must be >= 1, got {self.replicas}"
            )
        if self.context_window_tokens <= 0:
            raise ValueError(
                f"RoleConfig(name={self.name!r}).context_window_tokens must be > 0, "
                f"got {self.context_window_tokens}"
            )
        legacy_threshold = self.recycle_threshold
        legacy_hard_cap = self.recycle_hard_cap
        warning = (
            self.context_warning_threshold
            if self.context_warning_threshold is not None
            else legacy_threshold
            if legacy_threshold is not None
            else 0.6
        )
        compact = (
            self.context_compact_threshold
            if self.context_compact_threshold is not None
            else legacy_threshold
            if legacy_threshold is not None
            else 0.7
        )
        hard_cap = (
            self.context_hard_cap
            if self.context_hard_cap is not None
            else legacy_hard_cap
            if legacy_hard_cap is not None
            else 0.9
        )
        self.context_warning_threshold = float(warning)
        self.context_compact_threshold = float(compact)
        self.context_hard_cap = float(hard_cap)
        self.recycle_threshold = self.context_warning_threshold
        self.recycle_hard_cap = self.context_hard_cap
        if not (0.0 < self.context_warning_threshold < 1.0):
            raise ValueError(
                f"RoleConfig(name={self.name!r}).context_warning_threshold "
                f"must be in (0, 1), got {self.context_warning_threshold}"
            )
        if not (
            self.context_warning_threshold
            <= self.context_compact_threshold
            <= self.context_hard_cap
            < 1.0
        ):
            raise ValueError(
                f"RoleConfig(name={self.name!r}): context thresholds must satisfy "
                "0 < context_warning_threshold <= context_compact_threshold "
                "<= context_hard_cap < 1.0, got "
                f"warning={self.context_warning_threshold} "
                f"compact={self.context_compact_threshold} "
                f"hard_cap={self.context_hard_cap}"
            )
        if not self.instance_id:
            self.instance_id = self.name
        # B-MIXEDBACKEND-01: validate backends list shape when provided.
        # Empty list (the default) means "all replicas share `backend`".
        # When provided, length must equal replicas and items non-empty.
        if self.backends:
            if len(self.backends) != self.replicas:
                raise ValueError(
                    f"RoleConfig(name={self.name!r}): len(backends)="
                    f"{len(self.backends)} must equal replicas={self.replicas}"
                )
            for i, b in enumerate(self.backends):
                if not b:
                    raise ValueError(
                        f"RoleConfig(name={self.name!r}): backends[{i}] "
                        "is empty; every replica must declare a backend"
                    )
        if self.autoscale.enabled and self.replicas > self.autoscale.max_replicas:
            raise ValueError(
                f"RoleConfig(name={self.name!r}): replicas={self.replicas} "
                f"must be <= autoscale.max_replicas={self.autoscale.max_replicas}"
            )


@dataclass
class QualityGateConfig:
    enabled: bool = True
    required_checks: list[str] = field(default_factory=list)
    # V4:门失败时的修复文案,随 gate.failed
    # payload 进 briefing —— prose 的唯一合法住所(doc 90 rev2.1)。
    on_fail: str = ""


@dataclass
class WakeExtensionConfig:
    """P3 (2026-04-20): opt-in wake pattern extension for one class of
    events (hooks or agent telemetry). Disabled by default to preserve
    prior behavior.

    rate_limit_per_minute: cap on how often events of this class wake
    the orchestrator. 0 = unlimited. Protects against pathological
    scenarios (rapid tool bursts, hook floods) from amplifying kernel
    workload N× per worker turn.
    """
    enabled: bool = False
    include: list[str] = field(default_factory=list)
    rate_limit_per_minute: int = 0


@dataclass
class WakeExtensionsConfig:
    """P3 (2026-04-20): configurable wake_patterns extensions.

    Default = all off. When `hooks.enabled=true`, `hooks.include` event
    types are added to wake_patterns so hook events can drive Layer 1
    decisions (e.g. circuit breaker reacts to Codex PreToolUse deny).
    Same shape for agent.* telemetry events.
    """
    hooks: "WakeExtensionConfig" = field(default_factory=lambda: WakeExtensionConfig())
    agent: "WakeExtensionConfig" = field(default_factory=lambda: WakeExtensionConfig())


@dataclass
class FanoutAggregateConfig:
    mode: str = "wait_for_all"
    success_event: str = ""
    failure_event: str = ""
    child_success_event: str = "workflow.child.completed"
    child_failure_event: str = "workflow.child.failed"
    synth_role: str = ""
    max_retries: int = 0
    # EVAL-WAVE-REVIEW-001 (doc 43 §2.6): wave_review aggregation
    # strategies for multi-reviewer adversarial review. Empty string
    # ('') falls back to ``mode``-based behavior (backward compat).
    #
    # Supported strategies:
    # - "all_approve_or_one_rejects" — all reviewers must approve;
    #   ANY reject → failure_event (strongest adversarial guarantee)
    # - "majority_approve" — >50% approve → success_event
    # - "any_approve_and_no_reject" — at least 1 approve AND no
    #   rejects → success_event (lenient; permits abstain via
    #   review.suspended)
    review_strategy: str = ""
    pending_event: str = ""   # emitted when quorum not yet reached
    quorum: int = 0           # minimum reviewers responses before aggregating
    # B3 (R25 ISSUE-005): dedicated synth wait budget. 0 → inherit the
    # stage timeout (legacy behavior, 40min-class waits).
    synth_timeout_seconds: int = 0
    # Zero preserves legacy deployments. Limits apply before a Plan Critic launch.
    review_input_max_bytes: int = 0
    review_input_max_pages: int = 0


@dataclass
class FanoutChildConfig:
    role_instance: str = ""
    role: str = ""
    scope: str = ""
    task_id: str = ""
    payload: dict = field(default_factory=dict)


@dataclass
class FanoutAssignmentConfig:
    strategy: str = "static_index"
    role_pool: list[str] = field(default_factory=list)
    lane_profile: str = ""
    stage_slot: str = ""


@dataclass
class WorkflowAffinityLaneConfig:
    id: str = ""
    impl: str = ""
    review: str = ""
    verify: str = ""


@dataclass
class WorkflowAffinityQueueConfig:
    order: str = "priority_fifo"


@dataclass
class WorkflowAffinityLaneProfileConfig:
    affinity_key: str = "affinity_tag"
    queue: WorkflowAffinityQueueConfig = field(
        default_factory=WorkflowAffinityQueueConfig,
    )
    lanes: list[WorkflowAffinityLaneConfig] = field(default_factory=list)


@dataclass
class WorkflowStageOutputConfig:
    required_keys: list[str] = field(default_factory=list)
    required_artifacts: list[str] = field(default_factory=list)
    artifact_kinds: list[str] = field(default_factory=list)


@dataclass
class WorkflowStageRetryPolicyConfig:
    max_attempts: int = 0
    backoff_seconds: int = 0
    on_failure: str = "rework"  # rework | retry | suspend | escalate

    def __post_init__(self) -> None:
        if self.max_attempts < 0:
            raise ValueError("workflow stage retry.max_attempts must be >= 0")
        if self.backoff_seconds < 0:
            raise ValueError("workflow stage retry.backoff_seconds must be >= 0")
        if self.on_failure not in {"rework", "retry", "suspend", "escalate"}:
            raise ValueError(
                "workflow stage retry.on_failure must be one of "
                "rework, retry, suspend, escalate"
            )


@dataclass
class WorkflowStageCriteriaConfig:
    instructions: list[str] = field(default_factory=list)
    success_criteria: list[dict] = field(default_factory=list)
    output: WorkflowStageOutputConfig = field(default_factory=WorkflowStageOutputConfig)
    retry: WorkflowStageRetryPolicyConfig = field(default_factory=WorkflowStageRetryPolicyConfig)


@dataclass
class WorkflowStageBackedgeConfig:
    event: str = ""
    restart_stage: str = ""
    restart_role: str = ""
    target_affinity: str = ""
    max_attempts: int = 0
    feedback_artifact: str = ""
    emit: str = ""

    def __post_init__(self) -> None:
        if self.max_attempts < 0:
            raise ValueError("workflow stage backedge.max_attempts must be >= 0")


@dataclass
class WorkflowPortConfig:
    name: str = ""
    kind: str = ""
    source: str = ""
    required: bool = True


@dataclass
class WorkflowStageConfig:
    id: str = ""
    trigger: str = ""
    # Optional mechanical scope for canonical configs that contain more than
    # one Flow kind. Empty keeps legacy hand-written stages unscoped.
    flow_kind: str = ""
    topology: str = ""
    operation: str = ""
    # Explicit attempt ownership avoids inferring semantic scope from a stage
    # name (for example, issue-triage is a plan producer).
    attempt_domain: str = ""
    # Generic operations separate successful artifact production from a
    # verdict over the produced subject.
    result_semantics: str = ""
    input_ports: list[WorkflowPortConfig] = field(default_factory=list)
    output_ports: list[WorkflowPortConfig] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    dependency_events: list[str] = field(default_factory=list)
    dependency_failure_events: list[str] = field(default_factory=list)
    dependency_barrier_id: str = ""
    dependency_barrier_digest: str = ""
    roles: list[str] = field(default_factory=list)
    target_ref: str = ""
    task_map: str = ""
    assignment: FanoutAssignmentConfig = field(default_factory=FanoutAssignmentConfig)
    children: list[FanoutChildConfig] = field(default_factory=list)
    aggregate: FanoutAggregateConfig = field(default_factory=FanoutAggregateConfig)
    timeout_seconds: int = 0
    criteria: WorkflowStageCriteriaConfig = field(default_factory=WorkflowStageCriteriaConfig)
    on_reject: WorkflowStageBackedgeConfig = field(default_factory=WorkflowStageBackedgeConfig)
    on_fail: WorkflowStageBackedgeConfig = field(default_factory=WorkflowStageBackedgeConfig)
    gate_profile: list[str] = field(default_factory=list)
    # FIX-15②(bizsim r4):判审段 delta 门——同一审计对象 commit 已有本段
    # 驳回记录时拒绝重开审(r4 judge 两次必败审的实锚)。opt-in,verify
    # 类基建重试段勿开。
    retrigger_requires_delta: bool = False
    # Opt-in: when a writer-fanout stage is driven directly by task_map.ready
    # (the refactor scan flow) instead of the product-delivery handshake,
    # synthesize the task_map's tasks as canonical kanban tasks before the
    # admission gate. Default False keeps the fail-closed canonical gating.
    synthesize_canonical_tasks: bool = False


@dataclass
class WorkflowDagConfig:
    """P2/K4 (docs/impl/22-zaofu-canonical-dag.md): parse ``workflow.dag``
    sub-section so kernel can enforce stage_order + required_backlog_refs
    + dev_requires_orchestrator_backlog.

    These fields were declared in yaml but ``loader.py`` silently ignored
    them until P2. Defaults preserve old behavior (everything disabled = no
    enforcement) so old yamls without ``workflow.dag`` keep working.
    """

    enabled: bool = False
    graph_static_gate_action: bool = False
    graph_review_test_judge_reconcile: bool = False
    default_gate_level: str = "permissive"  # strict | permissive
    dev_requires_orchestrator_backlog: bool = False
    design_to_backlog_owner: str = ""  # e.g. "orchestrator"
    design_events: dict[str, str] = field(default_factory=dict)
    required_backlog_refs: list[str] = field(default_factory=list)
    stage_order: list[str] = field(default_factory=list)
    # TR-EVENT-SCHEMA-LOCK-001 step 1/3 (doc 42 §11.3 A from
    # cangjie-mono eval, 2026-05-18): per-event-type payload schema
    # rules. Empty dict → loose mode (no schema validation), preserves
    # backward compat. See src/zf/core/verification/event_schema.py for
    # the rule format. Parsed dumb-as-dict here; EventSchemaRegistry
    # interprets the structure.
    event_schemas: dict[str, dict] = field(default_factory=dict)
    # Multi-kind projects share canonical event names, but each Flow profile
    # can require a different payload contract for the same event. Runtime
    # selects this scoped registry from payload.flow_kind; event_schemas stays
    # the backward-compatible fallback for single-kind and unscoped events.
    event_schemas_by_kind: dict[str, dict[str, dict]] = field(
        default_factory=dict,
    )
    # doc 90 增补:顶层 profile 引用(不依赖 lane_pipeline)。merge 优先级
    # profile → 本地 event_schemas(逃生门最高),分级同 A2。
    schema_profile: str = ""
    # v4 smoke 发现(2026-06-12):入口事件是外部接口(doc 90 §2.4),
    # flowProfile/lane 物化在展开期登记,graph producer 判定豁免 ——
    # 原则化而非点名(G2 精神)。
    external_triggers: list = field(default_factory=list)



@dataclass
class WorkflowSplitQualityConfig:
    mode: str = "warning"  # warning | blocking
    max_scope_files: int = 12
    max_acceptance_criteria: int = 0
    require_validation_surface: bool = True

    def __post_init__(self) -> None:
        if self.mode not in {"warning", "blocking"}:
            raise ValueError(
                f"workflow.work_units.split_quality.mode must be warning/blocking, got {self.mode!r}"
            )
        if self.max_scope_files < 0:
            raise ValueError("workflow.work_units.split_quality.max_scope_files must be >= 0")
        if self.max_acceptance_criteria < 0:
            raise ValueError(
                "workflow.work_units.split_quality.max_acceptance_criteria "
                "must be >= 0"
            )


@dataclass
class WorkflowWorkUnitsConfig:
    enabled: bool = False
    split_quality: WorkflowSplitQualityConfig = field(
        default_factory=WorkflowSplitQualityConfig,
    )


@dataclass
class WorkflowCompletionAuditConfig:
    enabled: bool = False
    provider_completed_state: str = "completed_unverified"
    routes: dict[str, str] = field(default_factory=dict)


@dataclass
class WorkflowResumePacketConfig:
    enabled: bool = False
    max_tokens: int = 1200
    generate_on: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.max_tokens <= 0:
            raise ValueError("workflow.resume_packet.max_tokens must be > 0")


@dataclass
class WorkflowIntegrationConfig:
    enabled: bool = False
    boundaries: list[str] = field(default_factory=list)


@dataclass
class WorkflowStrictTriggersConfig:
    rework_attempts_gte: int = 0
    context_usage_gte: float = 0.0
    file_globs: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.rework_attempts_gte < 0:
            raise ValueError("workflow.strict_triggers.rework_attempts_gte must be >= 0")
        if self.context_usage_gte < 0:
            raise ValueError("workflow.strict_triggers.context_usage_gte must be >= 0")


@dataclass
class WorkflowFastPathConfig:
    """Optional small-task path for low-risk implementation work.

    The kernel still treats zf.yaml as the control plane. This block only
    declares when the orchestrator may bypass heavy design/judge stages; review
    and verification evidence remain required unless the YAML says otherwise.
    """

    enabled: bool = False
    max_scope_files: int = 2
    skip_stages: list[str] = field(
        default_factory=lambda: ["design", "design_critique", "judge"],
    )
    allow_docs_only: bool = True
    blocked_file_globs: list[str] = field(default_factory=list)
    blocked_keywords: list[str] = field(default_factory=list)
    verification_required: bool = True

    def __post_init__(self) -> None:
        if self.max_scope_files < 0:
            raise ValueError("workflow.fast_path.max_scope_files must be >= 0")
        allowed = {"design", "design_critique", "judge"}
        unknown = [stage for stage in self.skip_stages if stage not in allowed]
        if unknown:
            raise ValueError(
                "workflow.fast_path.skip_stages contains unsupported stages: "
                + ", ".join(unknown)
            )


@dataclass
class WorkflowReplanEvalConfig:
    enabled: bool = False
    profile: str = "baseline"  # baseline | strict | release
    require_source_coverage: bool = True
    strict_requires_independent_review: bool = True
    release_requires_e2e: bool = True
    release_requires_security: bool = True
    release_requires_human_approval: bool = True

    def __post_init__(self) -> None:
        if self.profile not in {"baseline", "strict", "release"}:
            raise ValueError(
                "workflow.replan_eval.profile must be baseline, strict, or release; "
                f"got {self.profile!r}"
            )


@dataclass
class WorkflowAdmissionReplanConfig:
    """Plan-level replan → 自动回 synth 重拆。

    R27/R29 实证缺口:task_map.ready 过不了 admission(缺 assembly / 无 root
    owner / W1 路径重叠)时,orchestrator 只记 no_action → **永久 stall**。
    本开关把那根「admission 拦截 → rework 回 synth」(doc 93 §1 图里画了、
    B14 只接了人审 plan.rejected 那半)补上:enabled=True 时,admission 类
    fanout.cancelled 触发候选级 replan —— 重发 ``resynth_trigger`` 事件并带
    admission reason 作 rework_feedback,plan synth 据此重拆出合格 task_map;
    attempt cap(沿用候选级 max_attempts)后 escalate + B12 quarantine。

    R35 补充:同一条 resynth bridge 也覆盖 repeated candidate verify
    被分类为 ``contract_freeze_gap`` / 其他 plan-level failure 的情况。
    字段名保留 ``admission_replan`` 以兼容已有 yaml。

    默认 ``enabled=False`` = 现状(no_action),零迁移。``resynth_trigger`` 是
    重跑 plan synth 那个 stage 的真实 trigger 事件(如 refactor 链的
    ``zaofu.refactor.review.ready``);留空则即便 enabled 也不重发(防误配)。
    """

    enabled: bool = False
    resynth_trigger: str = ""


@dataclass
class WorkflowRunAdmissionConfig:
    """Project-level Run admission policy.

    ``serial`` is the compatibility-safe default. ``concurrent`` remains an
    explicit opt-in and is additionally guarded by runtime isolation
    preflight; the configured limit is a capacity ceiling, not permission to
    bypass that preflight.
    """

    version: str = "v1"
    mode: str = "serial"  # serial | concurrent
    max_active_runs: int = 1

    def __post_init__(self) -> None:
        if self.version != "v1":
            raise ValueError(
                "workflow.run_admission.version must be v1; "
                f"got {self.version!r}"
            )
        if self.mode not in {"serial", "concurrent"}:
            raise ValueError(
                "workflow.run_admission.mode must be serial or concurrent; "
                f"got {self.mode!r}"
            )
        if not 1 <= self.max_active_runs <= 8:
            raise ValueError(
                "workflow.run_admission.max_active_runs must be between 1 and 8"
            )
        if self.mode == "serial" and self.max_active_runs != 1:
            raise ValueError(
                "workflow.run_admission.max_active_runs must be 1 in serial mode"
            )
        if self.mode == "concurrent" and self.max_active_runs < 2:
            raise ValueError(
                "workflow.run_admission.max_active_runs must be at least 2 "
                "in concurrent mode"
            )


@dataclass
class WorkflowTaskAttemptConfig:
    """Scheduler-owned TaskAttempt rollout policy."""

    version: str = "v1"
    mode: str = "shadow"  # shadow | enforce
    max_attempts: int = 3

    def __post_init__(self) -> None:
        if self.version != "v1":
            raise ValueError(
                "workflow.task_attempt.version must be v1; "
                f"got {self.version!r}"
            )
        if self.mode not in {"shadow", "enforce"}:
            raise ValueError(
                "workflow.task_attempt.mode must be shadow or enforce; "
                f"got {self.mode!r}"
            )
        if not 1 <= self.max_attempts <= 10:
            raise ValueError(
                "workflow.task_attempt.max_attempts must be between 1 and 10"
            )


@dataclass(frozen=True)
class WorkflowRunLimitsConfig:
    """Mechanical wall-clock and usage ceilings for one admitted Run."""

    timeout_seconds: float = 0.0
    token_budget: int = 0
    non_cache_token_budget: int = 0
    cost_budget_usd: float = 0.0
    max_provider_turns: int = 0
    max_diagnostic_runs: int = 0

    def __post_init__(self) -> None:
        if not 0 <= self.timeout_seconds <= 86_400:
            raise ValueError(
                "workflow.run_limits.timeout_seconds must be between 0 and 86400"
            )
        if not 0 <= self.token_budget <= 100_000_000:
            raise ValueError(
                "workflow.run_limits.token_budget must be between 0 and 100000000"
            )
        if not 0 <= self.non_cache_token_budget <= 100_000_000:
            raise ValueError(
                "workflow.run_limits.non_cache_token_budget must be between 0 and 100000000"
            )
        if not 0 <= self.cost_budget_usd <= 10_000:
            raise ValueError(
                "workflow.run_limits.cost_budget_usd must be between 0 and 10000"
            )
        if not 0 <= self.max_provider_turns <= 100_000:
            raise ValueError(
                "workflow.run_limits.max_provider_turns must be between 0 and 100000"
            )
        if not 0 <= self.max_diagnostic_runs <= 1_000:
            raise ValueError(
                "workflow.run_limits.max_diagnostic_runs must be between 0 and 1000"
            )


@dataclass
class WorkflowKindRouteConfig:
    pattern_id: str = ""
    alias: str = ""
    default_tier: str = ""
    tier_routes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.default_tier and self.default_tier not in {
            "micro", "light", "standard", "full",
        }:
            raise ValueError(
                "workflow.kind_routes.*.default_tier must be one of "
                "micro, light, standard, full"
            )
        bad_tiers = sorted(
            tier for tier in self.tier_routes
            if tier not in {"micro", "light", "standard", "full"}
        )
        if bad_tiers:
            raise ValueError(
                "workflow.kind_routes.* tier routes contain unsupported tier(s): "
                + ", ".join(bad_tiers)
            )


@dataclass
class WorkflowConfig:
    # B/C sprint: removed mode/gate_level/strategy/stages — 0 runtime
    # references. Old yaml that sets them still loads (loader ignores
    # unknown keys), only the in-memory config stops carrying them.
    gan_rounds: int = 1  # G-GAN-2: default 1 = no loop. >=2 enables architect↔critic GAN loop.
    harness_profile: str = "baseline"  # baseline | strict | release

    # B14 (doc 93 §8): 人工 plan 审核门开关。False(缺省) = admission
    # 通过后 kernel 自动铸 plan.approved(payload auto:true)直接执行,
    # 行为与无门时代逐事件等价(零迁移);True = hold,发
    # plan.approval.requested 等 operator 批。fanout 触发语义恒挂
    # plan.approved —— 开关只决定这枚事件由谁铸。
    plan_approval_enabled: bool = False
    # Owner policy, frozen into an authored PRD program before approval.
    product_milestone_policy: dict = field(default_factory=dict)

    # 2026-07-08(controller review ⑤c):多 lane fanout_writer 无
    # quality_gates 时 `zf start`/`zf validate` fail-closed(candidate
    # 合成树不经验证即进 judge,r4 F10)。此开关是显式豁免出口——
    # 观测型运行合法,但必须显式声明,不许静默裸奔。
    allow_unverified_candidate: bool = False
    # auto: run-scoped Task Contract first, explicit zf.yaml gates as fallback.
    # task_contract_required: Task Map admission requires an executable
    # verification command for every writer task and Candidate never falls
    # back to project-static commands.
    candidate_quality_source: str = "auto"
    # Require an admitted impl-self-check sidecar before a typed writer handoff.
    # The Agent owns its semantic contents; Runtime only validates bindings.
    impl_self_check_required: bool = False
    orchestration: WorkflowOrchestrationConfig = field(
        default_factory=WorkflowOrchestrationConfig,
    )

    # 131-P2-3(Temporal 借鉴条款):thinking backend 闲置宽限,自派发起
    # max(idle_threshold, attempt_lease_grace_s) 内不判 idle。F15 实证值
    # 900s 出厂;深读型 reader 多的项目可调大。
    attempt_lease_grace_s: float = 900.0

    # P0-2 (2026-04-20): YAML-declared event→action bindings. Each entry
    # has shape:
    #   - event: <event_type>
    #     actions:
    #       - type: emit | log | noop
    #         params: { ... }
    # These are appended to the built-in reactor registry at startup,
    # so custom YAML roles can publish new event types and have Layer 1
    # react without requiring Python changes.
    event_actions: list[dict] = field(default_factory=list)

    # P1-1 (2026-04-20): per-failure-event rework target. Keys are
    # event type strings (review.rejected, test.failed, critic.plan.
    # rejected, etc); values are role names. Falls back to "dev" for
    # unspecified events. Task.contract.rework_to (per-task) overrides
    # this (per-project default) when set.
    #
    # Example:
    #   rework_routing:
    #     review.rejected: dev
    #     test.failed: dev
    #     critic.plan.rejected: arch     # critic driven design rework
    rework_routing: dict[str, str] = field(default_factory=dict)
    # doc133: deterministic request kind -> workflow stage routing. Project
    # semantics stay in skills/prompts; this only selects a declared stage.
    kind_routes: dict[str, WorkflowKindRouteConfig] = field(default_factory=dict)
    execution_profiles: dict[str, ExecutionProfileConfig] = field(
        default_factory=dict,
    )
    run_limits: WorkflowRunLimitsConfig = field(
        default_factory=WorkflowRunLimitsConfig,
    )
    # R28 (doc 93 §1/§5): admission/W1 机械拒 → 自动回 synth 重拆。默认
    # 关闭 = no_action 现状(零迁移);见 WorkflowAdmissionReplanConfig。
    admission_replan: WorkflowAdmissionReplanConfig = field(
        default_factory=WorkflowAdmissionReplanConfig,
    )
    run_admission: WorkflowRunAdmissionConfig = field(
        default_factory=WorkflowRunAdmissionConfig,
    )
    task_attempt: WorkflowTaskAttemptConfig = field(
        default_factory=WorkflowTaskAttemptConfig,
    )
    stages: list[WorkflowStageConfig] = field(default_factory=list)
    # Compiler-side safe Generic Workflow contracts. Runtime scheduling still
    # consumes only canonical stages; this immutable projection supports
    # inspect, Run Contract and Proposal currentness.
    generic_workflows: list[dict] = field(default_factory=list)
    # doc 88 P0 (2026-06-11-0327): high-level lane_pipeline specs, parsed by
    # core/workflow/lane_pipeline.py. Inspect-only at P0 — runtime does not
    # consume them yet.
    pipelines: list = field(default_factory=list)
    # doc 90 A1: lane_role_template 展开产生的 role 来源元数据
    # (loader 落盘,inspect 直读——重放会把已合并产物误判为 override)。
    pipelines_role_meta: list = field(default_factory=list)
    # doc 90 A2: effective event_schemas 的来源(event→profile|override|local)。
    pipelines_schema_sources: dict = field(default_factory=dict)
    affinity_lanes: dict[str, WorkflowAffinityLaneProfileConfig] = field(
        default_factory=dict,
    )

    # P3 (2026-04-20): optional wake pattern extensions for long-
    # horizon / chaos-test scenarios. See WakeExtensionsConfig docstring.
    wake_extensions: WakeExtensionsConfig = field(
        default_factory=WakeExtensionsConfig,
    )

    # P2/K4 (docs/impl/22): parse workflow.dag sub-section so kernel can
    # enforce stage_order + required_backlog_refs + dev_requires_orchestrator_backlog.
    # Defaults to empty/disabled (no enforcement) so old yamls keep working.
    dag: WorkflowDagConfig = field(default_factory=WorkflowDagConfig)

    # ZF-LH-INLINE-001 (doc 26 §3.3, doc 39 backfill): user-message
    # inline override keywords. Default disabled (enabled=False) so
    # old yamls keep working. See WorkflowInlineOverrides docstring.
    inline_overrides: WorkflowInlineOverrides = field(
        default_factory=lambda: WorkflowInlineOverrides(),
    )
    work_units: WorkflowWorkUnitsConfig = field(
        default_factory=WorkflowWorkUnitsConfig,
    )
    completion_audit: WorkflowCompletionAuditConfig = field(
        default_factory=WorkflowCompletionAuditConfig,
    )
    resume_packet: WorkflowResumePacketConfig = field(
        default_factory=WorkflowResumePacketConfig,
    )
    integration: WorkflowIntegrationConfig = field(
        default_factory=WorkflowIntegrationConfig,
    )
    strict_triggers: WorkflowStrictTriggersConfig = field(
        default_factory=WorkflowStrictTriggersConfig,
    )
    fast_path: WorkflowFastPathConfig = field(
        default_factory=WorkflowFastPathConfig,
    )
    replan_eval: WorkflowReplanEvalConfig = field(
        default_factory=WorkflowReplanEvalConfig,
    )
    # FlowProfile / controller emitted metadata. This is not runtime truth and
    # never drives scheduling directly; it lets inspect/render audit whether
    # declared high-level policies have deterministic consumers.
    flow_metadata: dict = field(default_factory=dict)
    # Multi-kind canonical configs keep each Flow's policy metadata separate.
    # This is configuration context, not runtime truth.
    flow_metadata_by_kind: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.harness_profile not in {"baseline", "strict", "release"}:
            raise ValueError(
                "workflow.harness_profile must be baseline, strict, or release; "
                f"got {self.harness_profile!r}"
            )
        if self.candidate_quality_source not in {
            "auto",
            "task_contract_required",
        }:
            raise ValueError(
                "workflow.candidate_quality_source must be auto or "
                "task_contract_required; got "
                f"{self.candidate_quality_source!r}"
            )
        if (
            self.candidate_quality_source == "task_contract_required"
            and self.allow_unverified_candidate
        ):
            raise ValueError(
                "workflow.candidate_quality_source=task_contract_required "
                "cannot be combined with allow_unverified_candidate=true"
            )


@dataclass
class WorkflowInlineOverrides:
    """ZF-LH-INLINE-001 (doc 26 §3.3): operator can include emergency
    override keywords inside a user.message to skip a pipeline stage
    for the next dispatched task.

    YAML shape::

        workflow:
          inline_overrides:
            enabled: true
            patterns:
              skip_critic:  ["skip critic", "别走 critic"]
              skip_test:    ["skip test", "别测了"]
              skip_judge:   ["skip judge", "别走 judge"]
              skip_all:     ["skip workflow", "直接 ship"]
            audit_event: "workflow.inline_override"

    Discipline (enforced by the scanner, not just docs):

    - Only matches when the source event ``actor`` is ``user`` or
      ``zf-cli``. Agent-emitted events that quote a keyword don't
      trigger — closes the obvious "make worker quote 'skip judge' to
      bypass review" attack.
    - Every match emits a ``workflow.inline_override`` audit event
      with ``human_initiated: true`` so the override is auditable.
    - ``enabled=False`` short-circuits the scanner entirely — no
      patterns are matched, no audit events fire.
    """

    enabled: bool = False
    patterns: dict[str, list[str]] = field(default_factory=dict)
    audit_event: str = "workflow.inline_override"


@dataclass
class SemanticDConfig:
    """LH-2: SemanticDiscriminator toggle. Default off to keep existing
    pipelines unchanged; flip to true when the project wants scope +
    exclusion fidelity checks run as part of the discriminator array."""
    enabled: bool = False


@dataclass
class ScopeVerificationConfig:
    """Scope ratchet enforcement mode.

    ``fail_closed`` keeps scope violations observational by default for
    legacy projects. Strict harness presets can flip it so out-of-scope writes
    block the dev -> review handoff and route rework.
    """

    fail_closed: bool = False


@dataclass
class RuntimeRuleDConfig:
    """Runtime discriminator toggle for rules promoted from docs/review."""

    enabled: bool = False


@dataclass
class ContractDConfig:
    """Contract discriminator toggle.

    Default stays permissive for legacy tasks. Presets that require
    Sprint Contract discipline can set ``verification.contract.required``.
    """

    required: bool = False
    quality_required: bool = False
    rework_delta_required: bool = False
    dispatch_token_required: bool = False


@dataclass
class EventSchemaValidationConfig:
    """TR-EVENT-SCHEMA-LOCK-001 step 2/3: runtime mode for event payload
    schema validation. Defaults to ``disabled`` so legacy projects keep
    working with no behavioural change.

    Modes:
      - ``disabled``: validator is a no-op (default; backward compat)
      - ``warning``:  validate every appended event; on violation, write
                      the original event AS USUAL plus an extra
                      ``event.schema.violated`` warning event. Does NOT
                      block the workflow — operators can migrate workers
                      to emit full payloads without losing events.
      - ``blocking``: validate every appended event; on violation, REPLACE
                      the original with ``discriminator.failed`` so the
                      stage transition is blocked and rework_routing
                      kicks in.

    Set in zf.yaml:

    ::

        verification:
          event_schema:
            mode: warning
    """

    mode: str = "disabled"  # disabled | warning | blocking


@dataclass
class VerificationConfig:
    contract: ContractDConfig = field(default_factory=ContractDConfig)
    semantic: SemanticDConfig = field(default_factory=SemanticDConfig)
    scope: ScopeVerificationConfig = field(default_factory=ScopeVerificationConfig)
    architecture: RuntimeRuleDConfig = field(default_factory=RuntimeRuleDConfig)
    promoted: RuntimeRuleDConfig = field(default_factory=RuntimeRuleDConfig)
    # TR-EVENT-SCHEMA-LOCK-001 step 2/3:
    event_schema: EventSchemaValidationConfig = field(
        default_factory=EventSchemaValidationConfig,
    )
    # LH-B1: staging knob for the stale-runtime-snapshot terminal gate.
    #   enforced (default) — mismatch emits task.completion.stale_rejected
    #                        AND blocks the terminal transition (current behavior)
    #   shadow             — mismatch emits stale_rejected (observable) but does
    #                        NOT block; lets operators watch before enforcing
    #   off                — mismatch neither emits nor blocks
    # Default "enforced" preserves the pre-LH-B1 fail-closed behavior.
    snapshot_gate: str = "enforced"
    # U20 → LB-4 fail-closed: review/verify/judge 子报告带判决但零证据时,
    #   signal (default) — 只发 stage.report.evidence_missing 观测事件
    #   fail_closed      — 观测事件照发,同时该 child 按 malformed-report
    #                      轨道失败(fanout.child.failed reason=
    #                      report_evidence_missing),走既有 rework/上限链
    report_evidence_gate: str = "signal"


@dataclass
class WorkdirConfig:
    enabled: bool = False
    root: str = ".zf/workdirs"
    mode: str = "dry-run"  # dry-run | worktree
    # Gitignored runtime env dirs (e.g. `.venv`, `node_modules`) present in the
    # main checkout but absent in fresh worktrees. Each existing path is
    # symlinked from project_root into every worktree so gate/verify commands
    # (run_tests.sh, tsc, npm) run natively. Missing sources are skipped.
    provision_paths: list[str] = field(default_factory=list)
    # Isolated per-worktree copies (preferring CoW --reflink=auto) for mutable
    # files/dirs like `.env.local` or seed data that must not mutate main checkout.
    copy_paths: list[str] = field(default_factory=list)
    copy_max_bytes: int = 512 * 1024 * 1024
    # Required outputs of provisioning/setup, checked before execution.
    required_paths: list[str] = field(default_factory=list)
    # Reader workspace strategy: "role" (legacy per-role worktree) or
    # "commit_snapshot" (ZF-SPEC-005 commit-keyed shared read-only snapshot pool).
    reader_strategy: str = "role"  # role | commit_snapshot
    snapshot_max_retained: int = 8
    # Content-addressed read-only input bundles (e.g. untracked PRD dirs) frozen
    # once under state_dir and symlinked into every worktree to avoid N-way copies.
    frozen_input_dirs: list[str] = field(default_factory=list)
    # Reader checkout policy (Judge / Verify / Candidate Verify):
    # - auto (default): zero-checkout for pure-report Judge + reuse clean matching
    #   candidates/<pdd_id>/worktree for Candidate Verify; isolated detached
    #   worktree for task-level Verify/Review.
    # - reuse_if_idle: auto + also reuse clean idle writer worktree when HEAD == target.
    # - zero_checkout: 0 worktrees for all reader roles (read-only inspection via project_root).
    # - isolated: legacy per-reader detached worktree for every reader role.
    reader_checkout_mode: str = "auto"
    # Reader write-protection mode:
    # - hook (default): L0-a PreToolUse hook blocks source/worktree writes for reader roles.
    # - provider_readonly: hook + provider-native hard read-only sandbox on Codex
    #   (--sandbox read-only --ask-for-approval never --add-dir <state_dir>) and
    #   Claude Code (--disallowedTools Write Edit MultiEdit NotebookEdit).
    # - off: disable automatic reader sandbox guards.
    reader_sandbox: str = "hook"


@dataclass
class GitIsolationConfig:
    writer_branch_prefix: str = "worker"
    task_ref_prefix: str = "task"
    candidate_branch_prefix: str = "candidate"
    candidate_base_ref: str = "main"
    candidate_strategy: str = "cherry-pick"
    # local | optional | required | local_only.
    # This governs whether dev workers may/must publish task commits to a
    # remote. The default is local-first: a local commit is the evidence
    # contract, and remote publication is an operator/task override.
    remote_policy: str = "local"
    # "" = auto-resolve at ship time: scan main -> master -> create main
    # (ZF-E2E-PRDCTL-P0-2; explicit values are used as-is, created if absent).
    ship_target_branch: str = ""
    ship_candidate_strategy: str = "merge"
    ship_task_strategy: str = "cherry-pick"
    ship_final_command: str = ""
    # 2026-05-15 r-next backlog B-3: orchestrator auto-ship candidate when
    # candidate.integration.completed (quality passed) fires. Default off
    # so existing flows that rely on operator-triggered ship aren't surprised;
    # cangjie + autoresearch-driven runs set this true to close the
    # candidate→main loop without manual `git merge`.
    auto_ship_on_candidate_complete: bool = False
    # cj-min refactor: auto-ship the candidate after the TERMINAL gate
    # (judge.passed), not at candidate.integration.completed — which in the
    # fanout-writer topology fires BEFORE the candidate-level review→verify→judge
    # pass (R18 order: integration.completed ... review.approved, test.passed,
    # judge.passed). Shipping at integration would merge un-judged code. Default
    # off; the cj-min run sets this true with ship_target_branch=cj-min.
    auto_ship_on_judge_passed: bool = False
    # Design 219 continuous delivery landing pipeline & workbench guardrails
    landing_mode: str = "local_trunk"  # local_trunk | remote_pr
    landing_use_isolated_worktree: bool = False
    landing_require_reverify_on_drift: bool = True
    landing_queue_max_drift_retests: int = 3
    landing_queue_batch_merge_enabled: bool = False
    landing_queue_batch_max_size: int = 4
    allowed_agent_branch_patterns: list[str] = field(
        default_factory=lambda: ["worker/*", "task/*", "candidate/*", "feat/*", "fix/*"]
    )
    conflict_preflight_merge_tree_check: bool = True
    conflict_auto_resolve_low_risk: bool = False
    conflict_high_risk_path_globs: list[str] = field(
        default_factory=lambda: [
            "src/zf/core/events/**",
            "src/zf/core/task/schema.py",
            "src/zf/core/config/schema.py",
            "**/migrations/**",
        ]
    )
    cleanup_after_ship_enabled: bool = False
    cleanup_auto_archive_iteration: bool = False
    cleanup_prove_squash_rebase_equivalence: bool = True
    cleanup_keep_when: str = "uncommitted"
    worktree_bootstrap_shared_directories: list[str] = field(default_factory=list)
    worktree_bootstrap_copy_gitignored_files: list[str] = field(default_factory=list)
    remote_pr_match_head_commit: bool = True
    remote_pr_auto_detect_merge_queue: bool = True
    post_ship_unreviewed_reminder_hours: int = 24
    post_ship_security_check_on_merge: bool = False
    receipt_require_tested_sha_match: bool = True
    receipt_require_five_dim_merge_risk: bool = True
    receipt_block_credentialed_verify_on_fork_pr: bool = True
    takeover_lease_ttl_seconds: int = 7200
    active_kanban_soft_cap: int = 150
    projection_sqlite_cache: bool = True
    isolate_background_spend: bool = True
    abandoned_pr_inactivity_days: int = 7


@dataclass
class RuntimeSkillsConfig:
    pool: str = ".zf/skills"
    materialize: str = "copy"  # copy | symlink
    lock_file: str = ".zf/skills.lock.json"
    strict: bool = False


@dataclass
class RuntimeRunManagerResidentAgentConfig:
    enabled: bool = False
    transport: str = "tmux"
    instance_id: str = "run-manager"
    model: str = ""
    model_reasoning_effort: str = ""
    prompt_on_start: bool = True
    response_timeout_seconds: int = 600
    # shared: resident pane joins session.tmux_session.
    # dedicated: resident pane uses tmux_session or derives
    # "<session.tmux_session>-run-manager".
    session_mode: str = "shared"
    tmux_session: str = ""

    def __post_init__(self) -> None:
        if type(self.response_timeout_seconds) is not int or self.response_timeout_seconds <= 0:
            raise ValueError("resident_agent.response_timeout_seconds must be a positive integer")
        self.model_reasoning_effort = _normalize_model_reasoning_effort(
            self.model_reasoning_effort,
            owner="RuntimeRunManagerResidentAgentConfig",
        )


@dataclass
class RuntimeRunManagerReflectConfig:
    enabled: bool = False
    backend: str = ""
    timeout_seconds: int = 180


@dataclass
class RuntimeRunManagerSourceRepairConfig:
    publish_candidate: bool = False
    model: str = ""
    model_reasoning_effort: str = ""
    enabled: bool = False
    backend: str = ""
    mode: str = "isolated_worktree"
    branch_prefix: str = "self-repair/run-manager"
    apply_policy: str = "proposal_only"
    restart_policy: str = "never_during_active_run"
    restart_boundary: str = "terminal_or_operator_approved_checkpoint"
    replay_before_restart: bool = True
    require_recovery_authorization: bool = False
    allow_paths: list[str] = field(default_factory=lambda: [
        "src/zf/**",
        "tests/**",
        "docs/**",
    ])
    deny_paths: list[str] = field(default_factory=lambda: [
        ".env",
        "**/events.jsonl",
        "**/kanban.json",
        "**/session.yaml",
    ])


@dataclass
class RuntimeRecoveryAuthorization:
    approval_ref: str
    max_reader_rebuilds_per_run: int = 0
    max_checkpoint_restarts_per_run: int = 0
    safe_resume_actions: list[str] = field(default_factory=list)


@dataclass
class RuntimeRunManagerConfig:
    backend: str = ""
    reflect: RuntimeRunManagerReflectConfig = field(
        default_factory=RuntimeRunManagerReflectConfig,
    )
    resident_agent: RuntimeRunManagerResidentAgentConfig = field(
        default_factory=RuntimeRunManagerResidentAgentConfig,
    )
    source_repair: RuntimeRunManagerSourceRepairConfig = field(
        default_factory=RuntimeRunManagerSourceRepairConfig,
    )
    recovery_authorization: RuntimeRecoveryAuthorization | None = None


@dataclass
class RuntimeAutoresearchResidentConfig:
    on_parent_terminal: str = "preserve"
    enabled: bool = False
    interval_seconds: float = 10.0
    max_actions_per_tick: int = 1
    worktree_root: str = "/tmp/zaofu-autoresearch-resident/worktrees"
    output_root: str = ""
    self_repair_consumer: bool = False
    self_repair_spawn: bool = False
    self_repair_backend: str = ""


@dataclass
class RuntimeEvolutionConfig:
    """Policy for evidence-bound, unattended low-risk evolution campaigns."""

    enabled: bool = False
    mode: str = "evaluate_only"
    backend: str = ""
    model: str = ""
    model_reasoning_effort: str = ""
    trial_repetitions: int = 2
    trial_timeout_seconds: int = 300
    lease_seconds: int = 600
    max_trial_attempts: int = 2
    max_actions_per_tick: int = 4
    max_cost_usd: float = 2.0
    max_tokens: int = 50_000
    sealed_root: str = ""
    access_token_env: str = "ZF_EVOLUTION_EVALUATOR_TOKEN"
    auto_asset_kinds: list[str] = field(default_factory=lambda: [
        "memory_entry",
        "runbook",
        "regression_fixture",
    ])

    def __post_init__(self) -> None:
        self.model_reasoning_effort = _normalize_model_reasoning_effort(
            self.model_reasoning_effort,
            owner="RuntimeEvolutionConfig",
        )


@dataclass
class ExecutionRouteConfig:
    """One pre-approved task-time provider execution route."""

    id: str = ""
    roles: list[str] = field(default_factory=list)
    flow_kinds: list[str] = field(default_factory=list)
    backend: str = ""
    model: str = ""
    model_reasoning_effort: str = ""
    execution_profile: str = ""
    provider_session: ProviderSessionConfig | None = None
    automatic_triggers: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.model_reasoning_effort = _normalize_model_reasoning_effort(
            self.model_reasoning_effort,
            owner=f"ExecutionRouteConfig(id={self.id!r})",
        )


@dataclass
class RuntimeExecutionRoutingConfig:
    """Bounded application policy for task-scoped execution routes."""

    enabled: bool = False
    max_switches_per_task: int = 1
    semantic_triage_attempt: int = 3
    routes: list[ExecutionRouteConfig] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0 <= self.max_switches_per_task <= 3:
            raise ValueError(
                "RuntimeExecutionRoutingConfig.max_switches_per_task must be "
                "between 0 and 3"
            )
        if self.semantic_triage_attempt < 1:
            raise ValueError(
                "RuntimeExecutionRoutingConfig.semantic_triage_attempt must be >= 1"
            )


@dataclass
class RuntimeFeishuInboundConfig:
    enabled: bool = False
    # Only the long-connection bridge is productized as a zf start sidecar.
    mode: str = "bridge"
    debounce_ms: int = 600
    require_routing: bool = True
    # Non-empty = per-sender allowlist: inbound messages from other senders
    # are dropped with a `feishu.inbound.sender_blocked` audit event.
    allowed_senders: list[str] = field(default_factory=list)


@dataclass
class RuntimeFeishuProjectionConfig:
    enabled: bool = False
    backend: str = "lark-cli"
    auto_create_target: bool = False
    base_name: str = ""
    table_name: str = "Kanban"
    time_zone: str = "Asia/Shanghai"
    poll_interval_seconds: float = 2.0
    reconcile_interval_seconds: float = 3600.0
    include_archive_days: int = 30
    max_actions_per_tick: int = 20


@dataclass
class RuntimeWebTerminalConfig:
    """Default-on Web PTY surface backed by an operator-installed Herdr binary."""

    enabled: bool = True
    backend: str = "herdr"
    herdr_binary: str = "herdr"
    minimum_herdr_version: str = "0.8.0"
    allowed_origins: list[str] = field(default_factory=list)
    max_sessions: int = 8
    max_attachments_per_session: int = 8
    max_cols: int = 400
    max_rows: int = 200
    max_input_bytes: int = 64 * 1024
    max_frame_bytes: int = 4 * 1024 * 1024
    bridge_queue_frames: int = 64
    bridge_queue_bytes: int = 8 * 1024 * 1024
    ticket_ttl_seconds: int = 30
    provider_start_timeout_seconds: int = 60
    allow_takeover: bool = True



@dataclass
class RuntimeProviderHomeConfig:
    """Shared Provider Home mode across roles (Codex & Claude Code)."""

    mode: str = "legacy_private"  # legacy_private | user_shared | service_shared
    service_codex_home: str = ""
    service_claude_config_dir: str = ""


@dataclass
class ProviderRecoveryConfig:
    auto_resume_quota: bool = False
    account_aliases: dict[str, str] = field(default_factory=dict)


@dataclass
class RuntimeConfig:
    durable_mailbox: DurableMailboxConfig = field(default_factory=DurableMailboxConfig)
    host_watchdog_seconds: float = 0.0  # opt-in external main-loop watchdog
    host_verification: HostVerificationConfig = field(default_factory=HostVerificationConfig)
    reader_browser: ReaderBrowserConfig = field(default_factory=ReaderBrowserConfig)
    browser_recovery: BrowserRecoveryConfig = field(default_factory=BrowserRecoveryConfig)
    execution_preflight: ExecutionPreflightConfig = field(default_factory=ExecutionPreflightConfig)
    task_publication: TaskPublicationConfig = field(default_factory=TaskPublicationConfig)
    workdirs: WorkdirConfig = field(default_factory=WorkdirConfig)
    provider_home: RuntimeProviderHomeConfig = field(default_factory=RuntimeProviderHomeConfig)
    git: GitIsolationConfig = field(default_factory=GitIsolationConfig)
    skills: RuntimeSkillsConfig = field(default_factory=RuntimeSkillsConfig)
    run_manager: RuntimeRunManagerConfig = field(
        default_factory=RuntimeRunManagerConfig,
    )
    autoresearch_resident: RuntimeAutoresearchResidentConfig = field(
        default_factory=RuntimeAutoresearchResidentConfig,
    )
    evolution: RuntimeEvolutionConfig = field(
        default_factory=RuntimeEvolutionConfig,
    )
    execution_routing: RuntimeExecutionRoutingConfig = field(
        default_factory=RuntimeExecutionRoutingConfig,
    )
    feishu_inbound: RuntimeFeishuInboundConfig = field(
        default_factory=RuntimeFeishuInboundConfig,
    )
    feishu_projection: RuntimeFeishuProjectionConfig = field(
        default_factory=RuntimeFeishuProjectionConfig,
    )
    web_terminal: RuntimeWebTerminalConfig = field(
        default_factory=RuntimeWebTerminalConfig,
    )
    provider_recovery: ProviderRecoveryConfig = field(default_factory=ProviderRecoveryConfig)


@dataclass
class OpenClawRemoteBindingConfig:
    id: str = ""
    mode: str = "remote_gateway"
    base_url: str = ""
    token_env: str = ""
    default_workspace_policy: str = "isolated"
    tool_profile: str = "safe"
    timeout_seconds: float = 120.0
    provision_agent: bool = False


@dataclass
class OpenClawProviderConfig:
    default_binding: str = ""
    bindings: dict[str, OpenClawRemoteBindingConfig] = field(default_factory=dict)


@dataclass
class ProvidersConfig:
    openclaw: OpenClawProviderConfig = field(default_factory=OpenClawProviderConfig)


@dataclass
class OpenClawFeishuBridgeZaofuConfig:
    channel_id: str = ""
    thread_id: str = "main"


@dataclass
class OpenClawFeishuBridgeOpenClawConfig:
    provider_binding_id: str = ""
    account_id: str = "default"
    agent_id: str = "zaofu-bridge"


@dataclass
class OpenClawFeishuBridgeFeishuConfig:
    chat_id: str = ""
    target: str = ""


@dataclass
class OpenClawFeishuBridgeOutboundConfig:
    enabled: bool = True
    include_event_types: list[str] = field(
        default_factory=lambda: ["channel.message.posted"]
    )
    exclude_roles: list[str] = field(default_factory=lambda: ["system"])
    reply_to_inbound_source: bool = True


@dataclass
class OpenClawFeishuBridgeInboundConfig:
    enabled: bool = False
    require_prefix: str = "/zf"
    require_mention: bool = True
    accept_plain_text: bool = False
    allowed_chat_ids: list[str] = field(default_factory=list)
    payload_dir: str = ""
    server_token_env: str = "ZF_OPENCLAW_FEISHU_INBOUND_TOKEN"


@dataclass
class OpenClawFeishuBridgeBindingConfig:
    id: str = ""
    zaofu: OpenClawFeishuBridgeZaofuConfig = field(
        default_factory=OpenClawFeishuBridgeZaofuConfig
    )
    openclaw: OpenClawFeishuBridgeOpenClawConfig = field(
        default_factory=OpenClawFeishuBridgeOpenClawConfig
    )
    feishu: OpenClawFeishuBridgeFeishuConfig = field(
        default_factory=OpenClawFeishuBridgeFeishuConfig
    )
    mode: str = "interactive"
    outbound: OpenClawFeishuBridgeOutboundConfig = field(
        default_factory=OpenClawFeishuBridgeOutboundConfig
    )
    inbound: OpenClawFeishuBridgeInboundConfig = field(
        default_factory=OpenClawFeishuBridgeInboundConfig
    )


@dataclass
class OpenClawFeishuBridgeConfig:
    enabled: bool = False
    default_binding: str = ""
    bindings: dict[str, OpenClawFeishuBridgeBindingConfig] = field(
        default_factory=dict
    )


@dataclass
class FeishuIdentityUserConfig:
    """One Feishu principal → ZaoFu operator + auth level mapping entry."""

    operator: str = ""
    level: str = "viewer"  # viewer | operator | approver


@dataclass
class FeishuIdentityConfig:
    """Trust model for inbound Feishu callbacks (backlog feishu-B).

    Lives in the control plane (zf.yaml) alongside the kernel trust model:
    granting a Feishu user APPROVER is a privilege grant, so it belongs here,
    not in a scattered runtime file. Disabled by default → fail-closed: with no
    mapping every principal is an unmapped VIEWER and all mutations are denied.
    """

    enabled: bool = False
    verification_token_env: str = "ZF_FEISHU_VERIFICATION_TOKEN"
    replay_window_seconds: int = 300
    users: dict[str, FeishuIdentityUserConfig] = field(default_factory=dict)
    # feishu-A2 signed action tokens: bind a card button to its exact
    # (action, target, chat, expiry, nonce) so it can't be forged, replayed,
    # or repurposed even by an authorized principal. Separate HMAC key from the
    # Feishu verification token. require_signed_actions stays False for compat
    # (in-flight unsigned cards still work); flip True once cards have rotated.
    action_token_secret_env: str = "ZF_FEISHU_ACTION_TOKEN_SECRET"
    action_token_ttl_seconds: int = 86400
    require_signed_actions: bool = False


@dataclass
class FeishuRouteConfig:
    """Bind one Feishu chat to a ZaoFu target (doc 98 §4).

    target=channel → route to channel_id, default_member replies unless an
    @mention overrides; target=kanban_agent → Kanban Agent bridge;
    target=run_manager → resident Run Manager Agent bridge; target=worker →
    bridge an EXISTING worker session (no new tmux).
    """

    target: str = "channel"  # channel | kanban_agent | run_manager | worker | agent
    channel_id: str = ""
    default_member: str = ""
    worker_session_id: str = ""
    # target=agent (P0-2 lightweight direct-bind, doc 98 §10): a Feishu chat binds
    # directly to a coding agent + codebase, no channel/member to create.
    backend: str = ""   # claude-code | codex | ...
    cwd: str = ""       # codebase the agent works on
    permission_profile: str = "read_only"
    dangerous_ack: bool = False
    allowed_senders: list[str] = field(default_factory=list)


@dataclass
class FeishuProjectGroupConfig:
    """Opt-in desired topology for one project-owned Feishu collaboration chat.

    The config expresses intent only.  The resolved ``chat_id`` and membership
    verification are runtime state in ``project.state_dir`` so a recreated chat
    never mutates the control plane or a workspace registry's descriptor data.
    """

    enabled: bool = False
    auto_provision: bool = False
    binding_id: str = "project-collaboration"
    group_kind: str = "collaboration"
    name_template: str = "ZaoFu - {project_name}"
    owner_open_id_env: str = "ZF_FEISHU_PROVISIONER_OWNER_OPEN_ID"
    provisioner_purpose: str = "run_manager"
    bot_purposes: list[str] = field(
        default_factory=lambda: ["kanban_agent", "run_manager"]
    )
    primary_responder: str = "kanban_agent"
    channel_id: str = "zaofu"


@dataclass
class IntegrationsConfig:
    openclaw_feishu_bridge: OpenClawFeishuBridgeConfig = field(
        default_factory=OpenClawFeishuBridgeConfig
    )
    feishu_identity: FeishuIdentityConfig = field(
        default_factory=FeishuIdentityConfig
    )
    feishu_project_group: FeishuProjectGroupConfig = field(
        default_factory=FeishuProjectGroupConfig
    )
    # doc 98 §4: chat_id → route. Unmapped chat = no route (caller drops).
    feishu_routing: dict[str, FeishuRouteConfig] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelAgentProfileConfig:
    """Project-owned semantic identity for one Channel agent."""

    revision: int = 1
    persona: str = ""
    display_name: str = ""
    channel_role: str = ""
    provider: str = ""
    backend: str = ""
    model: str = ""
    role_context_ref: str = ""
    skill_refs: list[str] = field(default_factory=list)
    visibility_ceiling: str = "minimal"
    permission_ceiling: str = "read_only"
    lifecycle: str = "persistent"

    def __post_init__(self) -> None:
        if self.revision < 1:
            raise ValueError("channel agent profile revision must be >= 1")
        if self.lifecycle not in {"persistent", "turn", "ephemeral"}:
            raise ValueError(
                "channel agent profile lifecycle must be persistent, turn, "
                "or ephemeral"
            )


DEFAULT_CHANNEL_SEMANTIC_SOURCE_CHARS = 2_000_000
MAX_CHANNEL_SEMANTIC_SOURCE_CHARS = 10_000_000


@dataclass
class ChannelConfig:
    """Project-level Channel product configuration."""

    agent_profiles: dict[str, ChannelAgentProfileConfig] = field(
        default_factory=dict
    )
    semantic_source_max_chars: int = DEFAULT_CHANNEL_SEMANTIC_SOURCE_CHARS
    codex_context_window_tokens: int = 0  # 0 preserves the provider's model default.
    provider_timeout_seconds: int = 0  # 0 preserves the existing runtime default.
    codex_model: str = ""  # Empty preserves the provider default; member model takes precedence.
    codex_reasoning_effort: str = ""
    skill_guidance_policy: str = "full"

    def __post_init__(self) -> None:
        if self.skill_guidance_policy not in ("full", "phase-v1", "phase-v2"):
            raise ValueError("channel.skill_guidance_policy must be full, phase-v1 or phase-v2")
        if (not isinstance(self.codex_model, str) or len(self.codex_model) > 200
                or any(char.isspace() for char in self.codex_model)):
            raise ValueError("channel.codex_model must be a model identifier without whitespace")
        if not isinstance(self.codex_reasoning_effort, str) or self.codex_reasoning_effort not in {"", "none", "minimal", "low", "medium", "high", "xhigh"}:
            raise ValueError("channel.codex_reasoning_effort must be empty, none, minimal, low, medium, high or xhigh")
        if (
            type(self.semantic_source_max_chars) is not int
            or not 1 <= self.semantic_source_max_chars <= MAX_CHANNEL_SEMANTIC_SOURCE_CHARS
        ):
            raise ValueError(
                "channel.semantic_source_max_chars must be an integer between 1 and "
                f"{MAX_CHANNEL_SEMANTIC_SOURCE_CHARS}"
            )
        if type(self.codex_context_window_tokens) is not int or not 0 <= self.codex_context_window_tokens <= 1_000_000:
            raise ValueError("channel.codex_context_window_tokens must be an integer between 0 and 1000000")
        if type(self.provider_timeout_seconds) is not int or not 0 <= self.provider_timeout_seconds <= 7200:
            raise ValueError("channel.provider_timeout_seconds must be an integer between 0 and 7200")


@dataclass
class AutopilotScheduleConfig:
    id: str = ""
    interval: str = "24h"
    action: str = "triage"


@dataclass
class AutopilotConfig:
    enabled: bool = False
    mode: str = "proposal_only"
    stale_after_hours: float = 24.0
    failed_event_window_hours: float = 72.0
    schedules: list[AutopilotScheduleConfig] = field(default_factory=list)


@dataclass
class AutoresearchTriggerPolicyConfig:
    enabled: bool = True
    mode: str = "supervised"  # off | manual | supervised | continuous
    repair_mode: str = "proposal_only"  # proposal_only | bounded_repair
    self_repair_backend: str = ""
    eligible_failure_classes: list[str] = field(default_factory=list)
    severity_min: str = "high"
    cooldown_minutes: int = 30
    max_triggers_per_hour: int = 2
    max_daily_runs: int = 5


@dataclass
class AutoresearchConfig:
    trigger_policy: AutoresearchTriggerPolicyConfig = field(
        default_factory=AutoresearchTriggerPolicyConfig
    )


@dataclass
class SkillSourceConfig:
    name: str = ""
    path: str = ""
    mode: str = "readonly"


@dataclass
class EventSigningConfig:
    """P2.1 — opt-in HMAC signing for events.jsonl.

    enabled=True requires the env var named in `secret_env` to hold a
    non-empty secret. start.py reads it and constructs an EventSigner,
    which EventLog uses to sign every appended event. Verification on
    read is automatic when EventLog has a signer.

    ``allow_unsigned_fallback`` controls what happens when signing is
    enabled but the secret is missing. Default False is fail-closed:
    misconfiguration aborts start/emit/hook-recv rather than silently
    downgrading to unsigned events. Set True only for legacy projects
    that still need the old warn-and-continue behavior; the factory
    prints a warning and returns an unsigned EventLog in that explicit mode.
    """
    enabled: bool = False
    secret_env: str = "ZF_EVENT_SECRET"
    allow_unsigned_fallback: bool = False


@dataclass
class SecurityConfig:
    event_signing: EventSigningConfig = field(default_factory=EventSigningConfig)


@dataclass
class SafetyConfig:
    tool_closure_enabled: bool = True


@dataclass
class GoalConfig:
    """133/G 批 goal 回路(灰度,默认全关 = 现行为零回归)。"""

    enabled: bool = False
    max_rescans: int = 5
    idle_progress_ticks: int = 3
    # U2:rework cap 指纹计数(同 findings 指纹才 +1;含驳回有效性前置)
    rework_fingerprint: bool = False
    quiescent_after_escalate: bool = True
    # 批B:lane 微环(拒收→活会话续改,不换代不重派)
    micro_loop: bool = False


@dataclass
class CostConfig:
    """Provider pricing and accounting route configuration."""

    pricing_catalog_url: str = ""
    pricing_refresh_ttl_seconds: int = 86_400
    pricing_refresh_timeout_seconds: float = 10.0
    backend_accounting_modes: dict[str, str] = field(default_factory=dict)


@dataclass
class ProviderTelemetryConfig:
    """Opt-in provider-native telemetry profile; values remain in env only."""

    mode: str = "off"  # off | managed | host_managed
    profile_id: str = "zaofu-managed-v1"
    endpoint_env: str = ""
    enable_traces: bool = False


@dataclass
class OperationsMetricsConfig:
    """Prometheus exposure is opt-in and token-gated when enabled."""

    enabled: bool = False
    access_token_env: str = ""


@dataclass
class RuntimeLogsConfig:
    enabled: bool = True


@dataclass
class OtlpExporterConfig:
    """Optional OTLP HTTP exporter; credentials stay in environment variables."""

    enabled: bool = False
    endpoint_env: str = ""
    headers_env: str = ""
    interval_seconds: float = 15.0
    request_timeout_seconds: float = 3.0
    batch_size: int = 64
    retry_initial_seconds: float = 5.0
    retry_max_seconds: float = 300.0
    healthy_sample_rate: float = 0.1


@dataclass
class ObservabilityAlertConfig:
    """Projection-only alerting; it cannot change workflow state or verdicts."""

    enabled: bool = False
    cooldown_seconds: float = 300.0


@dataclass
class ObservabilityConfig:
    controller: ControllerObservationConfig = field(default_factory=ControllerObservationConfig)
    provider_telemetry: ProviderTelemetryConfig = field(
        default_factory=ProviderTelemetryConfig
    )
    metrics: OperationsMetricsConfig = field(default_factory=OperationsMetricsConfig)
    runtime_logs: RuntimeLogsConfig = field(default_factory=RuntimeLogsConfig)
    otlp_exporter: OtlpExporterConfig = field(default_factory=OtlpExporterConfig)
    alerts: ObservabilityAlertConfig = field(
        default_factory=ObservabilityAlertConfig
    )
    workflow_session_excerpts: bool = False


@dataclass
class ZfConfig:
    version: str = "1.0"
    preset: str = ""
    project: ProjectConfig = field(default_factory=ProjectConfig)
    session: SessionConfig = field(default_factory=SessionConfig)
    orchestrator: OrchestratorConfig = field(default_factory=OrchestratorConfig)
    constraints: ConstraintsConfig = field(default_factory=ConstraintsConfig)
    workflow: WorkflowConfig = field(default_factory=WorkflowConfig)
    roles: list[RoleConfig] = field(default_factory=list)
    stage_labels: dict[str, str] = field(default_factory=dict)
    quality_gates: dict[str, QualityGateConfig] = field(default_factory=dict)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    # LH-2: rule-based SemanticDiscriminator opt-in.
    verification: VerificationConfig = field(default_factory=VerificationConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    providers: ProvidersConfig = field(default_factory=ProvidersConfig)
    integrations: IntegrationsConfig = field(default_factory=IntegrationsConfig)
    channel: ChannelConfig = field(default_factory=ChannelConfig)
    autopilot: AutopilotConfig = field(default_factory=AutopilotConfig)
    autoresearch: AutoresearchConfig = field(default_factory=AutoresearchConfig)
    skill_sources: list[SkillSourceConfig] = field(default_factory=list)
    cost: CostConfig = field(default_factory=CostConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    # G-COST-BLOCK-1: global hard cost cap. None = no cap.
    global_budget_usd: float | None = None
    # Global kill switch for dispatch-time hard budget enforcement.
    # Cost tracking still records usage when disabled.
    budget_enforcement_enabled: bool = True
    # P0-8(审计 D9):tracker 读失败时的档位。默认 False 维持历史
    # fail-open(读失败按 $0 放行);True 时读失败按超额熔断——
    # "瞄具黑屏就停火",不再盲开。
    budget_fail_closed: bool = False
    goal: GoalConfig = field(default_factory=GoalConfig)

    def __post_init__(self) -> None:
        # G-INST-2: expand replicas into independent RoleConfig instances.
        # Each expanded instance has replicas=1 and a unique instance_id
        # like "dev-1" / "dev-2" / "dev-3". Idempotent: running this again
        # on already-expanded roles (replicas all == 1) is a no-op.
        #
        # P0-REPLICA-FIELDS-01: rebuild kwargs via dataclasses.fields()
        # so every RoleConfig field is auto-inherited. The previous
        # hand-written whitelist silently dropped 8 runtime-consumed
        # fields (plugins/skills/agent/max_rework_attempts/orphan_*/
        # drain_hold_seconds), causing replicas to behave unlike the
        # YAML they came from. Override only the 4 fields that must
        # change per replica; shallow-copy list fields so replicas
        # don't share mutable references.
        _OVERRIDABLE = {"backend", "backends", "instance_id", "replicas"}
        expanded: list[RoleConfig] = []
        for role in self.roles:
            if role.replicas <= 1:
                expanded.append(role)
                continue
            for i in range(1, role.replicas + 1):
                # B-MIXEDBACKEND-01: per-replica backend override when
                # role.backends is populated; otherwise the whole pool
                # shares role.backend (legacy behavior).
                per_replica_backend = (
                    role.backends[i - 1] if role.backends else role.backend
                )
                overrides: dict[str, object] = {
                    "backend": per_replica_backend,
                    "backends": [],
                    "instance_id": f"{role.name}-{i}",
                    "replicas": 1,
                }
                init_kwargs: dict[str, object] = {}
                for f in fields(role):
                    if f.name in _OVERRIDABLE:
                        init_kwargs[f.name] = overrides[f.name]
                    else:
                        val = getattr(role, f.name)
                        init_kwargs[f.name] = (
                            list(val) if isinstance(val, list) else val
                        )
                expanded.append(RoleConfig(**init_kwargs))
        self.roles = expanded
