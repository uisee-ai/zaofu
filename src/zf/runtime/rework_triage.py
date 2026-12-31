"""Deterministic classification before routing a failure to rework."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from zf.core.events.model import ZfEvent
from zf.runtime.execution_context_failure import execution_context_failure


# PREREQ-B (2026-05-18, doc 40 §6 I57): single source of truth via
# WorkflowEventSets.baseline(). Previously a separate hardcoded
# frozenset literal here — kept identical, but adding a new rework
# trigger now requires editing only WorkflowEventSets.baseline() in
# zf.core.workflow.topology.
from zf.core.workflow.topology import WorkflowEventSets

REWORK_TRIAGE_TRIGGER_EVENTS: frozenset[str] = (
    WorkflowEventSets.baseline().rework_triage_trigger_events
)

REWORK_RETRY_CLASSIFICATIONS: frozenset[str] = frozenset({
    "product_issue",
    "design_issue",
    "yaml_routing",
    # #U fix: arch redesigns plan after phase_gate_violation,
    # then retry the original vertical. Retry counter advances
    # so 4-level cap still bounds runaway.
    "phase_gate_violation",
})


# EVAL-FAILURE-TAXONOMY-001 (doc 43 §2.2): 7-category failure taxonomy
# keyed by task.failure_reason. Splits failures into:
#
# **infra** (auto-retry eligible — kernel can retry without operator):
#   transport_failed / worker_stuck / provider_timeout / runtime_offline
# **content** (agent output quality — needs review of prompt / spec):
#   product_issue / design_issue / yaml_routing / review_rejected_content /
#   test_failed_real / agent_error / scope_violation
# **terminal** (poisoned session — must escalate, never retry):
#   iteration_limit / agent_fallback_message / api_invalid_request
#
# ``retryable`` derives directly from the classification's bucket.
# ``is_terminal`` is True only for the 3 terminal classifications.
INFRA_CLASSIFICATIONS: frozenset[str] = frozenset({
    "transport_failed",
    "worker_stuck",
    "provider_timeout",
    "runtime_offline",
})

TERMINAL_CLASSIFICATIONS: frozenset[str] = frozenset({
    "iteration_limit",
    "agent_fallback_message",
    "api_invalid_request",
})

CONTENT_CLASSIFICATIONS: frozenset[str] = frozenset({
    "product_issue",
    "design_issue",
    "yaml_routing",
    "review_rejected_content",
    "test_failed_real",
    "agent_error",
    "scope_violation",
    # #U fix (TR-TRIAGE-PHASE-GATE-001, cangjie 2026-05-22 r3 P0V06):
    # plan-level phase gate order violation (e.g. P1 ship before P0
    # RED gate established). Same bucket as design_issue — needs arch
    # redesign, not dev rework.
    "phase_gate_violation",
})


def derive_retryable(classification: str) -> bool:
    """Return True iff classification is in the infra bucket (auto-retry)."""
    return classification in INFRA_CLASSIFICATIONS


def derive_is_terminal(classification: str) -> bool:
    """Return True iff classification is in the terminal bucket
    (poisoned session — never retry)."""
    return classification in TERMINAL_CLASSIFICATIONS


def derive_taxonomy_bucket(classification: str) -> str:
    """Return 'infra' | 'content' | 'terminal' | 'unknown'."""
    if classification in INFRA_CLASSIFICATIONS:
        return "infra"
    if classification in TERMINAL_CLASSIFICATIONS:
        return "terminal"
    if classification in CONTENT_CLASSIFICATIONS:
        return "content"
    return "unknown"


def is_plan_level_task_contract_blocker(event: ZfEvent) -> bool:
    """Whether a task-local blocker carries enough evidence to re-plan.

    This is deliberately narrower than free-form ``dev.blocked``. External
    dependencies and unexplained failures still require owner attention; only
    an explicit contract/upstream scope diagnosis with replayable evidence is
    promoted into the existing candidate replan path.
    """
    if event.type != "dev.blocked":
        return False
    payload = event.payload if isinstance(event.payload, dict) else {}
    failure_class = str(payload.get("failure_class") or "").strip().lower()
    blocker_kind = str(payload.get("blocker_kind") or "").strip().lower()
    if execution_context_failure(payload):
        return False
    if failure_class == "host_publication_required":
        return False
    semantic_kind = (
        failure_class in {
            "task_contract_unsatisfiable",
            "upstream_contract_gap",
            "scope_contract_gap",
        }
        or blocker_kind in {
            "task_contract_unsatisfiable",
            "upstream_contract_gap",
            "scope_contract_gap",
        }
    )
    evidence = payload.get("evidence_refs")
    has_evidence = isinstance(evidence, list) and any(
        str(item or "").strip() for item in evidence
    )
    reason = str(payload.get("reason") or payload.get("summary") or "").strip()
    # Canonical result adapters preserve the worker's reason as ``summary``
    # but older implementation-result profiles do not carry failure_class.
    # Accept only explicit scope-boundary language so an ordinary free-form
    # ``dev.blocked`` cannot silently promote itself into semantic replan.
    if not semantic_kind and reason:
        normalized_reason = reason.lower()
        semantic_kind = _contains_any(
            normalized_reason,
            _TASK_CONTRACT_SCOPE_BLOCKER_MARKERS,
        )
    if semantic_kind and has_evidence and bool(reason):
        return True
    return _legacy_typed_scope_blocker(payload)


def _legacy_typed_scope_blocker(payload: dict[str, Any]) -> bool:
    """Recognize admitted pre-metadata implementation blockers.

    Older ``implementation-result.v1`` templates did not expose
    ``failure_class`` or ``blocker_kind``. Keep replay compatible only when
    the admitted self-check has a blocked acceptance row, durable evidence,
    a known gap, and an explicit upstream/allowed-scope diagnosis.
    """

    self_check = payload.get("impl_self_check")
    if not isinstance(self_check, dict):
        return False
    rows = self_check.get("acceptance_results")
    if not isinstance(rows, list):
        return False
    blocked_rows = [
        row for row in rows
        if isinstance(row, dict)
        and str(row.get("status") or "").strip().lower() == "blocked"
    ]
    if not blocked_rows:
        return False
    known_gaps = payload.get("known_gaps")
    if not isinstance(known_gaps, list) or not any(
        str(item or "").strip() for item in known_gaps
    ):
        return False
    evidence_refs = list(payload.get("evidence_refs") or [])
    for row in blocked_rows:
        evidence_refs.extend(row.get("evidence_refs") or [])
    if not any(str(item or "").strip() for item in evidence_refs):
        return False
    diagnosis = _payload_text({
        "summary": payload.get("summary") or payload.get("reason") or "",
        "known_gaps": known_gaps,
        "blocked_results": blocked_rows,
    })
    english_scope = (
        "outside this task" in diagnosis
        or "outside the task" in diagnosis
        or "outside task scope" in diagnosis
        or (
            "upstream" in diagnosis
            and ("allowed path" in diagnosis or "task scope" in diagnosis)
        )
    )
    chinese_scope = (
        ("上游" in diagnosis or "任务契约" in diagnosis)
        and ("范围外" in diagnosis or "超出" in diagnosis or "不在" in diagnosis)
    )
    return english_scope or chinese_scope


@dataclass(frozen=True)
class ReworkTriageResult:
    classification: str
    gate_rule: str
    suspected_owner: str
    recommended_action: str
    should_increment_retry: bool
    notes: str = ""
    # EVAL-FAILURE-TAXONOMY-001 fields. Derived from classification when
    # not set explicitly. Frozen-safe default via field().
    retryable: bool = False
    is_terminal: bool = False
    taxonomy_bucket: str = ""

    def __post_init__(self) -> None:
        # Derive taxonomy fields from classification when callers leave
        # them at default. Use object.__setattr__ because the dataclass
        # is frozen.
        if not self.taxonomy_bucket:
            object.__setattr__(
                self, "taxonomy_bucket",
                derive_taxonomy_bucket(self.classification),
            )
        if not self.retryable:
            object.__setattr__(
                self, "retryable", derive_retryable(self.classification),
            )
        if not self.is_terminal:
            object.__setattr__(
                self, "is_terminal", derive_is_terminal(self.classification),
            )

    def to_payload(self, event: ZfEvent) -> dict[str, Any]:
        return {
            "task_id": event.task_id or "",
            "failed_event_id": event.id,
            "failed_event_type": event.type,
            "classification": self.classification,
            "gate_rule": self.gate_rule,
            "suspected_owner": self.suspected_owner,
            "recommended_action": self.recommended_action,
            "should_increment_retry": self.should_increment_retry,
            "notes": self.notes,
            # EVAL-FAILURE-TAXONOMY-001 surfaces:
            "retryable": self.retryable,
            "is_terminal": self.is_terminal,
            "taxonomy_bucket": self.taxonomy_bucket,
        }


def classify_rework_trigger(
    event: ZfEvent,
    config: Any = None,
    *,
    evidence_events: list[ZfEvent] | None = None,
) -> ReworkTriageResult:
    """Classify a failure event before product rework is requested.

    This is intentionally deterministic and conservative. LLM/autoresearch can
    add explanation later, but retry accounting and dispatch routing need a
    stable fallback that works without another agent turn.

    Producer-owned ``failure_class`` is evaluated before event-type routing;
    this prevents one broad ``integration.failed`` YAML route from masking an
    environment/dependency fact. Without a structured class,
    ``config.workflow.rework_routing[event.type]`` remains authoritative over
    text heuristics.
    Without this priority, ``gate.failed`` from critic was getting caught by
    the ``_evidence_gap`` heuristic (because critic's risks/fix_items text
    contains words like "missing" or "artifact_refs") and routed back to
    critic for evidence reissue, ignoring the yaml's explicit ``arch``
    target. This makes the yaml ``rework_routing`` actually authoritative.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    text = _payload_text(payload)
    failed_d = _failed_d(payload)
    gate = _gate_rule(payload, failed_d)

    # An evidenced kernel admission failure needs protocol diagnosis, even
    # when an older worker briefing labels every blocker a design issue.
    # This does not assert a source bug or authorize accepting a stale result.
    refs = payload.get("evidence_refs") or []
    ref_ids = {
        str(ref).removeprefix("event:").rsplit("#", 1)[-1]
        for ref in refs if isinstance(ref, str)
    }
    if any(
        candidate.id in ref_ids
        and candidate.type == "workflow.call.result.invalid"
        and candidate.origin == "kernel"
        and candidate.task_id == event.task_id
        for candidate in evidence_events or []
    ):
        return _result(
            "harness_rule_issue", "result_admission", "harness",
            "suspend_for_harness_fix", "referenced kernel result admission requires diagnosis",
        )

    explicit_failure_class = str(payload.get("failure_class") or "").strip()
    if explicit_failure_class == "host_publication_required":
        return _result(
            "unknown", "host_publication", "run_manager", "request_diagnosis",
            "host publication requires the configured finite path authorization and an exact receipt; "
            "it is not a product or Plan failure",
        )
    if explicit_failure_class == "reader_execution_failure":
        return _result(
            "unknown", "input_delivery", "run_manager", "request_diagnosis",
            "reader execution did not complete; diagnose the fixed inputs before "
            "controlled retry, without inferring a product or manual-evidence failure",
        )
    agent_diagnosis = getattr(
        getattr(getattr(config, "workflow", None), "orchestration", None),
        "normal_frontier_owner", "",
    ) == "wrc"
    if agent_diagnosis and explicit_failure_class in {"unknown", "ambiguous", "candidate_integration_conflict"}:
        return _result(
            "unknown", gate or event.type, "run_manager", "request_diagnosis",
            "the observed failure does not establish its root cause or a plan change",
        )
    context_failure = execution_context_failure(payload)
    if context_failure:
        return _result(
            "harness_rule_issue",
            context_failure,
            "harness",
            "suspend_for_harness_fix",
            "typed execution blocker requires context repair and validation "
            "before controlled retry; it does not establish a product plan gap",
        )
    if explicit_failure_class in {
        "candidate_environment_setup_failed",
        "candidate_dependency_missing",
    }:
        return _result(
            "environment_issue",
            gate or "candidate_environment",
            "operator",
            "recover_environment",
            f"producer classified candidate failure as {explicit_failure_class}",
        )
    if explicit_failure_class == "candidate_integration_conflict":
        return _result(
            "design_issue",
            gate or "integration",
            "planner",
            "request_replan",
            "producer classified candidate failure as integration conflict",
        )
    if explicit_failure_class == "candidate_quality_gate_contract_mismatch":
        return _result(
            "design_issue",
            gate or "candidate_quality_contract",
            "planner",
            "request_replan",
            "producer classified the declared candidate gate as absent from the project",
        )
    if explicit_failure_class == "candidate_integration_failure":
        return _result(
            "product_issue",
            gate or "candidate_integration",
            "dev",
            "dispatch_rework",
            "producer classified candidate failure as non-conflict integration failure",
        )
    if explicit_failure_class == "candidate_contract_failure":
        return _result(
            "harness_rule_issue",
            gate or "candidate_contract",
            "harness",
            "suspend_for_harness_fix",
            "producer classified candidate failure as contract/admission failure",
        )
    if explicit_failure_class == "candidate_product_quality_failed":
        return _result(
            "product_issue",
            gate or "candidate_quality",
            "dev",
            "dispatch_rework",
            "producer classified candidate failure as product quality failure",
        )
    semantic_result_refs = payload.get("semantic_result_refs")
    trusted_dependency_blocker = (
        explicit_failure_class == "dependency_blocked"
        and event.origin == "kernel"
        and isinstance(semantic_result_refs, list)
        and any(str(ref or "").strip() for ref in semantic_result_refs)
    )
    if trusted_dependency_blocker and (
        str(payload.get("recovery_action") or "") == "replan"
        and str(payload.get("rework_scope") or "") == "plan_ports"
    ):
        return _result(
            "design_issue",
            gate or "plan_ports",
            "planner",
            "request_replan",
            "admitted verification result assigned the blocked delta to "
            "immutable plan ports",
        )
    if trusted_dependency_blocker:
        return _result(
            "dependency_blocked",
            gate or "dependency",
            "dependency_owner",
            "escalate_dependency",
            "admitted verification result is blocked on a non-implementation "
            "dependency",
        )

    # A mechanically valid producer-owned contract blocker outranks broad
    # text markers such as "environment" or "dependency". The helper requires
    # an acknowledged failure class, a reason, and replayable evidence, so a
    # free-form worker claim cannot bypass the normal YAML/text fallback.
    if is_plan_level_task_contract_blocker(event):
        return _result(
            "design_issue",
            gate or "task_contract",
            "planner",
            "request_replan",
            "worker supplied reproducible evidence that the current task "
            "contract or upstream slice makes the acceptance criteria "
            "unsatisfiable inside allowed_paths",
        )

    from zf.runtime.failure_attribution import attribute_failure_payload

    structured_attr = attribute_failure_payload(payload, event_type=event.type)
    if structured_attr is not None:
        return _result(
            structured_attr.classification,
            gate or structured_attr.gate_rule,
            structured_attr.suspected_owner,
            structured_attr.recommended_action,
            structured_attr.notes,
        )

    # K2: YAML event-type routing has priority over text heuristics, but not
    # over a producer-owned structured root cause.
    if config is not None:
        try:
            routing = getattr(getattr(config, "workflow", None), "rework_routing", {}) or {}
            target = str(routing.get(event.type, "") or "").strip()
        except Exception:
            target = ""
        if target:
            return _result(
                "yaml_routing",
                gate or event.type,
                target,
                "dispatch_rework",
                f"workflow.rework_routing maps {event.type} -> {target}",
            )

    if event.type == "task.done.blocked":
        return _result(
            "evidence_payload_gap",
            gate or "terminal_done_evidence",
            "judge",
            "request_evidence_reissue",
            "terminal done claim is blocked by missing evidence",
        )

    if agent_diagnosis and event.type in {"dev.failed", "dev.blocked", "candidate.conflict"}:
        if explicit_failure_class in {"product_issue", "semantic", "test_failed_real"}:
            return _result("product_issue", gate or event.type, "dev", "dispatch_rework",
                           "producer supplied a structured semantic failure")
        return _result(
            "unknown", gate or event.type, "run_manager", "request_diagnosis",
            "free-form failure text is diagnostic input, not a root-cause verdict",
        )

    if (
        _contains_any(text, _HARNESS_MARKERS)
        or _discriminator_harness_profile_issue(event, text, failed_d)
        or "DiscriminatorRunner" in failed_d
    ):
        return _result(
            "harness_rule_issue",
            gate or "harness_rule",
            "harness",
            "suspend_for_harness_fix",
            "failure text points at harness/gate/rule behavior",
        )

    if _contains_any(_failure_diagnostic_text(payload), _ENVIRONMENT_MARKERS):
        return _result(
            "environment_issue",
            gate or "environment",
            "operator",
            "recover_environment",
            "failure text points at environment/provider/dependency state",
        )

    # #U fix (TR-TRIAGE-PHASE-GATE-001, cangjie 2026-05-22 r3 P0V06):
    # detect phase_gate_violation BEFORE evidence_payload_gap fallback.
    # Phase gate violations are plan-level (baseline order conflicts,
    # gate placement) — evidence reissue retry is wasted; arch redesign
    # is the right path.
    if _is_phase_gate_violation(payload, text):
        return _result(
            "phase_gate_violation",
            gate or "phase_gate",
            "arch",
            "dispatch_rework",
            "phase gate order violation — baseline contamination or plan-level"
            " gate placement conflict; arch must redesign plan order before retry",
        )

    if _evidence_gap(event, text, failed_d, payload):
        return _result(
            "evidence_payload_gap",
            gate or "evidence_schema",
            _evidence_owner(event, payload),
            "request_evidence_reissue",
            "failure is missing or malformed evidence, not product behavior",
        )

    if event.type == "gate.failed":
        return _result(
            "design_issue",
            gate or "gate",
            "arch",
            "dispatch_rework",
            "gate failure requires bounded design/contract rework",
        )

    if event.type == "discriminator.failed":
        if any(name in failed_d for name in {"ArchitectureRulesD", "ContractD", "ContractQualityD"}):
            return _result(
                "design_issue",
                gate or "discriminator",
                "arch",
                "dispatch_rework",
                "discriminator failure points at design/contract mismatch",
            )
        return _result(
            "product_issue",
            gate or "discriminator",
            "dev",
            "dispatch_rework",
            "discriminator failure points at delivered behavior",
        )

    if event.type == "dev.failed":
        if (
            "artifact_integrity_mismatch" in text
            or "reproject_or_replan" in text
            or "re-plan" in text
            or "replan" in text
        ):
            return _result(
                "design_issue",
                gate or "dev",
                "arch",
                "dispatch_rework",
                "dev failure points at stale or invalid plan artifacts; "
                "arch must refresh the plan/artifact contract before retry",
            )
        return _result(
            "product_issue",
            gate or "dev",
            "dev",
            "dispatch_rework",
            "dev failure points at implementation behavior by default",
        )

    if event.type in {"review.rejected", "review.child.failed"}:
        if _contains_any(text, _DESIGN_MARKERS):
            return _result(
                "design_issue",
                gate or "review",
                "arch",
                "dispatch_rework",
                "review rejection points at spec/design/contract",
            )
        return _result(
            "product_issue",
            gate or "review",
            "dev",
            "dispatch_rework",
            "review rejection points at implementation quality",
        )

    if event.type in {
        "verify.failed",
        "verify.child.failed",
        "test.failed",
        "judge.failed",
    }:
        return _result(
            "product_issue",
            gate or event.type,
            "dev",
            "dispatch_rework",
            "verify/test/judge failure points at product behavior by default",
        )

    if event.type == "static_gate.failed":
        # P3/K5: static_gate failure (typecheck/biome/install) is by
        # construction a dev issue — the proposal already passed critic,
        # so dev's implementation broke something. Routes to dev by default;
        # yaml workflow.rework_routing.static_gate.failed can override.
        return _result(
            "product_issue",
            gate or "static_gate",
            "dev",
            "dispatch_rework",
            "static_gate failure (typecheck/lint/install) is a dev product issue",
        )

    if event.type == "candidate.conflict":
        # doc 78 W2: a cherry-pick conflict at candidate build means two slices'
        # commits touch the same files — a decomposition (plan-level) error.
        # Re-implementing the same task_map reproduces it; arch must re-plan.
        return _result(
            "design_issue",
            gate or "integration",
            "arch",
            "dispatch_rework",
            "candidate cherry-pick conflict is a plan-level slice overlap;"
            " arch must re-plan slice boundaries before retry",
        )

    if event.type == "integration.failed":
        # doc 78 W2: a cherry-pick conflict or path overlap means two slices
        # touch the same files — a decomposition (plan-level) error, not impl.
        # Route to arch for re-plan; a clean build/quality failure is dev's.
        # Match the overlap/conflict markers only against human-readable failure
        # fields (error/reason/message), NOT the whole serialized payload — a
        # benign field such as target_ref="cand/fix-merge-conflict" or a failing
        # test name must not misroute a clean build failure to a re-plan.
        status = str(payload.get("status") or "")
        reason_text = _integration_plan_reason_text(payload)
        if (
            status == "conflict"
            or payload.get("conflict_files")
            or _contains_any(reason_text, _INTEGRATION_PLAN_MARKERS)
        ):
            return _result(
                "design_issue",
                gate or "integration",
                "arch",
                "dispatch_rework",
                "integration conflict/overlap is a plan-level decomposition error;"
                " arch must re-plan slice boundaries before retry",
            )
        return _result(
            "product_issue",
            gate or "integration",
            "dev",
            "dispatch_rework",
            "integration failure without conflict signals points at dev product",
        )

    return _result(
        "ambiguous",
        gate or "unknown",
        "orchestrator",
        "request_critic_triage",
        "no deterministic classifier matched",
    )


