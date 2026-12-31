"""Reader responsibilities declared in the approved product acceptance spec."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from zf.runtime.call_result_envelope import canonical_json_sha256


def candidate_acceptance_id(task_id: str, acceptance_id: str) -> str:
    # Preserve the aggregate contract's historical task-qualified AC identity.
    encoded = json.dumps({"task_id": task_id, "acceptance_id": acceptance_id},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "candidate-ac-" + hashlib.sha256(encoded.encode()).hexdigest()[:16]


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def _row_fields(row: Any, path: str, *, required: set[str], optional: tuple[str, ...] = ()) -> None:
    if not isinstance(row, dict):
        raise ValueError(f"{path} must be an object")
    missing = required - row.keys()
    unexpected = row.keys() - required - set(optional)
    issues = []
    if missing:
        issues.append("missing fields: " + ", ".join(sorted(missing)))
    if unexpected:
        issues.append("unexpected fields: " + ", ".join(sorted(str(k) for k in unexpected)))
    if issues:
        raise ValueError(f"{path} " + ". ".join(issues))


def integration_checks(spec: Mapping[str, Any]) -> dict[str, dict]:
    from zf.runtime.candidate_scope_review import concrete_path

    rows = spec.get("integration_checks", [])
    if not isinstance(rows, list):
        raise ValueError("Candidate integration_checks must be a list")
    checks = {}
    for index, row in enumerate(rows):
        path = f"Candidate integration_checks[{index}]"
        _row_fields(row, path, required={"check_id", "task_ids", "assertion"}, optional=("regression_paths",))
        paths = row.get("regression_paths", [])
        if not isinstance(paths, list) or not all(concrete_path(p) for p in paths) or len(paths) != len(set(paths)):
            raise ValueError(f"{path}.regression_paths requires distinct concrete repository paths")
        if not _identifier(row["check_id"]):
            raise ValueError(f"{path}.check_id must be a nonempty trimmed string")
        if row["check_id"] in checks:
            raise ValueError(f"{path}.check_id is a duplicate check ID")
        if not _identifier(row["assertion"]):
            raise ValueError(f"{path}.assertion must be a nonempty trimmed string")
        tasks = row["task_ids"]
        if not isinstance(tasks, list) or not all(_identifier(t) for t in tasks):
            raise ValueError(f"{path}.task_ids must be a list of nonempty trimmed task IDs")
        if len(set(tasks)) != len(tasks):
            raise ValueError(f"{path}.task_ids contains duplicate task IDs")
        if len(tasks) < 2:
            raise ValueError(f"{path}.task_ids requires at least two distinct tasks. For a single-task Plan use "
                             "integration_checks: [] and integration_check_ids: [] on each Reader assignment. "
                             "Keep its acceptance and journey coverage.")
        checks[row["check_id"]] = row
    return checks


def integration_acceptance_id(check_id: str) -> str:
    return "candidate-integration-" + canonical_json_sha256(check_id)[:16]


_JSON_PATH = re.compile(r"\$(?:\.[A-Za-z0-9_-]+|\[\d+\])*")
_PLAN_READS_EXAMPLE = 'Example for a task_map port: {"task_map":["$.tasks[0]"]}.'


def _diagnostic_name(value: Any, fallback: str) -> str:
    # Only display identifier-like names. A malformed key may contain document text.
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value) else fallback


def _plan_read_issues(row: dict, field: str) -> list[tuple[str, str]]:
    reads = row.get("plan_reads", {})
    role = _diagnostic_name(row["role_instance"], "see role_instance")
    if not isinstance(reads, dict):
        return [(field, f"Reader {role} requires an object mapping Plan port names to arrays of JSONPath "
                        f"strings. {_PLAN_READS_EXAMPLE}")]
    problems: dict[str, list[str]] = {}
    for index, (port, paths) in enumerate(reads.items()):
        label = _diagnostic_name(port, f"port at index {index}")
        if not _identifier(port):
            problems.setdefault("expected nonempty trimmed port names", []).append(label)
        if not isinstance(paths, list):
            received = "string" if isinstance(paths, str) else type(paths).__name__
            reason = f"expected a JSON array of distinct JSONPath strings per port, received {received}"
            problems.setdefault(reason, []).append(label)
            continue
        seen = set()
        for pos, path in enumerate(paths):
            location = f"{label}[{pos}]"
            if not isinstance(path, str) or not _JSON_PATH.fullmatch(path):
                reason = "expected a JSONPath rooted at $ with .field or [index] steps"
            elif path in seen:
                reason = "duplicate JSONPath within the port"
            else:
                seen.add(path)
                continue
            problems.setdefault(reason, []).append(location)
    return [(field, f"Reader {role}: {reason} at {', '.join(names)}. {_PLAN_READS_EXAMPLE}")
            for reason, names in problems.items()]


def validate_reader_assignments(spec: Mapping[str, Any]) -> None:
    checks = integration_checks(spec)
    if "candidate_reader_assignments" not in spec:
        if checks:
            raise ValueError("Candidate integration checks lack an assigned Reader")
        return
    rows = spec["candidate_reader_assignments"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("candidate_reader_assignments requires at least one Reader")
    roles: set[str] = set()
    journeys: set[str] = set()
    allocated = set()
    read_issues: list[tuple[str, str]] = []
    for index, row in enumerate(rows):
        path = f"candidate_reader_assignments[{index}]"
        _row_fields(row, path, required={"role_instance", "acceptance", "journey_ids"},
                    optional=("plan_reads", "integration_check_ids", "stage_obligation"))
        role = row["role_instance"]
        if not _identifier(role):
            raise ValueError(f"{path}.role_instance must be a nonempty trimmed string")
        if role in roles:
            raise ValueError(f"{path}.role_instance is a duplicate role_instance {role!r}")
        roles.add(role)
        check_ids = row.get("integration_check_ids", [])
        if (not isinstance(check_ids, list) or not all(_identifier(i) and i in checks for i in check_ids)
                or len(set(check_ids)) != len(check_ids)):
            raise ValueError("Candidate Reader requires registered distinct integration_check_ids")
        allocated.update(check_ids)
        acceptance = row.get("acceptance")
        if not isinstance(acceptance, list) or not (acceptance or check_ids):
            raise ValueError("each Candidate Reader needs explicit task-qualified acceptance")
        keys = set()
        for item in acceptance:
            if (not isinstance(item, dict) or set(item) != {"task_id", "acceptance_id"}
                    or not all(_identifier(v) for v in item.values())):
                raise ValueError("Candidate Reader acceptance requires task_id and acceptance_id")
            key = (item["task_id"], item["acceptance_id"])
            if key in keys:
                raise ValueError("duplicate Candidate Reader acceptance within one assignment")
            keys.add(key)
        ids = row.get("journey_ids")
        if (not isinstance(ids, list) or not all(_identifier(v) for v in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError("Candidate Reader journey_ids must be a list of distinct IDs")
        journeys.update(ids)
        read_issues.extend(_plan_read_issues(row, f"{path}.plan_reads"))
    if read_issues:
        from zf.runtime.product_acceptance import ReaderPlanReadsError

        raise ReaderPlanReadsError(read_issues)
    if set(checks) != allocated:
        raise ValueError("Candidate integration checks lack an assigned Reader")
    if not isinstance(spec.get("user_journeys"), list) or any(
        not isinstance(j, dict) or not _identifier(j.get("journey_id")) for j in spec["user_journeys"]
    ):
        raise ValueError("Candidate Reader assignments require stable journey IDs")
    known = {j["journey_id"] for j in spec["user_journeys"]}
    required = {j["journey_id"] for j in spec["user_journeys"] if j.get("mandatory", True)}
    if journeys - known or required - journeys:
        raise ValueError("Candidate Reader journey assignments do not cover the frozen product spec")


def configured_candidate_reader_seats(metadata: Mapping[str, Any]) -> list[str]:
    pipeline = metadata.get("task_pipeline") or {}
    team = (metadata.get("stage_teams") or {}).get("candidate_verify") or {}
    if not team and pipeline.get("mode") != "blocking":
        return []
    seats = ((pipeline.get("pools") or {}).get("verify") or {}).get("role_instances") or []
    # Approved named evidence owners are bound to the configured Verify pool.
    # Width-only teams may choose any seat in it. Ordinary stages use their
    # compiled lane pattern and width, independent of pool order.
    if team:
        members = {member["role"] for member in team.get("members", [])}
        return [seat for seat in seats if not members or seat in members]
    return list(metadata.get("candidate_reader_stage_roles", seats))


def validate_candidate_reader_inputs(spec: Mapping[str, Any], metadata: Mapping[str, Any],
                                     port_body: Callable[[str], Any]) -> None:
    """Reject an unreachable seat or input while the plan producer can still repair it."""
    from zf.runtime.artifact_read_ledger import _select_json_path
    from zf.runtime.product_acceptance import ReaderPlanReadsError
    from zf.runtime.task_scoped_plan_inputs import task_input_paths

    team = (metadata.get("stage_teams") or {}).get("candidate_verify") or {}
    seats = configured_candidate_reader_seats(metadata)
    rows = spec.get("candidate_reader_assignments") or []
    if (rows and metadata.get("flow_kind") in {"prd", "issue"}
            and (metadata.get("product_acceptance") or {}).get("mode") == "blocking"
            and metadata.get("post_verify_discovery") != "product_completeness"):
        raise ValueError(
            "Scoped Candidate Readers require product_completeness to assemble the full acceptance report. "
            "When discovery is disabled, use an unscoped full-product Verify if the approved policy allows it."
        )
    if team and len(rows) != team["width"]:
        raise ValueError("Candidate Reader roster must match the approved width and Reader seats")
    if not seats and not team:
        return
    issues = []
    bodies = {}
    for i, row in enumerate(rows):
        prefix = f"candidate_reader_assignments[{i}]"
        if row["role_instance"] not in seats:
            issues.append((f"{prefix}.role_instance",
                           f"{row['role_instance']!r} is not a configured Candidate Reader seat. Eligible: {', '.join(seats)}"))
        for port, paths in row.get("plan_reads", {}).items():
            if port not in bodies:
                bodies[port] = port_body(port)
            body = bodies[port]
            field = f"{prefix}.plan_reads.{port}"
            if body is None:
                issues.append((field, "referenced Plan port is unavailable"))
                continue
            try:
                grants = task_input_paths(body, task_id="", candidate=True)
            except ValueError as exc:
                issues.append((field, str(exc)))
                continue
            for path in paths:
                try:
                    if "$" not in grants and path not in grants:
                        raise ValueError("outside the Candidate read grant")
                    _select_json_path(body, path)
                except ValueError as exc:
                    issues.append((field, f"{path}: {exc}"))
    if issues:
        raise ReaderPlanReadsError(issues)


def bind_reader_obligations(spec: Mapping[str, Any], team: Mapping[str, Any], *, frozen: bool = False) -> dict:
    """Join authorized stage members to validated product assignments, then pin each Reader's own brief."""
    rows = spec.get("candidate_reader_assignments", [])
    members = {m["role"]: m for m in team.get("members", [])}
    if not members:
        if any("stage_obligation" in row for row in rows):
            raise ValueError("Candidate stage obligation requires an approved evidence owner")
        return dict(spec)
    if set(members) != {row["role_instance"] for row in rows}:
        raise ValueError("Candidate evidence owners must match the approved Reader instances")
    owners: dict[str, set[str]] = {}
    for row in rows:
        role = row["role_instance"]
        refs = [f"acceptance:{item['task_id']}/{item['acceptance_id']}" for item in row["acceptance"]]
        refs.extend("journey:" + key for key in row["journey_ids"])
        refs.extend("integration:" + key for key in row.get("integration_check_ids", []))
        for ref in refs:
            owners.setdefault(ref, set()).add(role)
    bound = []
    for row in rows:
        role = row["role_instance"]
        member = members[role]
        for ref in member["input_refs"]:
            if owners.get(ref) != {role}:
                raise ValueError(f"Candidate evidence {ref} must be assigned exclusively to {role}")
        if ("stage_obligation" in row or frozen) and row.get("stage_obligation") != member:
            raise ValueError(f"Candidate frozen stage obligation differs from the approved owner {role}")
        bound.append({**row, "stage_obligation": member})
    return {**spec, "candidate_reader_assignments": bound}


