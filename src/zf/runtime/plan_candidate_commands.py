"""Acceptance and rolling-smoke command contracts for Plan candidates."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any


def bound_container_commands(policy: Mapping, trigger: Mapping, state_dir: Path) -> list[str]:
    """Older validation requests pinned the route only in the approved config snapshot."""
    execution = policy.get("execution") or {}
    if "container_commands" in execution:
        return execution["container_commands"]
    ref = trigger.get("effective_config_ref")
    if not ref:
        return []
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    if not isinstance(ref, dict) or not ref.get("sha256") or ref["sha256"] != trigger.get("effective_config_digest"):
        raise ValueError("Candidate routing requires the bound effective configuration digest")
    resolved = hydrate_sidecar_ref(state_dir, ref)
    snapshot = resolved.payload
    if (not resolved.ok or not isinstance(snapshot, dict)
            or snapshot.get("schema_version") != "effective-config-snapshot.v1"):
        raise ValueError("Candidate routing requires a valid effective configuration snapshot")
    config = snapshot.get("config")
    runtime = config.get("runtime") if isinstance(config, dict) else None
    if not isinstance(runtime, dict) or not isinstance(runtime.get("execution_preflight", {}), dict):
        raise ValueError("Invalid execution preflight policy in the effective configuration")
    commands = runtime.get("execution_preflight", {}).get("container_commands", [])
    if not isinstance(commands, list) or any(not isinstance(cmd, str) for cmd in commands):
        raise ValueError("Invalid container command list in the effective configuration")
    return commands


def review_candidate_container_coverage(
    tasks: list[dict], *, spec: Mapping, policy: Mapping, trigger: Mapping, state_dir: Path,
    warnings: list[dict[str, str]], matrix: Mapping,
) -> list[dict[str, Any]]:
    """Check the exact command set of each Reader requiring a container handoff."""
    from zf.runtime.candidate_probe_order import ordered_probes

    ordered = "command_order" in matrix
    frozen = policy.get("frozen_candidate_reader")
    host = policy.get("host_verification_commands") or []
    checks = spec.get("independent_checks")
    # A URL describes an acceptance journey, not permission to run a browser.
    # Local verification can still be valid, so request confirmation rather than
    # inventing a container requirement or dispatching an unapproved command.
    if (frozen and isinstance(checks, Mapping) and checks.get("browser_url")
            and not (policy.get("execution") or {}).get("reader_browser_enabled")
            and not any(row.get("command") in host for task in tasks for row in _command_rows(task)
                        if row.get("tier") == "e2e" and row.get("owner") == "candidate_verify")):
        _error(warnings, "browser_execution_unconfirmed", "plan_ports.product_acceptance_spec.independent_checks",
               "Confirm a sandboxed browser and preview owner before approval. No Reader browser or "
               "host-authorized Candidate e2e command was identified. For a protected container check, "
               "run zf doctor execution --require-browser and bind the exact approved command.")
    if not host or not frozen:
        if ordered:
            return [{"code": "candidate_command_order_invalid", "field": "test_matrix.command_order",
                     "message": "Ordered checks require an authorized frozen Candidate Reader"}]
        return []
    from zf.runtime.candidate_reader_assignments import candidate_acceptance_id
    from zf.runtime.candidate_verification_authority import candidate_verification_rows
    from zf.runtime.execution_preflight import reader_container_coverage
    from zf.runtime.task_contract_snapshot import bind_default_verification_commands, normalize_acceptance_criteria
    from zf.runtime.verification_commands import task_map_verification_commands

    errors: list[dict[str, Any]] = []
    try:
        container = bound_container_commands(policy, trigger, state_dir)
        if not container and not ordered:
            return []
        snapshots = []
        sources: dict[tuple[str, str], list[str]] = {}
        for task in tasks:
            task_id = task["task_id"]
            commands = task_map_verification_commands(task)
            criteria = normalize_acceptance_criteria(
                task["acceptance_criteria"], task_id=task_id, contract_revision="plan-preflight",
                verification_tiers=task["verification_tiers"],
            )
            bind_default_verification_commands(criteria, commands)
            for cmd in commands:
                cmd["command_id"] = cmd["id"]
                if cmd["owner"] != "human":
                    sources.setdefault((cmd["command_digest"], cmd["tier"]), []).append(f"{task_id}/{cmd['id']}")
            snapshots.append({"task_id": task_id, "acceptance_criteria": criteria, "verification_commands": commands})
        _, aggregate = candidate_verification_rows(snapshots)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _error(errors, "candidate_container_scope_invalid", "task_map.tasks", str(exc))
        return errors

    def check_ids(rows: list[dict]) -> list[str]:
        return [name for cmd in rows for name in sources[cmd["command_digest"], cmd["tier"]]]

    needs_container = False
    for reader in spec.get("candidate_reader_assignments") or [None]:
        required = aggregate
        role = "full Candidate"
        if reader:
            role = reader["role_instance"]
            ids = {candidate_acceptance_id(ac["task_id"], ac["acceptance_id"]) for ac in reader["acceptance"]}
            required = [cmd for cmd in aggregate if ids.intersection(cmd["acceptance_ids"])]
        routed, missing = reader_container_coverage(required, container_commands=container, host_commands=host)
        if ordered:
            try:
                if not routed:
                    raise ValueError("Ordered probes require a configured container-only check")
                if len(spec.get("candidate_reader_assignments") or []) > 1 or required != aggregate:
                    raise ValueError("Ordered probes require a single Candidate Reader")
                ordered_probes(matrix, aggregate, host)
            except (ValueError, KeyError, TypeError) as exc:
                _error(errors, "candidate_command_order_invalid", "test_matrix.command_order", str(exc))
                return errors
        needs_container |= bool(routed)
        if routed and missing:
            from zf.runtime.plan_coverage_notice import CODE

            gaps = check_ids(missing)
            errors.append({
                "code": CODE, "field": "task_map.tasks", "reader": role, "missing_checks": gaps,
                "message": f"Reader {role} needs container-only checks [{', '.join(check_ids(routed))}]. Its frozen "
                           f"Candidate also requires [{', '.join(gaps)}] outside runtime.host_verification.commands. "
                           "Host handoff requires the full Reader command set, including bound task checks. "
                           "Keep every criterion and check. Assign local criteria to a separate eligible Reader "
                           "if permitted, or request explicit owner authorization for the exact missing commands.",
            })
    if needs_container and not errors:
        from zf.runtime.product_preview import preview_owner_warning, preview_scope_conflict

        if conflict := preview_scope_conflict(spec, container_commands=container):
            _error(errors, "independent_preview_scope_conflict", "plan_ports.product_acceptance_spec.entrypoints",
                   conflict)
        elif warning := preview_owner_warning(spec):
            _error(warnings, "independent_preview_owner_unconfirmed", "plan_ports.product_acceptance_spec.entrypoints",
                   warning)
    return errors


def _claim_acceptance_command_errors(
    task_map: Mapping[str, Any], *, host_commands: Collection[str] = (),
) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    claims = {
        str(item.get("goal_claim_id") or item.get("id") or "").strip()
        for item in task_map.get("goal_claims", [])
        if isinstance(item, Mapping) and bool(item.get("mandatory", True))
    }
    command_ids = {
        str(row.get("id") or row.get("command_id") or "").strip(): row
        for task in task_map.get("tasks", [])
        if isinstance(task, Mapping)
        for row in _command_rows(task)
        if str(row.get("id") or row.get("command_id") or "").strip()
    }
    for task in task_map.get("tasks", []):
        if not isinstance(task, Mapping):
            continue
        task_id = str(task.get("task_id") or task.get("id") or "<unknown>")
        task_claims = {
            str(value).strip() for value in task.get("goal_claim_ids", [])
            if str(value).strip()
        }
        criteria = task.get("acceptance_criteria")
        criteria = criteria if isinstance(criteria, list) else []
        if (not claims or task_claims & claims) and not criteria:
            _error(errors, "claim_acceptance_missing", task_id, "claim-owning task has no acceptance criteria")
            continue
        commands = _command_rows(task)
        for index, criterion in enumerate(criteria):
            if not isinstance(criterion, Mapping) or not bool(criterion.get("mandatory", True)):
                continue
            path = f"{task_id}.acceptance_criteria[{index}]"
            for field in ("id", "verification_owner", "verification_tier"):
                if not str(criterion.get(field) or "").strip():
                    _error(errors, f"acceptance_{field}_missing", f"{path}.{field}", f"mandatory acceptance criterion requires {field}")
            refs = [
                str(value).strip()
                for value in criterion.get("verification_command_ids", [])
                if str(value).strip()
            ]
            immutable_baseline = (
                str(criterion.get("evidence_mode") or "")
                == "immutable_baseline_only"
            )
            if immutable_baseline:
                if refs:
                    _error(
                        errors,
                        "immutable_baseline_command_refs_present",
                        f"{path}.verification_command_ids",
                        "immutable E2E baseline must be command-free; keep downstream "
                        "runtime audits outside this criterion's command ids",
                    )
                if not _is_pinned_immutable_baseline(criterion):
                    _error(
                        errors,
                        "immutable_baseline_evidence_unpinned",
                        f"{path}.evidence_refs",
                        "immutable E2E baseline requires tier e2e, a pinned git commit, "
                        "and retained artifact evidence",
                    )
            elif not refs:
                _error(errors, "acceptance_command_missing", f"{path}.verification_command_ids", "mandatory acceptance criterion requires command ids")
            elif (criterion.get("verification_owner") in {"impl_self_check", "task_verify"}
                  and all(command_ids.get(key, {}).get("owner") in {"human", "candidate_verify"} for key in refs)):
                _error(
                    errors, "local_acceptance_requires_local_command", f"{path}.verification_command_ids",
                    f"{criterion.get('id')} only references downstream commands. Bind a task-local check "
                    "and keep independent or manual evidence under its original downstream owner.",
                )
            for command_id in refs:
                if command_id not in command_ids:
                    _error(errors, "acceptance_command_unknown", f"{path}.verification_command_ids", f"unknown verification command {command_id!r}")
        for command in commands:
            command_id = str(
                command.get("id") or command.get("command_id") or ""
            ).strip()
            if not command_id:
                continue
            executable = str(command.get("command") or command.get("cmd") or "").strip()
            if str(command.get("owner") or "").strip() == "candidate_verify" and executable in host_commands:
                from zf.runtime.host_evidence_media import required_media_paths

                try:
                    required_media_paths(command)
                except ValueError as exc:
                    _error(errors, "host_producer_path_invalid",
                           f"{task_id}.validation.commands[{command_id}].producer_paths",
                           f"{exc}; declare individual files relative to ZF_EVIDENCE_DIR")
            for field in ("owner", "tier"):
                if not str(command.get(field) or "").strip():
                    _error(errors, f"command_{field}_missing", f"{task_id}.validation.commands[{command_id}].{field}", f"verification command requires {field}")
    return errors


def _is_pinned_immutable_baseline(criterion: Mapping[str, Any]) -> bool:
    """Allow command-free E2E claims only when immutable evidence is pinned."""

    if (
        str(criterion.get("evidence_mode") or "")
        != "immutable_baseline_only"
        or str(criterion.get("verification_tier") or "") != "e2e"
    ):
        return False
    evidence_refs = {
        str(value).strip()
        for value in criterion.get("evidence_refs", [])
        if str(value).strip()
    }
    pinned_commits = [
        value.removeprefix("git:")
        for value in evidence_refs
        if value.startswith("git:")
    ]
    has_pinned_commit = any(
        len(value) in {40, 64}
        and all(character in "0123456789abcdef" for character in value.lower())
        for value in pinned_commits
    )
    has_artifact_evidence = any(
        value.startswith("artifacts/") for value in evidence_refs
    )
    return has_pinned_commit and has_artifact_evidence


def _command_rows(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    validation = task.get("validation")
    values = [
        validation.get("commands") if isinstance(validation, Mapping) else None,
        task.get("verification_commands"),
        task.get("verify_commands"),
    ]
    return [
        row
        for value in values
        if isinstance(value, list)
        for row in value
        if isinstance(row, Mapping)
    ]


def _rolling_smoke_command_errors(
    task_map: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    task_pipeline = (
        metadata.get("task_pipeline")
        if isinstance(metadata, Mapping)
        and isinstance(metadata.get("task_pipeline"), Mapping)
        else {}
    )
    candidate = (
        task_pipeline.get("candidate")
        if isinstance(task_pipeline.get("candidate"), Mapping)
        else {}
    )
    if str(candidate.get("rolling_smoke") or "") != "required":
        return []

    errors: list[dict[str, str]] = []
    for task in task_map.get("tasks", []):
        if not isinstance(task, Mapping):
            continue
        task_id = str(task.get("task_id") or task.get("id") or "<unknown>")
        marked = [
            command
            for command in _command_rows(task)
            if command.get("rolling_smoke") is True
        ]
        if not marked:
            _error(
                errors,
                "rolling_smoke_command_missing",
                f"{task_id}.validation.commands",
                "v4 Task Pipeline requires an explicitly marked rolling-smoke command",
            )
            continue
        for command in marked:
            command_id = str(
                command.get("id")
                or command.get("command_id")
                or "<unknown>"
            )
            field = f"{task_id}.validation.commands[{command_id}]"
            if command.get("deterministic") is not True:
                _error(
                    errors,
                    "rolling_smoke_not_deterministic",
                    f"{field}.deterministic",
                    "rolling-smoke command must be deterministic",
                )
            if command.get("reusable") is not True:
                _error(
                    errors,
                    "rolling_smoke_not_reusable",
                    f"{field}.reusable",
                    "rolling-smoke command must be reusable",
                )
            tier = str(command.get("tier") or "")
            if tier not in {"static", "runtime"}:
                _error(
                    errors,
                    "rolling_smoke_tier_invalid",
                    f"{field}.tier",
                    "rolling-smoke command tier must be static or runtime",
                )
    return errors


def rolling_smoke_command_errors(
    task_map: Mapping[str, Any],
    *,
    metadata: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    """Expose the candidate rolling-smoke policy for revised task maps."""

    return _rolling_smoke_command_errors(task_map, metadata=metadata)


def _error(errors: list[dict[str, str]], code: str, field: str, message: str) -> None:
    errors.append({"code": code, "field": field, "message": message})
