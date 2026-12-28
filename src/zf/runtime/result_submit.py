"""Authorized semantic result submission for durable workflow operations."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.state.atomic_io import atomic_write_text
from zf.runtime.call_result_adapters import (
    ControlResultAdapterError,
    ControlResultAdapterRegistry,
)
from zf.runtime.call_result_admission import CallResultAdmissionService
from zf.runtime.plan_candidate_submit_validation import (
    plan_synth_verdict_errors,
    validate_plan_candidate_semantic,
    validate_plan_synth_result,
)
from zf.runtime.result_compatibility_projection import compatibility_projection as _compatibility_projection
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import (
    WorkflowOperationService,
    load_workflow_operation,
    reduce_workflow_operations,
)


MAX_RESULT_BYTES = 1024 * 1024
_PLAN_SYNTH_PROFILE_ID = "plan-synth"


class ResultSubmitError(ValueError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


@dataclass(frozen=True)
class SubmittedSemanticResult:
    operation_id: str
    canonical_event_id: str
    canonical_event_type: str
    admitted_event_id: str
    envelope_ref: dict[str, Any]
    control_result_ref: dict[str, Any]


def provision_role_submit_credential(
    state_dir: Path,
    role_instance: str,
    *,
    rotate: bool = True,
) -> Path:
    """Issue a role-scoped transport credential without logging its secret."""

    role = _safe_component(role_instance)
    root = Path(state_dir) / "private" / "result-submit" / "roles"
    root.mkdir(parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    metadata_path = root / f"{role}.json"
    token_path = root / f"{role}.token"
    current = _read_json(metadata_path)
    if not rotate and token_path.is_file() and current:
        return token_path
    generation = int(current.get("generation") or 0) + 1
    token = secrets.token_urlsafe(32)
    atomic_write_text(token_path, token + "\n")
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    atomic_write_text(
        metadata_path,
        json.dumps({
            "schema_version": "result-submit-role-credential.v1",
            "role_instance": role_instance,
            "generation": generation,
            "token_sha256": _digest(token),
            "token_ref": str(token_path),
        }, sort_keys=True, indent=2) + "\n",
    )
    try:
        metadata_path.chmod(0o600)
    except OSError:
        pass
    _reissue_role_bindings(Path(state_dir), role_instance, generation)
    return token_path


def bind_operation_submit_capability(
    state_dir: Path,
    *,
    operation_id: str,
    role_instance: str,
    attempt_id: str,
    lease_id: str,
) -> None:
    metadata = _credential_metadata(Path(state_dir), role_instance)
    if not metadata:
        return
    path = _binding_path(Path(state_dir), operation_id)
    existing = _read_json(path)
    if (existing.get("role_instance") == role_instance and existing.get("attempt_id") == attempt_id
            and existing.get("lease_id") == lease_id
            and (existing.get("used") or existing.get("credential_generation") == metadata.get("generation"))):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path,
        json.dumps({
            "schema_version": "result-submit-capability-binding.v1",
            "operation_id": operation_id,
            "role_instance": role_instance,
            "attempt_id": attempt_id,
            "lease_id": lease_id,
            "credential_generation": int(metadata.get("generation") or 0),
            "used": False,
        }, sort_keys=True, indent=2) + "\n",
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass


def is_authorized_result_scratch_write(
    state_dir: Path,
    event_log: EventLog,
    *,
    role_instance: str,
    target: Path,
) -> bool:
    """Allow one provider write only to its current signed result scratch."""

    state_root = Path(state_dir).resolve()
    actual = Path(os.path.abspath(Path(target).expanduser()))
    try:
        actual.relative_to(state_root)
        mode = actual.lstat().st_mode
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        return False

    current_request = _current_running_operation_request(
        state_root,
        event_log,
        role_instance=role_instance,
    )
    if current_request is None:
        return False
    current, request = current_request
    expected = Path(os.path.abspath(
        state_root / str(request.get("result_scratch_ref") or "")
    ))
    if actual != expected:
        return False

    binding = _read_json(
        _binding_path(state_root, str(current.get("operation_id") or ""))
    )
    expected_binding = {
        "role_instance": role_instance,
        "attempt_id": str(current.get("active_attempt_id") or ""),
        "lease_id": str(current.get("lease_id") or ""),
    }
    return (
        bool(binding)
        and not bool(binding.get("used"))
        and all(binding.get(key) == value for key, value in expected_binding.items())
    )


def authorized_operation_workdir_write_scopes(
    state_dir: Path,
    event_log: EventLog,
    *,
    role_instance: str,
    task_id: str = "",
) -> list[str]:
    """Return kernel-pinned write scopes from the actor's running operation."""

    current_request = _current_running_operation_request(
        Path(state_dir).resolve(),
        event_log,
        role_instance=role_instance,
        task_id=task_id,
    )
    if current_request is None:
        return []
    _, request = current_request
    raw_scopes = request.get("workdir_write_scopes")
    if not isinstance(raw_scopes, list):
        return []
    scopes: list[str] = []
    for raw_scope in raw_scopes:
        scope = str(raw_scope or "").strip()
        scope_path = Path(scope)
        if (
            not scope
            or scope_path.is_absolute()
            or ".." in scope_path.parts
            or scope.startswith(".zf/")
        ):
            continue
        if scope not in scopes:
            scopes.append(scope)
    return scopes