def external_preview_journey(spec: Mapping[str, Any]) -> str | None:
    """Identify a single Plan-bound preview reserved for the independent Reader."""
    checks = spec.get("independent_checks") or {}
    if not isinstance(checks, Mapping) or not checks.get("browser_url") or not any(
        row["journey_id"] == checks.get("journey_id") for row in spec["user_journeys"]
    ):
        return None
    entries = [entry for entry in spec["entrypoints"] if entry.get("entrypoint_id") == checks.get("entrypoint_id")]
    if len(entries) != 1:
        return None
    entry = entries[0]
    if (entry.get("stage") != "product-acceptance" or entry.get("start_owner") != "external_qa"
            or not (entry.get("browser_url") or entry.get("url"))
            or any(entry[k] != checks["browser_url"] for k in ("browser_url", "url") if k in entry)):
        return None
    return checks["journey_id"]


def candidate_preview_lines(spec: Mapping[str, Any], journey_ids=None) -> list[str]:
    """Distinguish a scoped journey's later QA preview from its current browser checks."""
    journey_id = external_preview_journey(spec)
    if not journey_id or journey_ids is not None and journey_id not in journey_ids:
        return []
    return [
        "Do not start, probe or wait for the external QA preview reserved for product-acceptance. "
        "Even for a shared AC or URL, current Candidate browser evidence remains mandatory. "
        "Report all assigned ACs and exactly the journeys and assertions in your Candidate report template. "
        "Do not add product-acceptance observations omitted from that template. For container-only checks, inspect "
        "the matching signed receipt, output and media. Report missing current evidence via the execution obstruction protocol. "
        "After Candidate verification the independent Reader must repeat the interaction on the live preview."
    ]