def should_increment_retry(result: ReworkTriageResult) -> bool:
    return (
        result.classification in REWORK_RETRY_CLASSIFICATIONS
        and result.recommended_action != "request_replan"
    )


def triage_from_payload(payload: object) -> ReworkTriageResult | None:
    if not isinstance(payload, dict):
        return None
    classification = str(payload.get("classification") or "").strip()
    if not classification:
        return None
    return ReworkTriageResult(
        classification=classification,
        gate_rule=str(payload.get("gate_rule") or ""),
        suspected_owner=str(payload.get("suspected_owner") or ""),
        recommended_action=str(payload.get("recommended_action") or ""),
        should_increment_retry=bool(payload.get("should_increment_retry")),
        notes=str(payload.get("notes") or ""),
    )


def _result(
    classification: str,
    gate_rule: str,
    suspected_owner: str,
    recommended_action: str,
    notes: str,
) -> ReworkTriageResult:
    return ReworkTriageResult(
        classification=classification,
        gate_rule=gate_rule,
        suspected_owner=suspected_owner,
        recommended_action=recommended_action,
        should_increment_retry=(
            classification in REWORK_RETRY_CLASSIFICATIONS
            and recommended_action != "request_replan"
        ),
        notes=notes,
    )


def _payload_text(payload: dict[str, Any]) -> str:
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True).lower()
    except (TypeError, ValueError):
        return str(payload).lower()


