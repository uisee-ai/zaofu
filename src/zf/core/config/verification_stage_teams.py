"""Compile approved verification teams into the existing WRC, Reader and Judge routes."""

from __future__ import annotations

from zf.core.config.stage_teams import _text, active_members, author_team, member_child, team_member
from zf.core.config.task_pipeline_profile import profile_digest


def normalize_validation_teams(teams: dict) -> dict:
    result = {}
    for stage, spec in teams.items():
        if stage == "judge":
            result[stage] = author_team(spec, stage=stage)
            continue
        field = {"task_verify": "mode", "candidate_verify": "width"}.get(stage)
        allowed = {"reason", field} | ({"members"} if stage == "candidate_verify" else {"specialist_roles"})
        if not field or not isinstance(spec, dict) or not {"reason", field} <= spec.keys() <= allowed:
            raise ValueError(f"stage_teams.{stage} requires reason and {field}")
        value = spec[field]
        if stage == "task_verify" and value != "oa_run_plan":
            raise ValueError("task_verify.mode must be oa_run_plan")
        if stage == "candidate_verify" and (type(value) is not int or not 1 <= value <= 32):
            raise ValueError("candidate_verify.width must be a positive registered Reader count")
        result[stage] = {"reason": _text(spec["reason"], "reason"), field: value}
        if stage == "task_verify" and "specialist_roles" in spec:
            roles = spec["specialist_roles"]
            if not isinstance(roles, list):
                raise ValueError("task_verify.specialist_roles must be a list of registered Reader instances")
            names = [_text(role, "specialist role") for role in roles]
            if len(set(names)) != len(names):
                raise ValueError("task_verify.specialist_roles must be distinct")
            result[stage]["specialist_roles"] = names
        if stage == "candidate_verify" and "members" in spec:
            if not isinstance(spec["members"], list) or len(spec["members"]) != value:
                raise ValueError("candidate_verify.members must declare exactly width independent Readers")
            members = [team_member(row, stage=stage) for row in spec["members"]]
            if any(len({m[k] for m in members}) != value for k in ("role", "obligation_id")):
                raise ValueError("candidate_verify.members requires distinct roles and obligation IDs")
            refs = [_text(ref, "input ref") for member in spec["members"] for ref in member["input_refs"]]
            if len(set(refs)) != len(refs):
                raise ValueError("Candidate evidence references require one declared owner each")
            for ref in refs:
                kind, _, name = ref.partition(":")
                parts = name.split("/")
                if (kind not in {"acceptance", "journey", "integration"} or
                        len(parts) != (2 if kind == "acceptance" else 1) or
                        any(not part or part != part.strip() for part in parts)):
                    raise ValueError("Candidate member input_refs require acceptance:TASK/AC, journey:ID or integration:ID")
            result[stage]["members"] = members
    return result


def registered_opinion_patterns(config, role_id, requested=None):
    """Yield invocation-only patterns that return one Reader's evidence without advancing the workflow."""
    for stage in config.workflow.stages:
        if requested and stage.id != requested:
            continue
        # A Judge, Candidate or Plan reader can publish privileged workflow transitions.
        # A specialist only submits generic evidence to one independent Task verifier.
        aggregate = stage.aggregate
        if (stage.flow_kind not in {"", "prd"} or stage.trigger != "workflow.invoke.requested" or stage.topology != "fanout_reader"
                or aggregate.mode != "wait_for_all" or aggregate.synth_role or aggregate.success_event
                or aggregate.failure_event or aggregate.pending_event or stage.operation
                or aggregate.child_success_event != "workflow.child.completed"
                or aggregate.child_failure_event != "workflow.child.failed"
                or len(stage.children or stage.roles) != 1):
            continue
        refs = set(stage.roles)
        if stage.children:
            child = stage.children[0]
            if child.task_id:
                continue
            refs.add(child.role_instance or child.role)
        instances = {role.instance_id for role in config.roles if {role.name, role.instance_id} & refs}
        if instances == {role_id}:
            yield stage.id