def candidate_obligation_lines(scope: Mapping[str, Any]) -> list[str]:
    member = scope.get("stage_obligation")
    if not member:
        return []
    return [
        f"Evidence obligation {member['obligation_id']}: {member['question']}",
        "Assigned evidence: " + ", ".join(member["input_refs"]),
        "Expected output: " + member["expected_output"],
        *(["Completion condition: " + member["completion_condition"]] if "completion_condition" in member else []),
    ]


def assigned_spec(state: Path, freeze: Mapping[str, Any]) -> dict:
    from zf.runtime.product_acceptance import product_acceptance_binding_from_package

    ref = freeze.get("plan_artifact_package_ref")
    if not ref:
        return {}
    binding = product_acceptance_binding_from_package(state, {
        "ref": ref, "sha256": freeze.get("plan_artifact_package_digest")}, validate_ports=False)
    spec = binding.get("spec", {})
    if "candidate_reader_assignments" not in spec:
        return {}
    if any(spec.get(k) != freeze.get(k) for k in ("workflow_run_id", "task_map_generation")):
        raise ValueError("Candidate Reader assignments belong to another Run or task map")
    return spec


def approved_roster_ref(state_dir: Path, events, freeze: Mapping[str, Any], spec: Mapping[str, Any]) -> dict:
    from zf.runtime.orchestrator_agent_run_plan import current_run_plan_admission

    admitted = current_run_plan_admission(events, require_kernel=True, **{k: str(freeze.get(k) or "") for k in
        ("workflow_run_id", "task_map_generation", "plan_artifact_package_ref", "plan_artifact_package_digest")})
    digest = canonical_json_sha256(spec.get("candidate_reader_assignments", []))
    ref = admitted.get("execution_plan_ref") or {}
    if not ref.get("sha256") or not ref.get("ref") or admitted.get("candidate_reader_assignments_digest") != digest:
        raise ValueError("frozen Candidate Reader roster lacks the current OA decision")
    from zf.runtime.orchestrator_agent_run_plan import EXECUTION_PLAN_SCHEMA
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref
    frozen_plan = hydrate_sidecar_ref(state_dir, ref).payload
    identity = frozen_plan.get("identity", {}) if isinstance(frozen_plan, dict) else {}
    if (not identity or frozen_plan.get("schema_version") != EXECUTION_PLAN_SCHEMA
            or frozen_plan.get("candidate_reader_assignments_digest") != digest
            or any(identity.get(k) != freeze.get(k) for k in ("workflow_run_id", "task_map_generation",
                                                               "plan_artifact_package_ref", "plan_artifact_package_digest"))):
        raise ValueError("immutable OA execution plan differs from its Candidate Reader approval")
    return {"candidate_reader_assignments_digest": digest, "execution_plan_ref": ref}