def _failure_diagnostic_text(payload: dict[str, Any]) -> str:
    """Read diagnostics, not commands, paths or successful probe metadata."""
    fields = ("error", "reason", "message", "summary", "detail", "details", "known_gaps", "findings")
    parts = [str(payload[key]) for key in fields if payload.get(key)]
    for key in ("probe_receipts", "acceptance_results", "command_receipts"):
        rows = payload.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or row.get("status") in {"passed", "success", "succeeded"}:
                continue
            parts.extend(str(row[field]) for field in fields if row.get(field))
    return " ".join(parts).lower()


def _integration_plan_reason_text(payload: dict[str, Any]) -> str:
    """Human-readable integration failure text used for plan-level routing.

    Keep this narrower than the full payload so benign branch names or test
    identifiers containing words like "conflict" do not trigger replan.
    """
    parts = [str(payload.get(key) or "") for key in ("error", "reason", "message")]
    findings = payload.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if not isinstance(item, dict):
                parts.append(str(item))
                continue
            for key in ("category", "reason", "message", "summary", "title"):
                value = item.get(key)
                if value not in (None, ""):
                    parts.append(str(value))
    return " ".join(parts).lower()


def _failed_d(payload: dict[str, Any]) -> set[str]:
    raw = payload.get("failed_d")
    if isinstance(raw, list):
        return {str(item).strip() for item in raw if str(item).strip()}
    if isinstance(raw, str) and raw.strip():
        return {raw.strip()}
    details = payload.get("details")
    out: set[str] = set()
    if isinstance(details, list):
        for item in details:
            if not isinstance(item, dict):
                continue
            name = str(item.get("d") or item.get("name") or "").strip()
            if name:
                out.add(name)
    return out


