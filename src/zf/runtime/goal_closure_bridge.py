"""Goal closure fact, source-read, and claim-set bridge ownership."""

from __future__ import annotations

from zf.core.events.model import ZfEvent
from zf.runtime.goal_historical_candidate_evidence import (
    HistoricalCandidateEvidenceError, add_historical_judge_inputs,
)
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.goal_judge_admissions import JudgeAdmissionError
from zf.runtime.candidate_result_binding import (
    candidate_task_source_commits,
    same_task_map_generation,
)

# Compatibility for existing focused tests and downstream diagnostics.
_same_task_map_generation = same_task_map_generation


from zf.runtime.goal_closure_refs import _resolve_run_objective_ref, _resolve_candidate_ref


class GoalClosureBridgeMixin:
    """Deterministic Goal closure identity and Thin Judge input bridge."""

    def _emit_current_goal_closure(
        self,
        *,
        event_type: str,
        source_event: ZfEvent,
        flow_kind: str,
        payload: dict,
    ) -> ZfEvent | None:
        """Publish one current closure fact per stable generation/target identity."""

        from zf.runtime.goal_closure_identity import (
            build_closure_identity,
            current_closure_event,
            same_closure_identity,
        )

        try:
            events = self.event_log.read_all()
        except Exception:
            events = []
        source_payload = (
            source_event.payload if isinstance(source_event.payload, dict) else {}
        )
        from zf.core.workflow.flow_metadata import flow_metadata_for
        metadata = flow_metadata_for(self.config, flow_kind=flow_kind)
        judge_team = (metadata.get("stage_teams") or {}).get("judge") or {}
        members = tuple({**member, "recipient": judge_team["author"]}
                                     for member in judge_team.get("members", []) if not member.get("disposition"))
        try:
            identity = build_closure_identity(
                events,
                source_event=source_event,
                payload={**source_payload, **payload},
                state_dir=self.state_dir,
                flow_kind=flow_kind, required_specialists=tuple(m for m in members if m.get("required", True)),
                advisory_specialists=tuple(m for m in members if not m.get("required", True)),
                judge_mandate=({**{k: judge_team[k] for k in ("author", "reason", "objectives", "questions") if k in judge_team},
                               "transferred_obligations": [m for m in judge_team["members"] if m.get("disposition")]}
                              if judge_team else None),
            )
        except JudgeAdmissionError as exc:
            self._emit_goal_closure_identity_invalid(source_event, identity=dict(payload), reason=str(exc))
            return None
        workflow_run_id = str(identity.get("workflow_run_id") or "")
        goal_id = str(identity.get("goal_id") or "")
        if not all((workflow_run_id, goal_id, identity.get("task_map_generation"), identity.get("candidate_head_commit"))):
            self.event_writer.append(ZfEvent(
                type="goal.closure.identity.invalid",
                actor="zf-cli",
                causation_id=source_event.id,
                correlation_id=source_event.correlation_id,
                payload={
                    **identity,
                    "source_event_id": source_event.id,
                    "source_event_type": source_event.type,
                    "reason": "closure identity missing run, goal, generation, or candidate head",
                },
            ))
            return None
        from zf.runtime.artifact_package_policy import (
            effective_artifact_package_mode,
        )

        if effective_artifact_package_mode(
            state_dir=self.state_dir,
            payload={**source_payload, **payload},
            metadata=metadata,
        ) == "blocking" and not all((
            identity.get("plan_artifact_package_id"),
            identity.get("plan_artifact_package_ref"),
            identity.get("plan_artifact_package_digest"),
        )):
            self._emit_goal_closure_identity_invalid(
                source_event,
                identity=identity,
                reason="blocking Goal closure has no current Plan Artifact Package",
            )
            return None
        prior = current_closure_event(
            events,
            event_type=event_type,
            workflow_run_id=workflow_run_id,
            goal_id=goal_id,
        )
        if same_closure_identity(prior, identity):
            # The closure fact may have been persisted immediately before a
            # process crash. Reuse it so the caller can idempotently retry the
            # fanout start instead of treating the durable fact as completion.
            return prior
        from zf.runtime.goal_claim_set import pinned_goal_claim_refs

        claim_set = pinned_goal_claim_refs(
            events,
            workflow_run_id=workflow_run_id,
            goal_id=goal_id,
            task_map_generation=str(identity.get("task_map_generation") or ""),
        )
        if not all((
            claim_set.get("goal_claim_set_ref"),
            claim_set.get("goal_claim_set_digest"),
        )):
            self._emit_goal_closure_identity_invalid(
                source_event,
                identity=identity,
                reason="current task-map generation has no pinned goal claim set",
            )
            return None
        try:
            read_contract = self._goal_closure_read_contract(
                events,
                workflow_run_id=workflow_run_id,
                goal_id=goal_id,
                identity=identity,
                claim_set=claim_set,
                payload=payload,
            )
        except (HistoricalCandidateEvidenceError, JudgeAdmissionError) as exc:
            self._emit_goal_closure_identity_invalid(source_event, identity=identity, reason=str(exc))
            return None
        if (
            read_contract.get("product_acceptance_required")
            and not str(
                read_contract.get("product_acceptance_report_ref") or ""
            )
        ):
            self._emit_goal_closure_identity_invalid(
                source_event,
                identity=identity,
                reason=(
                    "current Candidate has no admitted Product Acceptance "
                    "Report for the required Plan port"
                ),
            )
            return None
        if not list(read_contract.get("input_result_refs") or []):
            self._emit_goal_closure_identity_invalid(
                source_event,
                identity=identity,
                reason="goal closure has no admitted planning/verification results",
            )
            return None
        supersedes = str((prior.payload or {}).get("closure_identity") or "") if prior else ""
        if prior is not None and supersedes:
            self.event_writer.append(ZfEvent(
                type="goal.closure.superseded",
                actor="zf-cli",
                causation_id=source_event.id,
                correlation_id=workflow_run_id,
                payload={
                    "workflow_run_id": workflow_run_id,
                    "goal_id": goal_id,
                    "superseded_closure_identity": supersedes,
                    "superseded_event_id": prior.id,
                    "current_closure_identity": str(identity.get("closure_identity") or ""),
                },
            ))
        return self.event_writer.append(ZfEvent(
            type=event_type,
            actor="zf-cli",
            causation_id=source_event.id,
            correlation_id=workflow_run_id,
            payload={
                **payload,
                **identity,
                **claim_set,
                **read_contract,
                "source_event_id": source_event.id,
                "supersedes_closure_identity": supersedes,
            },
        ))

    def _emit_goal_closure_identity_invalid(
        self,
        source_event: ZfEvent,
        *,
        identity: dict,
        reason: str,
    ) -> None:
        try:
            events = self.event_log.read_all()
        except Exception:
            events = []
        if any(
            event.type == "goal.closure.identity.invalid"
            and event.causation_id == source_event.id
            and isinstance(event.payload, dict)
            and str(event.payload.get("reason") or "") == reason
            for event in events
        ):
            return
        self.event_writer.append(ZfEvent(
            type="goal.closure.identity.invalid",
            actor="zf-cli",
            causation_id=source_event.id,
            correlation_id=str(identity.get("workflow_run_id") or ""),
            payload={
                **identity,
                "source_event_id": source_event.id,
                "source_event_type": source_event.type,
                "reason": reason,
            },
        ))

    def _goal_closure_read_contract(
        self,
        events: list[ZfEvent],
        *,
        workflow_run_id: str,
        goal_id: str,
        identity: dict,
        claim_set: dict,
        payload: dict,
    ) -> dict:
        """Bind Thin Judge inputs to immutable sidecars and required reads."""

        descriptors: list[dict] = []
        descriptor_keys: set[tuple[str, str]] = set()

        def add_descriptor(
            *,
            ref: object,
            digest: object,
            source_id: str,
            kind: str,
        ) -> None:
            ref_text = str(ref or "").strip()
            digest_text = str(digest or "").strip()
            if not ref_text or not digest_text:
                return
            descriptor_key = (ref_text, digest_text)
            if descriptor_key in descriptor_keys:
                return
            descriptor_keys.add(descriptor_key)
            descriptors.append({
                "ref": ref_text,
                "sha256": digest_text,
                "source_id": source_id,
                "artifact_id": source_id,
                "kind": kind,
                "allowed_paths": ["$"],
            })

        add_descriptor(
            ref=identity.get("closure_fact_ref"),
            digest=identity.get("closure_fact_digest"),
            source_id="closure-fact",
            kind="goal_closure_fact",
        )
        add_descriptor(
            ref=claim_set.get("goal_claim_set_ref"),
            digest=claim_set.get("goal_claim_set_digest"),
            source_id="goal-claim-set",
            kind="goal_claim_set",
        )
        from zf.runtime.candidate_continuation import closure_provenance

        continuation = closure_provenance(events, state_dir=self.state_dir, workflow_run_id=workflow_run_id)
        if continuation:
            from zf.runtime.continuation_evidence import continuation_input_refs
            for ref in continuation_input_refs(self.state_dir, events, workflow_run_id):
                add_descriptor(ref=ref["ref"], digest=ref["sha256"],
                    source_id=ref["source_id"], kind="historical_execution_evidence")
        package_ref = str(identity.get("plan_artifact_package_ref") or "")
        package_digest = str(identity.get("plan_artifact_package_digest") or "")
        product_acceptance: dict = {"required": False}
        add_descriptor(
            ref=package_ref,
            digest=package_digest,
            source_id="plan-artifact-package",
            kind="plan_artifact_package",
        )
        if package_ref and package_digest:
            from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
            from zf.runtime.product_acceptance import (
                product_acceptance_binding_from_package,
            )

            package = hydrate_plan_artifact_package(
                self.state_dir,
                {"ref": package_ref, "sha256": package_digest},
            )
            for port in [*package["produced"], *package["inherited"]]:
                logical_name = str(port.get("logical_name") or "")
                add_descriptor(
                    ref=port.get("ref"),
                    digest=port.get("sha256"),
                    source_id=f"plan-port-{logical_name}",
                    kind=str(port.get("artifact_kind") or logical_name),
                )
            product_acceptance = product_acceptance_binding_from_package(
                self.state_dir,
                {"ref": package_ref, "sha256": package_digest},
            )

        candidate_task_commits = candidate_task_source_commits(
            events,
            workflow_run_id=workflow_run_id,
            candidate_head_commit=str(identity.get("candidate_head_commit") or ""),
        )
        batch = identity.get("judge_batch_admissions")
        selected = set(batch["readers"] + batch["discovery"] + batch["supporting"]) if batch else set()
        advisory = set(batch.get("advisory", [])) if batch else set()
        available_advisory = []
        remaining = set(selected)
        history = []
        admitted_refs: list[str] = []
        admitted_index = 0
        candidate_child_authorities: dict[str, dict] = {}
        product_report: dict = {}
        product_report_descriptor: dict = {}
        reader_controls = []
        candidate_reports = []
        spec = product_acceptance.get("spec") or {}
        target = str(identity.get("candidate_head_commit") or "")
        candidate_ref = _resolve_candidate_ref(
            events, workflow_run_id=workflow_run_id, target_commit=target, payload=payload,
        )
        report_identity = {
            "workflow_run_id": workflow_run_id,
            "task_map_generation": str(identity.get("task_map_generation") or ""),
            "candidate_ref": candidate_ref,
            "target_commit": target,
            "product_acceptance_spec_ref": str(product_acceptance.get("spec_ref") or ""),
            "product_acceptance_spec_digest": str(product_acceptance.get("spec_digest") or ""),
        }
        source_types = {item.id: item.type for item in events}
        for event in reversed(events):
            if event.type != "workflow.call.result.admitted" or not isinstance(event.payload, dict):
                continue
            body = event.payload
            event_run = str(body.get("workflow_run_id") or event.correlation_id or "")
            if workflow_run_id and event_run and event_run != workflow_run_id:
                continue
            if str(body.get("control_result_schema") or "") == "goal-closure-result.v1":
                continue
            descriptor = body.get("envelope_ref")
            if not isinstance(descriptor, dict):
                continue
            try:
                from zf.runtime.call_result_envelope import (
                    hydrate_call_result_envelope,
                )

                envelope = hydrate_call_result_envelope(self.state_dir, descriptor)
            except Exception:
                continue
            envelope_identity = (
                envelope.get("identity")
                if isinstance(envelope.get("identity"), dict)
                else {}
            )
            result_generation = str(
                envelope_identity.get("task_map_generation") or ""
            )
            result_target = str(envelope_identity.get("target_commit") or "")
            if result_generation and not same_task_map_generation(
                result_generation,
                str(identity.get("task_map_generation") or ""),
            ):
                continue
            if (
                result_target
                and result_target != str(identity.get("candidate_head_commit") or "")
            ):
                result_task_id = str(envelope_identity.get("task_id") or "")
                if candidate_task_commits.get(result_task_id) != result_target:
                    continue
            ref_text = str(descriptor.get("ref") or "").strip()
            digest = str(descriptor.get("sha256") or "").strip()
            if not ref_text or not digest or ref_text in admitted_refs:
                continue
            if event.id in advisory and event.id not in selected:
                if result_target == identity.get("candidate_head_commit") and same_task_map_generation(
                        result_generation, str(identity.get("task_map_generation") or "")):
                    available_advisory.append((ref_text, digest))
                continue
            if batch and event.id not in selected:
                history.append((ref_text, digest))
                continue
            if batch and event.id in batch["readers"]:
                from zf.runtime.goal_task_verify_evidence import candidate_report_locator

                reader_controls.append(envelope.get("control_result") or {})
                report_ref = candidate_report_locator(
                    self.state_dir, event, envelope, run=workflow_run_id,
                    generation=report_identity["task_map_generation"], target=target,
                )
                if report_ref:
                    candidate_reports.append((event.id, report_ref))
            remaining.discard(event.id)
            admitted_index += 1
            admitted_refs.append(ref_text)
            add_descriptor(
                ref=ref_text,
                digest=digest,
                source_id=f"admitted-result-{admitted_index}",
                kind="admitted_call_result",
            )
            if (
                (not batch or event.id in batch["readers"])
                and str(body.get("control_result_schema") or "")
                == "verification-result.v1"
                and result_target
                == str(identity.get("candidate_head_commit") or "")
            ):
                contract_ref = str(
                    envelope_identity.get("contract_snapshot_ref") or ""
                )
                contract_digest = str(
                    envelope_identity.get("contract_snapshot_digest") or ""
                )
                if contract_ref and contract_digest:
                    try:
                        from zf.runtime.task_contract_snapshot import (
                            hydrate_task_contract_snapshot,
                        )

                        candidate_contract = hydrate_task_contract_snapshot(
                            self.state_dir,
                            {"ref": contract_ref, "sha256": contract_digest},
                        )
                    except (OSError, ValueError) as exc:
                        if batch:
                            raise JudgeAdmissionError("current Reader contract snapshot is unreadable") from exc
                        candidate_contract = {}
                    if str(candidate_contract.get("authority_scope") or "") == "candidate":
                        for item in candidate_contract.get("child_authorities") or []:
                            if isinstance(item, dict) and str(item.get("task_id") or ""):
                                key = str(item["task_id"])
                                if batch and key in candidate_child_authorities and candidate_child_authorities[key] != item:
                                    raise JudgeAdmissionError("current Readers disagree on task authority: " + key)
                                candidate_child_authorities[key] = dict(item)
                    else:
                        child_task_id = str(
                            candidate_contract.get("task_id")
                            or envelope_identity.get("task_id")
                            or ""
                        )
                        authority_revision = str(
                            candidate_contract.get("contract_authority_revision")
                            or ""
                        )
                        if child_task_id and authority_revision:
                            candidate_child_authorities[child_task_id] = {
                                "task_id": child_task_id,
                                "target_commit": result_target,
                                "verification_event_id": event.id,
                                "contract_snapshot_ref": contract_ref,
                                "contract_snapshot_digest": contract_digest,
                                **{
                                    key: str(candidate_contract.get(key))
                                    for key in (
                                        "contract_authority_revision",
                                        "execution_owner",
                                        "workflow_request_id",
                                        "workflow_request_revision",
                                        "workflow_run_id",
                                        "origin_binding_digest",
                                        "contract_revision",
                                        "task_map_generation",
                                    )
                                    if candidate_contract.get(key) not in (None, "", 0)
                                },
                            }
            if (
                not product_report_descriptor
                and (not batch or event.id in (batch["discovery"] or batch["readers"]))
                and (
                    str(body.get("control_result_schema") or "")
                    == "verification-result.v1"
                    or (
                        body.get("control_result_schema") == "workflow-read-result.v1"
                        and source_types.get(str(body.get("source_event_id") or ""))
                        == "flow.discovery.child.completed"
                    )
                )
                and result_generation
                and same_task_map_generation(
                    result_generation,
                    str(identity.get("task_map_generation") or ""),
                )
                and result_target == str(identity.get("candidate_head_commit") or "")
                and str(body.get("product_acceptance_report_ref") or "")
                and str(body.get("product_acceptance_report_digest") or "")
            ):
                candidate_descriptor = {
                    "ref": str(body["product_acceptance_report_ref"]),
                    "sha256": str(body["product_acceptance_report_digest"]),
                }
                try:
                    from zf.runtime.product_acceptance import validate_product_acceptance_report

                    hydrated_report = hydrate_sidecar_ref(self.state_dir, candidate_descriptor).payload
                    if not isinstance(hydrated_report, dict):
                        continue
                    validate_product_acceptance_report(hydrated_report, spec=spec, expected=report_identity)
                except (OSError, ValueError):
                    continue
                product_report = dict(hydrated_report)
                product_report_descriptor = candidate_descriptor
                add_descriptor(
                    ref=candidate_descriptor["ref"],
                    digest=candidate_descriptor["sha256"],
                    source_id="product-acceptance-report",
                    kind="product_acceptance_report",
                )

        if remaining:
            raise JudgeAdmissionError("missing or unreadable admitted Judge inputs: " + ", ".join(sorted(remaining)))
        add_historical_judge_inputs(self.state_dir, events, identity, admitted_refs, add_descriptor)

        planning_result_ref = str(payload.get("task_map_ref") or "").strip()
        for event in reversed(events):
            body = event.payload if isinstance(event.payload, dict) else {}
            if not planning_result_ref and event.type in {"task_map.ready", "task_map.amended"}:
                planning_result_ref = str(body.get("task_map_ref") or "").strip()
            if planning_result_ref and candidate_ref:
                break
        from zf.core.workflow.flow_metadata import flow_metadata_for

        metadata = flow_metadata_for(self.config, payload=payload)
        objective_ref = _resolve_run_objective_ref(
            events,
            workflow_run_id=workflow_run_id,
            payload=payload,
            metadata=metadata,
        ) or goal_id
        from zf.runtime.artifact_read_ledger import materialize_attempt_source_ref

        for source_id, ref, kind in (
            ("objective", objective_ref, "goal_objective"),
            ("planning-result", planning_result_ref, "accepted_planning_result"),
        ):
            source = materialize_attempt_source_ref(
                state_dir=self.state_dir,
                project_root=self.project_root,
                ref=ref,
                source_id=source_id,
                kind=kind,
            )
            if source:
                add_descriptor(
                    ref=source.get("ref"),
                    digest=source.get("sha256"),
                    source_id=source_id,
                    kind=kind,
                )
        from zf.runtime.call_result_envelope import write_immutable_json_sidecar

        flow_kind = payload.get("flow_kind")
        parity = (batch and batch["discovery"] and flow_kind == "refactor"
                  and payload.get("source") == "module_parity_scan_bridge")
        direct = (batch and not batch["discovery"] and flow_kind in {"prd", "issue"}
                  and payload.get("source") == "verified_flow_closure_bridge")
        if ((parity or direct) and not product_report_descriptor and product_acceptance.get("required")
                and spec.get("candidate_reader_assignments")):
            from zf.runtime.candidate_reader_report import local_reader_report

            by_id = {row.id: row for row in events}
            freeze = by_id[batch["candidate_event_id"]]
            publication = by_id[batch["publication"]]
            try:
                product_report = local_reader_report(
                    self.state_dir, reader_controls, spec=spec, package_digest=package_digest, flow_kind=flow_kind,
                    freeze_id=freeze.payload.get("candidate_snapshot_event_id") or freeze.id,
                    fanout_id=publication.payload.get("fanout_id"),
                    expected=report_identity,
                )
            except (ValueError, OSError) as exc:
                raise JudgeAdmissionError(str(exc)) from exc
            product_report_descriptor = write_immutable_json_sidecar(
                self.state_dir, product_report, root="product-acceptance/reports",
                kind="product_acceptance_report", schema_version=product_report["schema_version"],
                created_by="refactor-parity-reader-batch" if parity else "candidate-reader-batch",
                source_event_id=publication.id,
            )
            add_descriptor(ref=product_report_descriptor["ref"], digest=product_report_descriptor["sha256"],
                           source_id="product-acceptance-report", kind="product_acceptance_report")

        provider_qualification = {
            "required": False,
            "status": "not_required",
            "providers": [],
        }
        if product_report:
            from zf.runtime.product_acceptance import (
                provider_qualification_status,
            )

            provider_qualification = provider_qualification_status(
                self.state_dir,
                spec=dict(product_acceptance.get("spec") or {}),
                report=product_report,
            )

        contract_snapshot = {
            "schema_version": "goal-closure-contract-snapshot.v1",
            "workflow_run_id": workflow_run_id,
            "goal_id": goal_id,
            "flow_kind": str(payload.get("flow_kind") or metadata.get("flow_kind") or ""),
            "task_map_generation": str(identity.get("task_map_generation") or ""),
            "objective_ref": objective_ref,
            "planning_result_ref": planning_result_ref,
            "goal_claim_set_ref": str(claim_set.get("goal_claim_set_ref") or ""),
            "goal_claim_set_digest": str(claim_set.get("goal_claim_set_digest") or ""),
            "plan_artifact_package_id": str(
                identity.get("plan_artifact_package_id") or ""
            ),
            "plan_artifact_package_ref": str(
                identity.get("plan_artifact_package_ref") or ""
            ),
            "plan_artifact_package_digest": str(
                identity.get("plan_artifact_package_digest") or ""
            ),
            "delivery_policy": str(metadata.get("delivery_policy") or "report_only"),
            "product_acceptance_required": bool(
                product_acceptance.get("required")
            ),
            "product_acceptance_spec_ref": str(
                product_acceptance.get("spec_ref") or ""
            ),
            "product_acceptance_spec_digest": str(
                product_acceptance.get("spec_digest") or ""
            ),
            "product_acceptance_report_ref": str(
                product_report_descriptor.get("ref") or ""
            ),
            "product_acceptance_report_digest": str(
                product_report_descriptor.get("sha256") or ""
            ),
            "product_acceptance_verdict": str(
                product_report.get("verdict") or ""
            ),
            "provider_qualification_required": bool(
                provider_qualification.get("required")
            ),
            "provider_qualification_status": str(
                provider_qualification.get("status") or "not_required"
            ),
            "task_authority_required": bool(candidate_child_authorities),
            "child_authorities": [
                candidate_child_authorities[task_id]
                for task_id in sorted(candidate_child_authorities)
            ],
        }
        contract_descriptor = write_immutable_json_sidecar(
            self.state_dir,
            contract_snapshot,
            root="goal-closure/contract-snapshots",
            kind="goal_closure_contract_snapshot",
            schema_version="goal-closure-contract-snapshot.v1",
            created_by="goal-closure-identity",
        )
        target_snapshot = {
            "schema_version": "goal-closure-target-snapshot.v1",
            "workflow_run_id": workflow_run_id,
            "goal_id": goal_id,
            "task_map_generation": str(identity.get("task_map_generation") or ""),
            "plan_artifact_package_id": str(
                identity.get("plan_artifact_package_id") or ""
            ),
            "plan_artifact_package_ref": str(
                identity.get("plan_artifact_package_ref") or ""
            ),
            "plan_artifact_package_digest": str(
                identity.get("plan_artifact_package_digest") or ""
            ),
            "product_acceptance_spec_ref": str(
                product_acceptance.get("spec_ref") or ""
            ),
            "product_acceptance_spec_digest": str(
                product_acceptance.get("spec_digest") or ""
            ),
            "product_acceptance_report_ref": str(
                product_report_descriptor.get("ref") or ""
            ),
            "product_acceptance_report_digest": str(
                product_report_descriptor.get("sha256") or ""
            ),
            "candidate_ref": candidate_ref,
            "target_commit": str(identity.get("candidate_head_commit") or ""),
            "closure_identity": str(identity.get("closure_identity") or ""),
        }
        target_descriptor = write_immutable_json_sidecar(
            self.state_dir,
            target_snapshot,
            root="goal-closure/target-snapshots",
            kind="goal_closure_target_snapshot",
            schema_version="goal-closure-target-snapshot.v1",
            created_by="goal-closure-identity",
        )
        add_descriptor(
            ref=contract_descriptor.get("ref"),
            digest=contract_descriptor.get("sha256"),
            source_id="goal-closure-contract",
            kind="goal_closure_contract_snapshot",
        )
        add_descriptor(
            ref=target_descriptor.get("ref"),
            digest=target_descriptor.get("sha256"),
            source_id="goal-closure-target",
            kind="goal_closure_target_snapshot",
        )
        for evidence in ("product_milestone_evidence", "task_verify_team_evidence"):
            if identity.get("has_" + evidence):
                fact = hydrate_sidecar_ref(self.state_dir, {"ref": identity["closure_fact_ref"],
                    "sha256": identity["closure_fact_digest"]}).payload
                for source in fact[evidence]["read_sources"]:
                    add_descriptor(ref=source["ref"], digest=source["sha256"], source_id=source["source_id"], kind=source["kind"])
        optional_tasks = []
        if identity.get("has_task_verify_evidence"):
            fact = hydrate_sidecar_ref(self.state_dir, {"ref": identity["closure_fact_ref"],
                "sha256": identity["closure_fact_digest"]}).payload
            for row in fact["task_verify_evidence"]:
                member = candidate_child_authorities.get(row["task_id"], {})
                control = row["control_result"]
                if (member.get("verification_event_id") == row["admitted_event_id"]
                        and row["admitted_event_id"] in batch["readers"]
                        and row["target_commit"] == member.get("target_commit")
                        and any(ref.get("ref") == control["ref"] and ref.get("sha256") == control["sha256"]
                                for ref in reader_controls)):
                    # Light's direct verification is the only detailed result for this task.
                    add_descriptor(ref=control["ref"], digest=control["sha256"], source_id=row["source_id"],
                                   kind="task_verification_result")
                    continue
                if (member.get("verification_event_id") != row["verification_event_id"]
                        or member.get("verification_result_ref") != control["ref"]
                        or member.get("verification_result_digest") != control["sha256"]):
                    raise JudgeAdmissionError("Task Verify evidence no longer matches the current Candidate reader")
                optional_tasks.append(row)
        required_reads = [
            {
                "source_id": str(item.get("source_id") or ""),
                "artifact_id": str(item.get("artifact_id") or ""),
                "artifact_sha256": str(item.get("sha256") or ""),
                "json_path": "$",
                "min_returned_bytes": 1,
            }
            for item in descriptors
        ]
        # Let Judge inspect detailed QA receipts without counting a second vote.
        for admission_id, ref in candidate_reports:
            add_descriptor(ref=ref["ref"], digest=ref["sha256"], source_id=f"candidate-verify-{admission_id}",
                           kind="candidate_verification_result")
        # An on-time, admitted advisory is available to cite without adding a required read or sign-off.
        for index, (ref, digest) in enumerate(available_advisory, 1):
            admitted_refs.append(ref)
            add_descriptor(ref=ref, digest=digest, source_id=f"judge-advisory-{index}", kind="judge_advisory_result")
        # Keep older signed results discoverable, outside both current acceptance and mandatory reads.
        for index, (ref, digest) in enumerate(history, 1):
            add_descriptor(ref=ref, digest=digest, source_id=f"historical-admission-{index}", kind="historical_call_result")
        for row in optional_tasks:
            control = row["control_result"]
            add_descriptor(ref=control["ref"], digest=control["sha256"], source_id=row["source_id"],
                           kind="task_verification_result")
        # The compact summary is already a required part of closure-fact.
        if detail := identity.get("candidate_lifecycle_input"):
            from zf.runtime.milestone_task_lifecycles import SOURCE

            descriptors.append({"source_id": SOURCE, "artifact_id": SOURCE, "kind": SOURCE,
                "ref": detail["ref"], "sha256": detail["sha256"],
                "allowed_paths": ["$.summary", *(f"$.tasks[{i}]" for i in range(detail["task_count"]))]})
        return {
            "objective_ref": objective_ref,
            "planning_result_ref": planning_result_ref,
            "candidate_ref": candidate_ref,
            "target_commit": str(identity.get("candidate_head_commit") or ""),
            "plan_artifact_package_id": str(
                identity.get("plan_artifact_package_id") or ""
            ),
            "plan_artifact_package_ref": str(
                identity.get("plan_artifact_package_ref") or ""
            ),
            "plan_artifact_package_digest": str(
                identity.get("plan_artifact_package_digest") or ""
            ),
            "product_acceptance_required": bool(
                product_acceptance.get("required")
            ),
            "product_acceptance_spec_ref": str(
                product_acceptance.get("spec_ref") or ""
            ),
            "product_acceptance_spec_digest": str(
                product_acceptance.get("spec_digest") or ""
            ),
            "product_acceptance_report_ref": str(
                product_report_descriptor.get("ref") or ""
            ),
            "product_acceptance_report_digest": str(
                product_report_descriptor.get("sha256") or ""
            ),
            "product_acceptance_verdict": str(
                product_report.get("verdict") or ""
            ),
            "provider_qualification_required": bool(
                provider_qualification.get("required")
            ),
            "provider_qualification_status": str(
                provider_qualification.get("status") or "not_required"
            ),
            "goal_closure_contract_snapshot_ref": str(
                contract_descriptor.get("ref") or ""
            ),
            "goal_closure_contract_snapshot_digest": str(
                contract_descriptor.get("sha256") or ""
            ),
            # Compatibility for admitted Goal Closure call-result identities
            # written before snapshot fields became type-specific.
            "contract_snapshot_ref": str(contract_descriptor.get("ref") or ""),
            "contract_snapshot_digest": str(contract_descriptor.get("sha256") or ""),
            "target_snapshot_ref": str(target_descriptor.get("ref") or ""),
            "target_snapshot_digest": str(target_descriptor.get("sha256") or ""),
            "input_result_refs": admitted_refs,
            "input_refs": descriptors,
            "required_reads": required_reads,
        }

    def _pin_goal_claim_set(self, event: ZfEvent) -> bool:
        """Project accepted task-map semantics into one immutable claim set."""

        if event.type != "task_map.ready":
            return True
        payload = event.payload if isinstance(event.payload, dict) else {}
        task_map_ref = str(payload.get("task_map_ref") or "").strip()
        if not task_map_ref:
            return False
        try:
            events = self.event_log.read_all()
        except Exception:
            events = []
        if any(
            existing.type == "goal.claim_set.pin.failed"
            and isinstance(existing.payload, dict)
            and str(existing.payload.get("source_event_id") or "") == event.id
            and str(existing.payload.get("task_map_ref") or "") == task_map_ref
            for existing in events
        ):
            return False
        workflow_run_id = str(
            payload.get("workflow_run_id")
            or payload.get("trace_id")
            or event.correlation_id
            or ""
        ).strip()
        if not workflow_run_id:
            try:
                from zf.runtime.run_scope import resolve_run_for_event

                workflow_run_id = resolve_run_for_event(events, event)
            except Exception:
                workflow_run_id = ""
        goal_id = str(
            payload.get("goal_id")
            or payload.get("feature_id")
            or payload.get("pdd_id")
            or ""
        ).strip()
        if not goal_id:
            try:
                from zf.runtime.task_map import (
                    load_task_map,
                    resolve_artifact_file,
                )

                task_map = load_task_map(resolve_artifact_file(
                    task_map_ref,
                    project_root=self.project_root,
                    state_dir=self.state_dir,
                ))
                goal_id = str(
                    task_map.get("goal_id")
                    or task_map.get("feature_id")
                    or task_map.get("pdd_id")
                    or ""
                ).strip()
            except Exception:
                goal_id = ""
        from zf.runtime.goal_claim_set import canonical_task_map_generation

        generation = canonical_task_map_generation(
            task_map_generation=payload.get("task_map_generation"),
            task_map_digest=payload.get("task_map_digest"),
            task_map_ref=task_map_ref,
        )
        if not workflow_run_id or not goal_id:
            self.event_writer.append(ZfEvent(
                type="goal.claim_set.pin.failed",
                actor="zf-cli",
                causation_id=event.id,
                correlation_id=workflow_run_id,
                payload={
                    "workflow_run_id": workflow_run_id,
                    "goal_id": goal_id,
                    "task_map_ref": task_map_ref,
                    "task_map_generation": generation,
                    "source_event_id": event.id,
                    "reason": "goal claim set identity requires workflow_run_id and goal_id",
                },
            ))
            return False
        if any(
            existing.type == "goal.claim_set.pinned"
            and isinstance(existing.payload, dict)
            and str(existing.payload.get("workflow_run_id") or "")
            == workflow_run_id
            and str(existing.payload.get("goal_id") or "") == goal_id
            and str(existing.payload.get("task_map_generation") or "")
            == generation
            and str(existing.payload.get("task_map_ref") or "") == task_map_ref
            for existing in events
        ):
            return True
        from zf.core.workflow.flow_metadata import flow_metadata_for

        metadata = flow_metadata_for(self.config, payload=payload)
        try:
            from zf.runtime.goal_claim_set import pin_goal_claim_set_from_task_map

            claim_set, descriptor = pin_goal_claim_set_from_task_map(
                state_dir=self.state_dir,
                project_root=self.project_root,
                task_map_ref=task_map_ref,
                workflow_run_id=workflow_run_id,
                goal_id=goal_id,
                task_map_generation=generation,
                objective_ref=_resolve_run_objective_ref(
                    events,
                    workflow_run_id=workflow_run_id,
                    payload=payload,
                    metadata=metadata,
                ),
                source_event_id=event.id,
            )
        except Exception as exc:
            self.event_writer.append(ZfEvent(
                type="goal.claim_set.pin.failed",
                actor="zf-cli",
                causation_id=event.id,
                correlation_id=workflow_run_id,
                payload={
                    "workflow_run_id": workflow_run_id,
                    "goal_id": goal_id,
                    "task_map_ref": task_map_ref,
                    "source_event_id": event.id,
                    "reason": f"{type(exc).__name__}: {exc}",
                },
            ))
            return False
        self.event_writer.append(ZfEvent(
            type="goal.claim_set.pinned",
            actor="zf-cli",
            causation_id=event.id,
            correlation_id=workflow_run_id,
            payload={
                "workflow_run_id": workflow_run_id,
                "goal_id": goal_id,
                "task_map_generation": generation,
                "task_map_ref": task_map_ref,
                "goal_claim_set_ref": str(descriptor.get("ref") or ""),
                "goal_claim_set_digest": str(descriptor.get("sha256") or ""),
                "goal_claim_set_content_digest": str(
                    claim_set.get("claim_set_digest") or ""
                ),
                "claim_count": len(claim_set.get("claims") or []),
                "source_event_id": event.id,
            },
        ))
        return True



__all__ = ["GoalClosureBridgeMixin"]