def validate_acceptance_coverage(rows: list[dict], criteria: list[dict], *, all_declared: bool = True) -> None:
    assigned = {(ac["task_id"], ac["acceptance_id"]) for row in rows for ac in row["acceptance"]}
    known = {(r["source_task_id"], r["source_acceptance_id"]) for r in criteria}
    if len(known) != len(criteria):
        raise ValueError("Candidate Reader cannot bind duplicate source AC identities")
    required = known if all_declared else {
        (r["source_task_id"], r["source_acceptance_id"]) for r in criteria if r.get("mandatory", True)}
    if assigned - known or required - assigned:
        raise ValueError(f"Candidate Reader AC coverage mismatch: missing={sorted(required-assigned)}, "
                         f"unknown={sorted(assigned-known)}")


def plan_acceptance_criteria(task_map: Mapping[str, Any]) -> tuple[list, list[dict]]:
    """Resolve task-qualified criteria shared by Reader assignments and boundary checks."""
    criteria = []
    tasks = next((task_map[k] for k in ("tasks", "children", "task_order", "order")
                  if isinstance(task_map.get(k), list)), [])
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError("scoped Candidate plan needs structured tasks and stable acceptance IDs")
        task_id = task.get("task_id") or task.get("id") or task.get("task")
        if not _identifier(task_id):
            raise ValueError("scoped Candidate plan needs stable task IDs")
        acs = task.get("acceptance_criteria") or task.get("acceptance")
        if not isinstance(acs, list) or not acs:
            raise ValueError(f"scoped Candidate plan needs structured acceptance for {task_id}")
        for ac in acs:
            ac_id = (ac.get("id") or ac.get("acceptance_id")) if isinstance(ac, dict) else None
            if not _identifier(ac_id):
                raise ValueError(f"scoped Candidate plan needs stable acceptance IDs for {task_id}")
            criteria.append({"source_task_id": task_id, "source_acceptance_id": ac_id,
                             "mandatory": ac.get("mandatory", True)})
    return tasks, criteria