def _current_running_operation_request(
    state_root: Path,
    event_log: EventLog,
    *,
    role_instance: str,
    task_id: str = "",
) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
    operations = reduce_workflow_operations(event_log.read_all())
    candidates = [
        operation
        for operation in operations.values()
        if operation.get("status") == "running"
        and str(operation.get("role_instance") or "") == role_instance
        and (
            not task_id
            or str(operation.get("task_id") or "") == task_id
        )
    ]
    candidates.sort(
        key=lambda operation: (
            str(operation.get("last_event_at") or ""),
            str(operation.get("last_event_id") or ""),
        ),
        reverse=True,
    )
    for current in candidates:
        descriptor = current.get("request_ref")
        if not isinstance(descriptor, Mapping):
            continue
        try:
            request_body = hydrate_sidecar_ref(
                state_root,
                dict(descriptor),
            ).payload
        except Exception:
            continue
        if not isinstance(request_body, Mapping):
            continue
        request = request_body.get("request")
        if not isinstance(request, Mapping):
            continue
        if (
            not str(request.get("task_pipeline_stage") or "").strip()
            and str(request.get("role_instance") or "") != role_instance
        ):
            continue
        if task_id and str(request.get("task_id") or "") != task_id:
            continue
        return current, request
    return None


class SemanticResultSubmitService:
    def __init__(
        self,
        *,
        state_dir: Path,
        event_log: EventLog,
        event_writer: EventWriter,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.event_log = event_log
        self.event_writer = event_writer
        self.operations = WorkflowOperationService(
            state_dir=self.state_dir,
            event_log=event_log,
            event_writer=event_writer,
        )
        self.registry = ControlResultAdapterRegistry()
        self.admission = CallResultAdmissionService(
            state_dir=self.state_dir,
            event_log=event_log,
            event_writer=event_writer,
            operation_service=self.operations,
            adapters=self.registry,
        )

    def authorize_running_operation(
        self, operation_id: str, *, role_instance: str, credential: str,
    ) -> tuple[dict[str, Any], Mapping[str, Any]]:
        """Authorize nonterminal work records with the existing submit binding.

        This does not consume the final-result capability or admit a result.
        """
        operation = load_workflow_operation(self.event_log, operation_id)
        if operation is None or operation.get("status") != "running":
            raise ResultSubmitError("operation_not_running", "work record requires a running operation")
        request = self._request_body(operation).get("request")
        if not isinstance(request, Mapping):
            raise ResultSubmitError("request_invalid", "operation request body is missing")
        self._authorize(operation=operation, request=request, role_instance=role_instance, credential=credential)
        return dict(operation), request

    def validate_plan_candidate(
        self,
        *,
        operation_id: str,
        semantic_result: Mapping[str, Any] | None = None,
        result_file: Path | None = None,
        use_operation_scratch: bool = False,
        role_instance: str,
        credential: str,
        project_root: Path | None = None,
        on_plan_input: Callable[[dict, dict], None] | None = None,
    ) -> dict[str, Any]:
        """Preflight a supported result without consuming its submit binding.

        Plan producers carry the full candidate-validation context. Plan Synth
        operations carry only the critic verdict delta, so they use their
        pinned typed-result profile instead of pretending to be a second Plan
        candidate producer.
        """

        _operation, request, semantic, profile_id, _revision = (
            self._authorized_semantic_result(
                operation_id=operation_id,
                semantic_result=semantic_result,
                result_file=result_file,
                use_operation_scratch=use_operation_scratch,
                role_instance=role_instance,
                credential=credential,
            )
        )
        if on_plan_input is not None and isinstance(request.get("plan_candidate_validation"), Mapping):
            on_plan_input(_operation, semantic)
        from zf.runtime.input_delivery_preflight import result_readiness_preflight

        delivery_errors = result_readiness_preflight(
            self.state_dir, self.event_log, _operation, request, semantic, self.registry,
        )
        if delivery_errors:
            delivery_failure = {"schema_version": "semantic-result-preflight.v1", "status": "failed",
                                "profile_id": profile_id, "profile_revision": _revision, "errors": delivery_errors}
            has_plan_contract = isinstance(request.get("plan_candidate_validation"), Mapping)
            if (request.get("reassessment_scope_ref") or not (has_plan_contract or profile_id == _PLAN_SYNTH_PROFILE_ID)
                    or any(error["code"] not in {"required_read_missing", "required_input_delivery_missing"}
                           for error in delivery_errors)):
                return delivery_failure
        if request.get("product_milestone_scope_ref"):
            from zf.runtime.product_milestone_review import validate_submission as validate_milestone
            try:
                validate_milestone(self.state_dir, request, semantic)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                return {"schema_version":"semantic-result-preflight.v1","status":"failed","profile_id":profile_id,
                        "profile_revision":_revision,"errors":[{"field":"outputs.result","code":"invalid_milestone_review","message":str(exc)}]}
        if request.get("reassessment_scope_ref"):
            from zf.runtime.candidate_reader_reassessment import validate_submission
            issues = []
            try:
                validate_submission(self.state_dir, request, semantic, self.event_log.read_all())
            except (ValueError, OSError, KeyError, TypeError) as exc:
                issues.append({"field": "finding_results", "code": "reader_evidence_scope_invalid", "message": str(exc)})
            return {"schema_version": "semantic-result-preflight.v1", "status": "failed" if issues else "passed",
                    "profile_id": profile_id, "profile_revision": _revision, "errors": issues}
        try:
            validation = validate_plan_candidate_semantic(
                state_dir=self.state_dir,
                request=request,
                semantic=semantic,
                profile_id=profile_id,
                project_root=Path(project_root or Path.cwd()),
            )
            if validation is None and profile_id == _PLAN_SYNTH_PROFILE_ID:
                validation = validate_plan_synth_result(
                    state_dir=self.state_dir,
                    registry=self.registry,
                    event_type=self._canonical_event_type(request, semantic),
                    operation=_operation,
                    request=request,
                    semantic=semantic,
                    operation_id=operation_id,
                    role_instance=role_instance,
                    profile_id=profile_id,
                    revision=_revision,
                )
        except ResultSubmitError as exc:
            if not delivery_errors:
                raise
            return {**delivery_failure, "errors": [*delivery_errors, {
                "field": "plan_candidate_validation", "code": exc.code, "message": str(exc),
            }]}
        if validation is not None:
            if delivery_errors:
                # Semantic feedback on the draft does not attest delivery to this worker.
                validation["status"] = "failed"
                validation["errors"] = [*delivery_errors, *validation["errors"]]
                if "execution_ready" in validation:
                    validation["execution_ready"] = False
            return validation
        if delivery_errors:
            return delivery_failure
        if profile_id in {"implementation", "task-verify", "candidate-verify", "thin-judge-goal-closure"} or (
            profile_id == "workflow-read"
            and (request.get("canonical_success_event") == "flow.discovery.child.completed"
                 or request.get("product_milestone_scope_ref")
                 or (request.get("result_identity") or {}).get("require_specialist_evidence"))
        ):
            from zf.runtime.verification_submit_validation import validate_verification_submission

            return validate_verification_submission(
                state_dir=self.state_dir,
                registry=self.registry,
                event_type=self._canonical_event_type(request, semantic),
                operation=_operation,
                request=request,
                semantic=semantic,
                role_instance=role_instance,
                profile_id=profile_id,
                revision=_revision,
                delivery=self._current_task_pipeline_delivery(_operation, request),
                events=self.event_log.read_all(),
                goal_checker=self.admission._goal_closure_issues if profile_id == "thin-judge-goal-closure" else None,
            )
        if profile_id == "orchestrator-semantic-decision":
            from zf.runtime.orchestrator_directive_refs import validate_orchestrator_submission

            return validate_orchestrator_submission(
                state_dir=self.state_dir, request=request, semantic=semantic,
            )
        raise ResultSubmitError(
            "plan_candidate_validation_unavailable",
            "operation has no supported pre-submit validation profile",
        )

    def submit(
        self,
        *,
        operation_id: str,
        dispatch_binding_id: str | None = None,
        semantic_result: Mapping[str, Any] | None = None,
        result_file: Path | None = None,
        use_operation_scratch: bool = False,
        role_instance: str,
        credential: str,
    ) -> SubmittedSemanticResult:
        if dispatch_binding_id is not None:
            from zf.runtime.result_scratch_attempt import resolve_dispatch_binding

            if operation_id or result_file is not None or not (use_operation_scratch or semantic_result is not None):
                raise ResultSubmitError("input_mode_invalid", "A dispatch binding requires its own scratch or stdin")
            try:
                operation_id = resolve_dispatch_binding(self.event_log.read_all(), role_instance, dispatch_binding_id)
            except ValueError as exc:
                raise ResultSubmitError("dispatch_binding_stale", str(exc)) from exc
        operation, request, semantic, profile_id, revision = (
            self._authorized_semantic_result(
                operation_id=operation_id,
                dispatch_binding_id=dispatch_binding_id,
                semantic_result=semantic_result,
                result_file=result_file,
                use_operation_scratch=use_operation_scratch,
                role_instance=role_instance,
                credential=credential,
            )
        )
        from zf.runtime.input_delivery_preflight import input_delivery_preflight

        delivery_errors = input_delivery_preflight(self.state_dir, self.event_log, operation, semantic)
        if delivery_errors:
            raise ResultSubmitError("input_delivery_not_admitted", "Required input delivery is incomplete",
                details={"status": "repair_required", "attempt_domain": "protocol_repair",
                         "semantic_rework_cost": 0, "issues": delivery_errors})
        if request.get("reassessment_scope_ref"):
            from zf.runtime.candidate_reader_reassessment import validate_submission
            try:
                validate_submission(self.state_dir, request, semantic, self.event_log.read_all())
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise ResultSubmitError("reader_evidence_scope_invalid", str(exc)) from exc
        if request.get("product_milestone_scope_ref"):
            from zf.runtime.product_milestone_review import validate_submission as validate_milestone
            try:
                validate_milestone(self.state_dir, request, semantic)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise ResultSubmitError("invalid_milestone_review", str(exc)) from exc
        profile = self.registry.profile(profile_id, revision)
        assigned_step = (request.get("result_identity") or {}).get("program_step_ref")
        if assigned_step:
            from zf.runtime.workflow_program_dispatch import semantic_issues
            issues = semantic_issues(self.state_dir, assigned_step, semantic)
            if issues:
                raise ResultSubmitError("program_output_invalid", issues[0]["message"], details={"issues": issues})
        if profile_id == "orchestrator-semantic-decision":
            from zf.runtime.orchestrator_directive_refs import validate_orchestrator_submission

            validation = validate_orchestrator_submission(
                state_dir=self.state_dir, request=request, semantic=semantic,
            )
            if validation["status"] != "passed":
                raise ResultSubmitError(
                    "orchestrator_directive_not_admitted",
                    "; ".join(item["message"] for item in validation["errors"]),
                    details={
                        "status": "repair_required", "attempt_domain": "protocol_repair",
                        "semantic_rework_cost": 0, "issues": validation["errors"],
                    },
                )
        if profile_id == _PLAN_SYNTH_PROFILE_ID:
            verdict_errors = plan_synth_verdict_errors(semantic)
            if verdict_errors:
                raise ResultSubmitError(
                    "plan_synth_verdict_required",
                    "Plan Synth requires an authored review verdict",
                    details={"issues": verdict_errors},
                )
            from zf.runtime.plan_synth_output_binding import plan_synth_output_binding_issues

            binding_errors = plan_synth_output_binding_issues(
                request.get("result_identity") or {}, semantic,
            )
            from zf.runtime.plan_review_claims import review_claim_issues
            binding_errors.extend(review_claim_issues(self.state_dir, request, semantic))
            if binding_errors:
                raise ResultSubmitError(
                    "plan_synth_result_not_admitted", "Plan Synth output binding failed",
                    details={"status": "repair_required", "attempt_domain": "protocol_repair",
                             "semantic_rework_cost": 0, "issues": binding_errors},
                )
        candidate_validation = validate_plan_candidate_semantic(
            state_dir=self.state_dir,
            request=request,
            semantic=semantic,
            profile_id=profile_id,
            project_root=Path.cwd(),
        )
        if (
            candidate_validation is not None
            and candidate_validation.get("status") != "passed"
        ):
            errors = [
                {
                    **dict(item),
                    "required_change": (
                        "Patch the same result scratch/artifact set and rerun "
                        "result validate before submitting."
                    ),
                }
                for item in candidate_validation.get("errors", [])
                if isinstance(item, Mapping)
            ]
            raise ResultSubmitError(
                "plan_candidate_not_admitted",
                "Plan candidate failed the pinned pre-submit evaluator",
                details={
                    "status": "repair_required",
                    "attempt_domain": "protocol_repair",
                    "semantic_rework_cost": 0,
                    "issues": errors,
                },
            )
        if ("review_draft" in semantic and candidate_validation
                and candidate_validation.get("candidate_kind") in {"owner_review", "diagnosis_review"}):
            from zf.runtime.plan_candidate_owner_review import materialize_review_draft

            try:
                semantic = materialize_review_draft(self.state_dir, semantic)
            except (OSError, ValueError) as exc:
                raise ResultSubmitError("review_draft_materialization_failed", str(exc)) from exc
        event_type = self._canonical_event_type(request, semantic)
        task_pipeline_delivery = self._current_task_pipeline_delivery(
            operation,
            request,
        )
        identity = dict(request.get("result_identity") or {})
        for key in ("placement_epoch", "task_stage_session_binding"):
            value = task_pipeline_delivery.get(key)
            if value not in (None, ""):
                identity[key] = value
        identity.update({
            "workflow_run_id": str(operation.get("workflow_run_id") or ""),
            "operation_id": operation_id,
            "request_hash": str(operation.get("request_hash") or ""),
            "attempt_id": str(operation.get("active_attempt_id") or ""),
            "dispatch_id": str(operation.get("dispatch_id") or ""),
            "lease_id": str(operation.get("lease_id") or ""),
            "role_instance": role_instance,
            "output_profile_id": profile_id,
            "output_profile_revision": revision,
        })
        source_event_id = ZfEvent(type=event_type).id
        try:
            event, adapted = self.registry.adapt_semantic_result(
                self.state_dir,
                profile_id=profile_id,
                revision=revision,
                event_type=event_type,
                semantic_result=semantic,
                identity=identity,
                source_event_id=source_event_id,
                actor=role_instance,
                task_id=str(operation.get("task_id") or ""),
                correlation_id=str(operation.get("workflow_run_id") or ""),
            )
        except ControlResultAdapterError as exc:
            raise ResultSubmitError("profile_adapter_invalid", str(exc)) from exc
        if identity.get("require_specialist_evidence"):
            issues = [issue for issue in adapted.issues if issue.get("code") == "specialist_evidence_required"]
            if issues:
                raise ResultSubmitError("specialist_evidence_required", issues[0]["message"],
                    details={"status": "repair_required", "attempt_domain": "protocol_repair",
                             "semantic_rework_cost": 0, "issues": issues})
        compatibility = _compatibility_projection(profile.semantic_field, {profile.semantic_field: adapted.payload})
        if profile_id == "workflow-read":
            # Admission checks the original Reader input. A producer can fail while
            # its subject passes; re-reading its execution status as subject loses that decision.
            compatibility.pop("report", None)
        event.payload.update(compatibility)
        policy = self._input_policy(
            request,
            task_pipeline_delivery=task_pipeline_delivery,
        )
        outcome = self.admission.report_legacy_result(
            event,
            mode="blocking",
            operation={
                **dict(operation),
                "result_identity": dict(identity),
                "output_profile_id": profile_id,
                "output_profile_revision": revision,
                "canonical_success_event": str(request.get("canonical_success_event") or ""),
                "fanout_id": request.get("fanout_id"),
                "candidate_reader_scope": request.get("candidate_reader_scope"),
                "handoff_authority_contract": dict(request.get("handoff_authority_contract") or {}),
            },
            input_policy=policy,
            require_semantic_submit=True,
            semantic_submit=True,
        )
        if not outcome.admitted:
            codes = ", ".join(str(item.get("code") or "invalid") for item in outcome.issues)
            from zf.runtime.call_result_correction import repair_instruction

            issues = [
                {
                    **dict(item),
                    "required_change": repair_instruction(item),
                }
                for item in outcome.issues
            ]
            raise ResultSubmitError(
                "result_not_admitted",
                f"semantic result was not admitted: {codes or outcome.status}",
                details={
                    "status": outcome.status,
                    "repair_round": outcome.repair_round,
                    "correction_ref": dict(outcome.correction_ref or {}),
                    "issues": issues,
                },
            )
        event.payload.pop(profile.semantic_field, None)
        event.payload.update({
            "control_result_ref": dict(outcome.control_result_ref or {}),
            "call_result_envelope_ref": dict(outcome.envelope_ref or {}),
            "semantic_submit_admission_event_id": outcome.admitted_event_id,
            "semantic_result_profile": {
                "profile_id": profile_id,
                "revision": revision,
            },
        })
        canonical = self.event_writer.append(event)
        self._mark_used(operation_id)
        return SubmittedSemanticResult(
            operation_id=operation_id,
            canonical_event_id=canonical.id,
            canonical_event_type=canonical.type,
            admitted_event_id=outcome.admitted_event_id,
            envelope_ref=dict(outcome.envelope_ref or {}),
            control_result_ref=dict(outcome.control_result_ref or {}),
        )

    def _authorized_semantic_result(
        self,
        *,
        operation_id: str,
        dispatch_binding_id: str | None = None,
        semantic_result: Mapping[str, Any] | None,
        result_file: Path | None,
        use_operation_scratch: bool,
        role_instance: str,
        credential: str,
    ) -> tuple[
        dict[str, Any],
        Mapping[str, Any],
        dict[str, Any],
        str,
        str,
    ]:
        operation = load_workflow_operation(self.event_log, operation_id)
        if operation is None:
            raise ResultSubmitError(
                "operation_missing",
                f"unknown operation {operation_id!r}",
            )
        if dispatch_binding_id is not None:
            from zf.runtime.result_scratch_attempt import dispatch_binding

            if dispatch_binding_id != dispatch_binding(operation_id, operation.get("active_attempt_id") or ""):
                raise ResultSubmitError("dispatch_binding_stale", "The dispatch changed before submission")
        existing_binding = _read_json(_binding_path(self.state_dir, operation_id))
        if bool(existing_binding.get("used")):
            raise ResultSubmitError(
                "duplicate_submit",
                "submit capability was already consumed",
            )
        if str(operation.get("status") or "") != "running":
            raise ResultSubmitError(
                "operation_not_running",
                f"operation {operation_id!r} is {operation.get('status')!r}",
            )
        request_body = self._request_body(operation)
        request = request_body.get("request")
        if not isinstance(request, Mapping):
            raise ResultSubmitError(
                "request_invalid",
                "operation request body is missing",
            )
        self._authorize(
            operation=operation,
            request=request,
            role_instance=role_instance,
            credential=credential,
        )
        input_count = sum((
            semantic_result is not None,
            result_file is not None,
            use_operation_scratch,
        ))
        if input_count != 1:
            raise ResultSubmitError(
                "input_mode_invalid",
                "provide exactly one semantic result input",
            )
        if use_operation_scratch:
            scratch_ref = str(request.get("result_scratch_ref") or "").strip()
            if not scratch_ref:
                raise ResultSubmitError(
                    "result_scratch_missing",
                    "operation has no signed result scratch",
                )
            result_file = self.state_dir / scratch_ref
        if result_file is not None:
            semantic_result = self._read_result_file(request, result_file)
        assert semantic_result is not None
        semantic = dict(semantic_result)
        profile_id = str(request.get("output_profile_id") or "")
        revision = str(request.get("output_profile_revision") or "")
        profile = self.registry.profile(profile_id, revision)
        wrapped = semantic.get(profile.semantic_field)
        if isinstance(wrapped, Mapping):
            sibling_fields = sorted(
                str(key)
                for key in semantic
                if key != profile.semantic_field
            )
            if sibling_fields:
                raise ResultSubmitError(
                    "ambiguous_semantic_result",
                    "semantic result must be either the profile body or an exact "
                    f"{profile.semantic_field!r} wrapper; sibling fields would be "
                    "discarded: "
                    + ", ".join(sibling_fields),
                )
            semantic = dict(wrapped)
        return dict(operation), request, semantic, profile_id, revision

    def _request_body(self, operation: Mapping[str, Any]) -> dict[str, Any]:
        descriptor = operation.get("request_ref")
        if not isinstance(descriptor, Mapping):
            raise ResultSubmitError("request_ref_missing", "operation request ref is missing")
        hydrated = hydrate_sidecar_ref(self.state_dir, dict(descriptor)).payload
        if not isinstance(hydrated, dict):
            raise ResultSubmitError("request_invalid", "operation request must be an object")
        return dict(hydrated)

    def _authorize(
        self,
        *,
        operation: Mapping[str, Any],
        request: Mapping[str, Any],
        role_instance: str,
        credential: str,
    ) -> None:
        expected_role = str(operation.get("role_instance") or request.get("role_instance") or "")
        if not role_instance or role_instance != expected_role:
            raise ResultSubmitError("role_mismatch", "submitter does not own this operation")
        metadata = _credential_metadata(self.state_dir, role_instance)
        if not metadata or not hmac.compare_digest(
            str(metadata.get("token_sha256") or ""),
            _digest(credential),
        ):
            raise ResultSubmitError("capability_invalid", "submit credential is invalid or stale")
        binding = _read_json(_binding_path(self.state_dir, str(operation.get("operation_id") or "")))
        if not binding:
            raise ResultSubmitError("capability_unbound", "operation has no submit capability binding")
        expected = {
            "role_instance": expected_role,
            "attempt_id": str(operation.get("active_attempt_id") or ""),
            "lease_id": str(operation.get("lease_id") or ""),
            "credential_generation": int(metadata.get("generation") or 0),
        }
        for key, value in expected.items():
            if binding.get(key) != value:
                raise ResultSubmitError("capability_stale", f"submit binding mismatch: {key}")
        if bool(binding.get("used")):
            raise ResultSubmitError("duplicate_submit", "submit capability was already consumed")

    def _read_result_file(
        self,
        request: Mapping[str, Any],
        path: Path,
    ) -> dict[str, Any]:
        expected = Path(os.path.abspath(
            self.state_dir / str(request.get("result_scratch_ref") or "")
        ))
        actual = Path(os.path.abspath(Path(path).expanduser()))
        if actual != expected or self.state_dir.resolve() not in actual.parents:
            raise ResultSubmitError("result_file_outside_scratch", "result file is not signed scratch")
        try:
            mode = actual.lstat().st_mode
        except OSError as exc:
            raise ResultSubmitError("result_file_unreadable", str(exc)) from exc
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ResultSubmitError("result_file_unsafe", "result file must be a regular non-symlink")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(actual, flags)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ResultSubmitError(
                        "result_file_unsafe",
                        "opened result file is not regular",
                    )
                chunks: list[bytes] = []
                remaining = MAX_RESULT_BYTES + 1
                while remaining > 0:
                    chunk = os.read(fd, min(65536, remaining))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw = b"".join(chunks)
            finally:
                os.close(fd)
        except ResultSubmitError:
            raise
        except OSError as exc:
            raise ResultSubmitError("result_file_unreadable", str(exc)) from exc
        return _parse_result(raw)

    def _canonical_event_type(
        self,
        request: Mapping[str, Any],
        semantic: Mapping[str, Any],
    ) -> str:
        execution_status = str(semantic.get("execution_status") or "completed").lower()
        key = "canonical_failure_event" if execution_status == "failed" else "canonical_success_event"
        event_type = str(request.get(key) or "")
        if not event_type:
            raise ResultSubmitError("canonical_event_missing", f"operation has no {key}")
        return event_type

    def _current_task_pipeline_delivery(
        self,
        operation: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not str(request.get("task_pipeline_stage") or "").strip():
            return {}
        from zf.runtime.input_delivery_contract import current_task_input_delivery
        return current_task_input_delivery(self.event_log.read_all(), operation)

    def _input_policy(
        self,
        request: Mapping[str, Any],
        *,
        task_pipeline_delivery: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        from zf.runtime.input_delivery_contract import submitted_input_policy
        carrier = (task_pipeline_delivery or {}) if request.get("task_pipeline_stage") else request
        return submitted_input_policy(self.state_dir, carrier)

    def _mark_used(self, operation_id: str) -> None:
        path = _binding_path(self.state_dir, operation_id)
        binding = _read_json(path)
        binding["used"] = True
        atomic_write_text(path, json.dumps(binding, sort_keys=True, indent=2) + "\n")


def credential_from_environment() -> tuple[str, str]:
    role = str(os.environ.get("ZF_ROLE_INSTANCE") or "").strip()
    token = str(os.environ.get("ZF_RESULT_SUBMIT_TOKEN") or "").strip()
    if not token:
        token_file = str(os.environ.get("ZF_RESULT_SUBMIT_TOKEN_FILE") or "").strip()
        if token_file:
            try:
                token = Path(token_file).read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ResultSubmitError("capability_unreadable", str(exc)) from exc
    if not role or not token:
        raise ResultSubmitError(
            "capability_missing",
            "result submit requires transport-scoped role credentials",
        )
    return role, token


def parse_semantic_result_bytes(raw: bytes) -> dict[str, Any]:
    return _parse_result(raw)


def _parse_result(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_RESULT_BYTES:
        raise ResultSubmitError("result_too_large", "semantic result exceeds 1 MiB")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ResultSubmitError("result_json_invalid", str(exc)) from exc
    if not isinstance(value, dict):
        raise ResultSubmitError("result_shape_invalid", "semantic result must be a JSON object")
    return value



def _credential_metadata(state_dir: Path, role_instance: str) -> dict[str, Any]:
    path = state_dir / "private" / "result-submit" / "roles" / f"{_safe_component(role_instance)}.json"
    return _read_json(path)


def _binding_path(state_dir: Path, operation_id: str) -> Path:
    return state_dir / "private" / "result-submit" / "operations" / f"{_safe_component(operation_id)}.json"


def _reissue_role_bindings(state_dir: Path, role_instance: str, generation: int) -> None:
    root = state_dir / "private" / "result-submit" / "operations"
    for path in root.glob("*.json") if root.exists() else ():
        binding = _read_json(path)
        if binding.get("role_instance") != role_instance or bool(binding.get("used")):
            continue
        binding["credential_generation"] = generation
        atomic_write_text(path, json.dumps(binding, sort_keys=True, indent=2) + "\n")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_component(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in str(value)).strip("-.") or "item"


__all__ = [
    "MAX_RESULT_BYTES",
    "ResultSubmitError",
    "SemanticResultSubmitService",
    "SubmittedSemanticResult",
    "bind_operation_submit_capability",
    "credential_from_environment",
    "parse_semantic_result_bytes",
    "provision_role_submit_credential",
]