def _gate_rule(payload: dict[str, Any], failed_d: set[str]) -> str:
    for key in ("gate", "rule", "failed_rule", "source"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    if failed_d:
        return ",".join(sorted(failed_d))
    return ""


def _is_phase_gate_violation(
    payload: dict[str, Any], text: str,
) -> bool:
    """#U fix: detect phase_gate_violation across 3 signals.

    Signal 1: payload.phase_gate_check.violation non-empty (kernel-emitted
              when dev runs phase gate check and detects baseline contamination)
    Signal 2: payload.trigger_misclassification.actual_classification
              contains 'phase_gate' (dev round-2 explicit halt with override)
    Signal 3: text marker 'phase_gate_violation' / 'phase gate violation'
              (catch-all fallback for unstructured payload)

    Returns True if any signal matches. Conservative — only fires on
    explicit signal, not inferred from generic 'gate' / 'phase' words.
    """
    pgc = payload.get("phase_gate_check")
    if isinstance(pgc, dict) and pgc.get("violation"):
        return True
    tm = payload.get("trigger_misclassification")
    if isinstance(tm, dict):
        actual = str(tm.get("actual_classification") or "").lower()
        if "phase_gate" in actual:
            return True
    if "phase_gate_violation" in text or "phase gate violation" in text:
        return True
    return False


def _contains_any(text: str, markers: tuple[str, ...]) -> bool:
    return any(marker in text for marker in markers)


def _discriminator_harness_profile_issue(
    event: ZfEvent,
    text: str,
    failed_d: set[str],
) -> bool:
    if event.type != "discriminator.failed":
        return False
    if "ContractD" in failed_d and _contains_any(
        text,
        _CONTRACT_COMMAND_HARNESS_MARKERS,
    ):
        return True
    if "FunctionalD" in failed_d and _contains_any(
        text,
        _FUNCTIONAL_GATE_PROFILE_MARKERS,
    ):
        return True
    return False


def _evidence_gap(
    event: ZfEvent,
    text: str,
    failed_d: set[str],
    payload: dict[str, Any],
) -> bool:
    if "ReworkDeltaD" in failed_d:
        return True
    if "missing" in payload and event.type in {
        "task.done.blocked",
        "discriminator.failed",
        "gate.failed",
    }:
        return True
    return _contains_any(text, _EVIDENCE_GAP_MARKERS)


def _evidence_owner(event: ZfEvent, payload: dict[str, Any]) -> str:
    owner = str(payload.get("role") or payload.get("actor") or event.actor or "")
    if owner and owner != "zf-cli":
        return owner
    trigger = str(payload.get("trigger_event") or "")
    if trigger.startswith("judge."):
        return "judge"
    if trigger.startswith("test."):
        return "test"
    if trigger.startswith("review."):
        return "review"
    return "dev"


_EVIDENCE_GAP_MARKERS = (
    "missing evidence",
    "evidence missing",
    "payload missing",
    "missing payload",
    "schema missing",
    "evidence schema",
    "artifact_refs",
    "evidence_refs",
    "dispatch_id missing",
    "dispatch_id_missing",
    "required_actions_not_covered",
    "rework_delta_missing",
    "no code/test/doc/evidence delta",
)

_HARNESS_MARKERS = (
    "false positive",
    "false_positive",
    "harness bug",
    "harness_rule",
    "gate bug",
    "gate misfire",
    "rule bug",
    "rule misfire",
    "discriminator bug",
    "misclassified",
    "internal error",
    "traceback",
)

_CONTRACT_COMMAND_HARNESS_MARKERS = (
    "ambiguous argument",
    "unknown revision or path",
    "verification command failed (rc=128)",
)

_FUNCTIONAL_GATE_PROFILE_MARKERS = (
    "cannot read file",
    "tsconfig.json",
    "no files were processed",
    "specified paths were ignored",
    "no files found",
    "scoped worktree",
)

_ENVIRONMENT_MARKERS = (
    "environment",
    "dependency unavailable",
    "external service",
    "port in use",
    "connection refused",
    "network",
    "rate limit",
    "rate_limited",
    "api blocked",
    "auth error",
    "permission denied",
    "command not found",
    "no such file",
    "timeout",
    "timed out",
)

# doc 78 W2: integration.failed signals that point at slice decomposition
# (plan-level) rather than implementation quality.
_INTEGRATION_PLAN_MARKERS = (
    "conflict",
    "cherry-pick",
    "cherry pick",
    "overlap",
    "overlapping",
    "authoritative_verification_unrunnable_inside_allowed_scope",
    "outside allowed_paths",
    "outside this slice's allowed_paths",
    "outside this child's allowed paths",
    "requires workspace/package files",
    "verification command exceeds task scope",
)

# Legacy implementation-result profiles may omit ``failure_class`` while
# preserving an evidenced, explicit diagnosis that the required capability is
# outside the immutable child scope. Keep this narrower than generic contract
# language: it is used to choose semantic replan over blind task redispatch.
_TASK_CONTRACT_SCOPE_BLOCKER_MARKERS = (
    "outside allowed_paths",
    "outside this slice's allowed_paths",
    "outside this child's allowed paths",
    "outside this child contract",
    "cannot be implemented inside the allowed paths",
    "cannot be satisfied inside the allowed paths",
)

_DESIGN_MARKERS = (
    "spec",
    "sdd",
    "tdd",
    "plan",
    "architecture",
    "architectural",
    "contract",
    "acceptance",
    "backlog",
    "scope",
)