def validate_plan_assignment_coverage(spec: Mapping[str, Any], task_map: Mapping[str, Any]) -> None:
    """The Plan must name stable AC IDs before assigning independent reviewers."""
    if "candidate_reader_assignments" not in spec:
        return
    preview = external_preview_journey(spec)
    if preview and any(j["journey_id"] == preview and (
        j.get("stage") == "product-acceptance"
        or any(a.get("stage") == "product-acceptance" for a in j["assertions"])
    ) for j in spec["user_journeys"]):
        from zf.runtime.candidate_reader_report import partition_candidate_journeys

        for row in spec["candidate_reader_assignments"]:
            if preview in row["journey_ids"] and not partition_candidate_journeys(spec, row)[1]:
                raise ValueError(
                    f"Assign live journey {preview!r} and a mandatory frozen browser check on the same "
                    f"entrypoint to the same Reader ({row['role_instance']!r})."
                )
    tasks, criteria = plan_acceptance_criteria(task_map)
    known_tasks = {r["source_task_id"] for r in criteria}
    checks = integration_checks(spec).values()
    if any(set(c["task_ids"]) - known_tasks for c in checks):
        raise ValueError("Candidate integration check names a task outside the Plan")
    from zf.runtime.candidate_scope_review import validate_regression_paths

    for check in checks:
        validate_regression_paths(tasks, check.get("regression_paths", []), participants=check["task_ids"])
    validate_acceptance_coverage(spec["candidate_reader_assignments"], criteria)
    _validate_scoped_commands(tasks)


