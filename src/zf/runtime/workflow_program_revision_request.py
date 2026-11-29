"""Route feedback to the configured OA and retain the returned draft across admission retries."""

import json
from zf.core.events.model import ZfEvent
from zf.core.state.locks import locked_path
from zf.core.workflow.run_program_schema import RunProgramError, digest
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_operation import (
    WorkflowOperationService,
    load_workflow_operation,
    stable_operation_id,
)
from zf.runtime.workflow_program_revisions import (
    ADMITTED,
    ACTOR,
    DECISION,
    _root,
    active_revision,
    admit_revision,
)


def revise(runtime, *, run_id, parent, feedback, agent=None):
    if not isinstance(feedback, str) or not 1 <= len(feedback.strip()) <= 8192:
        raise RunProgramError("Feedback must contain 1 to 8192 characters")
    role = runtime.config.workflow.orchestration.oa_profile
    operation = stable_operation_id(
        workflow_run_id=run_id,
        parent_stage_id="program-revision",
        operation_type="program-revision",
        operation_key=digest([parent, feedback]),
    )
    with locked_path(
        runtime.state_dir / "locks" / ("program-author-" + digest(run_id)[:24]),
        timeout_seconds=300,
    ):
        events = runtime.event_log.read_all()
        source, approved, original, request = _root(runtime, events, run_id)
        digest_id = (
            source.payload["run_contract_digest"]
            if source.payload.get("software_program_ref")
            else source.payload["generic_workflow_contract_digest"]
        )
        current = active_revision(
            runtime.state_dir, events, run_id, approved["program_control"], digest_id
        )
        saved = load_workflow_operation(runtime.event_log, operation) or {}
        if saved.get("status") == "settled":
            return hydrate_sidecar_ref(
                runtime.state_dir, saved["admitted_call_result_ref"]
            ).payload
        prepared_draft = next(
            (
                e
                for e in reversed(events)
                if e.type == "workflow.program.revision.authored"
                and e.origin == "kernel"
                and e.actor == role
                and e.payload.get("operation_id") == operation
            ),
            None,
        )
        if current["ir"]["compiled_sha256"] != parent and not prepared_draft:
            raise RunProgramError("Program revision parent is stale")
        count = {
            e.payload.get("operation_id")
            for e in events
            if e.type == "workflow.operation.requested"
            and e.origin == "kernel"
            and e.payload.get("workflow_run_id") == run_id
            and e.payload.get("operation_type") == "program-revision"
        }
        if not saved and len(count) >= original["policy"].get(
            "max_program_revisions", 3
        ):
            raise RunProgramError("The approved Run revision budget is exhausted")
        svc = WorkflowOperationService(
            state_dir=runtime.state_dir,
            event_log=runtime.event_log,
            event_writer=runtime.event_writer,
        )
        attempt = operation + "-1"
        ensured = svc.ensure_operation(
            workflow_run_id=run_id,
            operation_id=operation,
            operation_type="program-revision",
            role_instance=role,
            parent_stage_id="program-revision",
            active_attempt_id=attempt,
            request={
                "parent": parent,
                "feedback": feedback,
                "run_contract_digest": source.payload["run_contract_digest"],
                "request_id": request["request_id"],
            },
        )
        binding = {
            "workflow_run_id": run_id,
            "operation_id": operation,
            "request_hash": ensured.request_hash,
        }
        if prepared_draft:
            draft = hydrate_sidecar_ref(
                runtime.state_dir, prepared_draft.payload["draft_ref"]
            ).payload["draft"]
        elif saved.get("status") in {
            "running",
            "failed",
            "blocked",
            "cancelled",
            "interrupted",
        }:
            raise RunProgramError(
                "OA revision was already dispatched; reconcile its original operation"
            )
        else:
            from zf.runtime.workflow_synthesis import _invoke_synthesis_agent
            from zf.runtime.workflow_requests import (
                hydrate_workflow_requirement,
                load_workflow_request,
            )

            record = load_workflow_request(runtime.state_dir, request["request_id"])
            if (
                record.get("revision") != request["revision"]
                or record.get("requirement_spec_digest")
                != request["requirement_spec_digest"]
            ):
                raise RunProgramError("The approved requirement revision has changed")
            role_config = next(
                (r for r in runtime.config.roles if (r.instance_id or r.name) == role),
                None,
            )
            if role_config is None:
                raise RunProgramError(
                    "Configure the approved OA role before requesting a revision"
                )
            svc.mark_started(
                **binding,
                active_attempt_id=attempt,
                dispatch_id=attempt,
                role_instance=role,
            )
            context = {
                "feedback": feedback,
                "approved_request": hydrate_workflow_requirement(
                    runtime.state_dir, record
                ),
                "parent": parent,
                "current_program": current["ir"],
                "current_roles": current["roles"],
                "original_source": original["draft"]["source"],
                "capability_policy": original["policy"],
            }
            if source.payload.get("software_program_ref"):
                from zf.runtime.software_program_revisions import authoring_context

                context.update(authoring_context(runtime, events, run_id, digest_id))
            prompt = (
                "Propose a bounded future revision of this already running program. Return exactly source, roles and impact. "
                "impact is within_contract, change_goal, weaken_acceptance or expand_effect. Preserve approved delivery "
                "obligations, previously started work, independent verification and inputs. Add a separately named future "
                "check when appropriate. Describe external or goal changes accurately. JSON input:\n"
                + json.dumps(context)
            )
            try:
                draft = _invoke_synthesis_agent(
                    config=runtime.config,
                    state_dir=runtime.state_dir,
                    project_root=runtime.project_root,
                    request=record,
                    requirement=context["approved_request"],
                    operation_id=operation,
                    backend=role_config.backend,
                    agent=agent,
                    catalog={},
                    correction_prompt=prompt,
                )
            except (ValueError, OSError) as exc:
                svc.fail(**binding, reason=str(exc), causation_id=source.id)
                raise
            desc = write_immutable_json_sidecar(
                runtime.state_dir,
                {"draft": draft, **binding},
                root="workflow/program/revision-drafts",
                kind="program_revision_draft",
                schema_version="program-revision-draft.v1",
                created_by=role,
            )
            runtime.event_writer.append(
                ZfEvent(
                    type="workflow.program.revision.authored",
                    actor=role,
                    origin="kernel",
                    correlation_id=run_id,
                    causation_id=source.id,
                    payload={**binding, "parent": parent, "draft_ref": desc},
                )
            )
        events = runtime.event_log.read_all()
        prior = next(
            (
                e
                for e in reversed(events)
                if e.type in {ADMITTED, DECISION}
                and e.origin == "kernel"
                and e.actor == ACTOR
                and e.payload.get("workflow_run_id") == run_id
                and e.payload.get("parent") == parent
                and e.payload.get("draft_digest") == digest(draft)
            ),
            None,
        )
        if prior:
            result = {
                "status": "admitted" if prior.type == ADMITTED else "needs_decision",
                **prior.payload,
            }
        else:
            result = admit_revision(
                runtime, run_id=run_id, parent=parent, feedback=feedback, draft=draft
            )
        descriptor = write_immutable_json_sidecar(
            runtime.state_dir,
            result,
            root="workflow/program/revision-results",
            kind="program_revision_result",
            schema_version="program-revision-result.v1",
            created_by=ACTOR,
        )
        svc.settle(**binding, admitted_call_result_ref=descriptor)
        return result