def apply_validation_teams(expansion: dict, teams: dict) -> None:
    meta = expansion["metadata"]
    pipeline = expansion["pipelines"][0]
    policy = meta.get("task_pipeline") or {}
    profiles = meta["result_protocol"]["semantic_submit_profiles"]
    if "task_verify" in teams or "candidate_verify" in teams:
        if policy.get("mode") != "blocking":
            raise ValueError("OA verification assignments require blocking Task Pipeline")
        if "task_verify" in teams:
            policy["verify_assignment_mode"] = "oa_run_plan"
            for role in teams["task_verify"].get("specialist_roles", []):
                expansion["stages"].append({
                    "id": f"prd-task-verify-opinion-{role}",
                    "trigger": "workflow.invoke.requested",
                    "topology": "fanout_reader",
                    "roles": [role],
                    "result_semantics": "artifact_production",
                    "aggregate": {"mode": "wait_for_all", "child_success_event": "workflow.child.completed",
                                  "child_failure_event": "workflow.child.failed"},
                })
        if "candidate_verify" in teams:
            width = teams["candidate_verify"]["width"]
            registered = policy["candidate"].get("verify_width", pipeline["lane_count"])
            if width > min(registered, len(policy["pools"]["verify"]["role_instances"])):
                raise ValueError("candidate_verify.width conflicts with the registered Candidate Reader seats")
            members = teams["candidate_verify"].get("members", [])
            owners = {m["role"] for m in members}
            if owners - set(policy["pools"]["verify"]["role_instances"]):
                raise ValueError("Candidate evidence owners must be registered verification pool seats")
            judge = teams.get("judge", {})
            independent = {judge.get("author", pipeline["final"]["role"]), *(m["role"] for m in judge.get("members", []))}
            for stage in expansion["stages"]:
                if stage["id"] in {"prd-plan", "prd-post-verify-discovery"}:
                    independent.update(stage["roles"])
            if owners & independent:
                raise ValueError("Candidate evidence owners must be independent of Plan author, Discovery and Judge")
            if meta["product_acceptance"]["mode"] != "blocking":
                raise ValueError("Candidate Reader assignments require blocking product acceptance")
            policy["candidate"]["verify_width"] = width
            policy["candidate"]["require_oa_assignments"] = True
            planner = next(s for s in expansion["stages"] if s["id"] == "prd-plan")
            planner["criteria"]["instructions"] = [*planner["criteria"]["instructions"],
                f"Declare exactly {width} candidate_reader_assignments in product_acceptance_spec. "
                "Select independent registered verify seats and assign each its task-qualified acceptance IDs, "
                "mandatory journeys and needed Plan reads. For a single-task Plan use integration_checks: [] "
                "and integration_check_ids: [] on each assignment. For required cross-task interactions, declare "
                "check_id, task_ids and an observable assertion, and assign every check ID via integration_check_ids. "
                "The OA will review the exact assignment on this Plan revision."]
            for member in members:
                planner["criteria"]["instructions"].append(
                    f"Candidate obligation {member['obligation_id']} belongs to {member['role']}. "
                    f"Assign the following evidence IDs only to this Reader: {', '.join(member['input_refs'])}. "
                    f"Question: {member['question']}. Expected output: {member['expected_output']}.")
        policy["profile_digest"] = profile_digest(policy)
    judge = teams.get("judge")
    if judge:
        meta["registered_judge_role"] = pipeline["final"]["role"]
        pipeline["final"]["role"] = judge["author"]
        plan_stage = next(s for s in expansion["stages"] if s["id"] == "prd-plan")
        if judge["author"] in plan_stage["roles"]:
            raise ValueError("formal Judge must be independent of the Plan author")
        discovery = next((s for s in expansion["stages"] if s["id"] == "prd-post-verify-discovery"), None)
        members = active_members(judge)
        if members:
            if not discovery or meta.get("post_verify_discovery") != "product_completeness":
                raise ValueError("required Judge specialists need a bound product discovery stage")
            primary, = discovery["roles"]
            roles = [member["role"] for member in members]
            if primary in roles:
                raise ValueError("Judge specialists must be independent of product discovery")
            required = [m for m in members if m.get("required", True)]
            if required:
                discovery["roles"] = [primary, *[m["role"] for m in required]]
                discovery["fanout"] = {"children": [{"role_instance": primary},
                    *[member_child(m, judge["author"]) for m in required]]}
            advisory = [m for m in members if not m.get("required", True)]
            if advisory:
                expansion["stages"].append({
                    "id": "prd-judge-advisory", "trigger": discovery["trigger"], "topology": "fanout_reader",
                    "result_semantics": "artifact_production", "roles": [m["role"] for m in advisory],
                    "fanout": {"children": [member_child(m, judge["author"]) for m in advisory]},
                    "aggregate": {"mode": "wait_for_all", "child_success_event": "workflow.child.completed",
                                  "child_failure_event": "workflow.child.failed"},
                })
    required_profiles = set()
    if "candidate_verify" in teams or (judge and judge["members"]):
        required_profiles.update(("candidate-verify", "workflow-read"))
    if judge:
        required_profiles.add("thin-judge-goal-closure")
    for profile in required_profiles:
        if profiles.setdefault(profile, "blocking") != "blocking":
            raise ValueError(f"stage team requires blocking {profile} result admission")