def _validate_scoped_commands(tasks: list[dict]) -> None:
    """Check the same command groups as the frozen Candidate before starting writers."""
    from zf.runtime.plan_matrix_admission import _refs
    from zf.runtime.verification_commands import task_map_verification_commands

    # The registry projects shared commands into tasks that cite their IDs.
    # Candidate aggregation then joins forward and reverse links by literal and tier.
    referenced = {
        ref for task in tasks for ac in task.get("acceptance_criteria") or task["acceptance"]
        for ref in _refs(ac, "verification_command_ids", "command_ids", "verification_commands")
    }
    bound = set()
    required = {}
    for task in tasks:
        task_id = task.get("task_id") or task.get("id") or task.get("task")
        local = {ac.get("id") or ac.get("acceptance_id")
                 for ac in task.get("acceptance_criteria") or task["acceptance"]}
        for command in task_map_verification_commands(task):
            key = (command["command_digest"], command["tier"])
            if command["id"] in referenced or local.intersection(command["acceptance_ids"]):
                bound.add(key)
            elif command["owner"] != "impl_self_check":
                required.setdefault(key, (task_id, command["id"]))
    for key, (task_id, command_id) in required.items():
        if key not in bound:
            raise ValueError(
                f"{task_id}.validation.commands[{command_id}].acceptance_ids lacks a binding for scoped "
                "Candidate verification. Bind the command to the applicable task acceptance IDs and "
                "cite its ID in verification_command_ids. Mirror both links in the test and acceptance "
                "matrices. Keep the local checks and the full suite."
            )


def scope_reader_contract(aggregate: dict, spec: dict, *, role: str, target: str, all_declared: bool = True) -> dict:
    """Narrow the authenticated snapshot before the attempt's target and input manifest are pinned."""
    rows = spec["candidate_reader_assignments"]
    criteria = aggregate["acceptance_criteria"]
    validate_acceptance_coverage(rows, criteria, all_declared=all_declared)
    row = next((r for r in rows if r["role_instance"] == role), None)
    if row is None:
        raise ValueError(f"Candidate Reader {role!r} lacks an approved assignment")
    ids = {candidate_acceptance_id(a["task_id"], a["acceptance_id"]) for a in row["acceptance"]}
    selected = [a for a in criteria if a["acceptance_id"] in ids]
    if {a["acceptance_id"] for a in selected} != ids:
        raise ValueError("Candidate Reader AC identity differs from the frozen contract")
    reader_tasks = {a["task_id"] for a in row["acceptance"]}
    commands = []
    for command in aggregate["verification_commands"]:
        linked = set(command["acceptance_ids"])
        if not linked:
            # A task hint can scope legacy static checks, but cannot grant
            # acceptance authority to an explicitly owned verification.
            if command.get("owner") == "candidate_verify":
                # This invalidates the shared freeze for every Reader. Route it through
                # the existing batch authority incident instead of per-role test failures.
                from zf.runtime.candidate_verification_authority import CandidateVerificationAuthorityError

                raise CandidateVerificationAuthorityError(
                    "scoped Candidate commands require an explicit AC binding: " + command["command_id"]
                )
            source_tasks = set(command.get("source_task_ids") or [])
            if source_tasks:
                if source_tasks & reader_tasks:
                    commands.append({**command, "acceptance_ids": []})
                continue
            if len(rows) == 1:
                commands.append({**command, "acceptance_ids": []})
                continue
            raise ValueError("scoped Candidate commands require an explicit AC binding: " + command["command_id"])
        if linked & ids:
            commands.append({**command, "acceptance_ids": sorted(linked & ids)})
    checks = integration_checks(spec)
    assigned_checks = [checks[i] for i in row.get("integration_check_ids", [])]
    for check in assigned_checks:
        if not set(check["task_ids"]) <= {a["source_task_id"] for a in criteria}:
            raise ValueError("Candidate integration check references a task outside the frozen contract")
        check_ac = integration_acceptance_id(check["check_id"])
        selected.append({"acceptance_id": check_ac, "statement": check["assertion"], "text": check["assertion"], "mandatory": True,
                         "verification_owner": "candidate_verify", "verification_tier": "integration",
                         "integration_check_id": check["check_id"], "task_ids": check["task_ids"]})
        ids.add(check_ac)
    human_ids = sorted(a["acceptance_id"] for a in selected if a.get("verification_owner") == "human")
    scope = {
        **({"human_acceptance_ids": human_ids} if human_ids else {}),
        **({"integration_check_ids": list(row["integration_check_ids"])} if assigned_checks else {}),
        "role_instance": role, "task_ids": sorted({a["task_id"] for a in row["acceptance"]} |
                                                {t for c in assigned_checks for t in c["task_ids"]}),
        "acceptance_ids": sorted(ids), "journey_ids": list(row["journey_ids"]),
        "candidate_event_id": aggregate["candidate_event_id"], "target_commit": target,
        "plan_artifact_package_digest": aggregate["plan_artifact_package_digest"],
        "assignments_digest": canonical_json_sha256(rows), "parent_contract_digest": canonical_json_sha256(aggregate),
        "plan_reads": row.get("plan_reads", {}),
        **({"stage_obligation": row["stage_obligation"]} if "stage_obligation" in row else {}),
    }
    aggregate.update(acceptance_criteria=selected, verification_commands=commands,
                     verification_command=commands[0]["command"] if commands else "",
                     verification_tiers=list(dict.fromkeys(c["tier"] for c in commands)),
                     contract_revision="candidate-contract-r" + canonical_json_sha256([
                         aggregate["contract_revision"], scope])[:20],
                     candidate_reader_scope=scope,
                     behavior="Verify the assigned acceptance criteria and journeys on the frozen candidate.")
    if human_ids:
        aggregate["behavior"] += " Keep human-owned rows as not_applicable. Do not certify their outcomes."
    return scope


def scope_plan_reads(sources: list[dict], scope: Mapping[str, Any], state_dir: Path) -> dict[str, list[str]]:
    """Pin narrower mandatory reads without widening a source's on-demand grants."""
    from zf.runtime.artifact_read_ledger import _select_json_path
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    declared = scope.get("plan_reads", {})
    ports = {s["source_id"].removeprefix("plan-port-"): s for s in sources}
    if set(declared) - set(ports):
        raise ValueError("Candidate Reader plan_reads names an unbound Plan port")
    selections = {}
    for name, source in ports.items():
        if name not in declared and name != "product_acceptance_spec":
            continue
        paths = list(declared.get(name, []))
        source_id = source["source_id"]
        if not paths and name != "product_acceptance_spec":
            selections[source_id] = []
            continue
        allowed = source["allowed_paths"]
        body = hydrate_sidecar_ref(state_dir, {"ref": source["ref"], "sha256": source["sha256"]}).payload
        if name == "product_acceptance_spec":
            defaults = [f"$.{key}" for key in ("entrypoints", "assembly_owner", "provider_qualification")
                      if key in body]
            defaults += [f"$.user_journeys[{i}]" for i, j in enumerate(body["user_journeys"])
                      if j["journey_id"] in scope["journey_ids"]]
            for path in defaults:
                # A port can grant a whole collection, but no indexed reads. In
                # that case request the narrowest existing grant containing it.
                if "$" not in allowed and path not in allowed:
                    parents = [p for p in allowed if path.startswith((p + "[", p + "."))]
                    if parents:
                        path = max(parents, key=len)
                paths.append(path)
        for path in paths:
            if "$" not in allowed and path not in allowed:
                raise ValueError(f"Candidate Reader path outside frozen selection: {name} {path}")
            _select_json_path(body, path)
        selections[source_id] = list(dict.fromkeys(paths))
    return selections
