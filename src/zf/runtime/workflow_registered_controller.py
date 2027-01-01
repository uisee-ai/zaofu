"""Registered, digest-bound controller assembly for reviewed config proposals.

The agent selects a catalog entry and project checks. Code binds project facts;
neither discovery nor assembly applies config, installs skills, or starts a Run.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Mapping

import yaml

from zf.runtime.workflow_request_identity import is_chat_source
from zf.runtime.workflow_requirement_specs import issue_delivery_choice
from zf.core.config.loader import (
    _config_env_map,
    _expand_env_vars,
    _load_profile_source_documents,
    _profile_source_refs_from_documents,
    load_config,
)
from zf.core.config.plan_review import resolve_plan_review
from zf.core.config.render import renderable_config_to_primitive
from zf.core.profile.flows import _catalog_entries, flow_path
from zf.runtime.execution_profiles import execution_profile_catalog


_FAMILIES = {"IssueFlow": "issueRef", "PrdFlow": "prdRef", "RefactorFlow": "objectiveRef"}
CONTROLLER_PARAMETERS = frozenset({"controller_id", "controller_digest", "verification_commands", "candidate_verify_width"})


def _documents(path: Path) -> list[dict[str, Any]]:
    env = _config_env_map(path)
    documents = list(yaml.load_all(_expand_env_vars(path.read_text(), env), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)))
    profiles, _ = _load_profile_source_documents(
        path, _profile_source_refs_from_documents(documents), env=env,
    )
    return [d for d in [*profiles, *documents] if isinstance(d, dict)]


def _digest(documents: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(documents, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


_VERSION = re.compile(r"(?<![a-z0-9])(?:PRD|Issue)(?:[ \-]+(?:Light|Standard))?[ \-]+v?\d+\.\d+(?:\.\d+)?(?![a-z0-9]|\.\d)", re.I)


def workflow_version_quotes(text: str) -> list[str]:
    """Capture explicit workflow literals only. Other version numbers are project data."""
    # Keep the most specific original quote for a given family/version.
    # An unspecified topology is compatible with either, never both at once.
    pins: dict[tuple[str, str], dict[str, str]] = {}
    for quote in _VERSION.findall(text):
        words = re.split(r"[ \-]+", quote.lower())
        key = (words[0], words[-1].removeprefix("v"))
        topology = words[1] if len(words) == 3 else ""
        group = pins.setdefault(key, {})
        if topology or not group:
            group.pop("", None)
            group.setdefault(topology, quote)
    return [quote for group in pins.values() for quote in group.values()]


def check_workflow_version(requirement: Mapping[str, Any], family: str, version: str, topology: str) -> None:
    for item in requirement.get("constraints") or []:
        if not isinstance(item, str) or not item.startswith("Workflow version: "):
            continue
        quote = item.removeprefix("Workflow version: ")
        if not _VERSION.fullmatch(quote):
            continue
        wanted = re.search(r"\d+\.\d+(?:\.\d+)?$", quote).group()
        expected_family = "PrdFlow" if quote.lower().startswith("prd") else "IssueFlow"
        if ("light" in quote.lower() and topology != "light") or ("standard" in quote.lower() and topology == "light"):
            raise ValueError(f"Workflow requires {quote}, selected topology {topology or 'unknown'}")
        if family != expected_family or not (version == wanted or version.startswith(wanted + ".")):
            raise ValueError(f"Workflow requires {quote}, selected {family} {version or 'unversioned'}")


def project_delivery_policies(base_path: Path) -> dict[str, str]:
    """Only an explicit policy overrides the controller. A parser default is not an owner choice."""
    if not base_path.is_file():
        return {}
    result = {}
    for doc in _documents(base_path):
        family = doc.get("kind")
        if family in {"IssueFlow", "PrdFlow"}:
            spec = doc.get("spec") or {}
            policy = spec.get("deliveryPolicy") or spec.get("delivery_policy")
            if policy:
                result[family] = policy
    return result


def _delivery_policies(path: Path | None, requirement: Mapping[str, Any] | None) -> dict[str, str]:
    policies = project_delivery_policies(path) if path else {}
    if requirement and requirement.get("confirmed") and (choice := issue_delivery_choice(requirement)):
        if policies.setdefault("IssueFlow", choice) != choice:
            raise ValueError("Project Issue delivery policy changed. Review the request again.")
    return policies


def controller_catalog(
    *, project_path: Path | None = None, requirement: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Expose only explicitly opted-in, loadable controller packages."""
    result = {}
    policies = _delivery_policies(project_path, requirement)
    for entry in _catalog_entries():
        path = entry.path
        # Avoid reparsing/expanding non-assembly examples on the HTTP enqueue path.
        if entry.assembly != "project-bound-v1":
            continue
        documents = _documents(path)
        flows = [d for d in documents if d.get("kind") in _FAMILIES]
        if len(flows) != 1:
            raise ValueError("registered controller requires exactly one Flow")
        config = load_config(path)
        flow = flows[0]
        if (requirement and requirement.get("kind") in ("prd", "auto") and requirement.get("confirmed") is True
                and requirement.get("task_input_binding") and flow["kind"] == "PrdFlow"):
            # Do not offer a single-task controller that its own writer would reject.
            # Explicit topology/version requests still go through check_workflow_version.
            from zf.runtime.light_prd_admission import light_prd_conflict, light_prd_limits

            if light_prd_conflict(
                light_prd_limits(config), requirement.get("acceptance") or [], requirement.get("scope") or [],
            ):
                continue
        from zf.runtime.workflow_proposal_projection import completion_profile
        from zf.core.config.stage_teams import authorized_judges
        completion = completion_profile({}, {"effective_flow_metadata": config.workflow.flow_metadata})
        result[entry.id] = {
            "id": entry.id, "digest": _digest(documents),
            **({"product_milestone_policy": config.workflow.product_milestone_policy}
               if config.workflow.product_milestone_policy else {}),
            "label": entry.label, "description": entry.description,
            "flow_family": flow["kind"], "version": flow.get("metadata", {}).get("version", ""),
            "lanes": flow["spec"].get("lanes"),
            "topology": config.workflow.flow_metadata.get("topology", "fanout"),
            "independent_product_role": (config.workflow.flow_metadata.get("product_acceptance") or {}).get("independent_role"),
            "tier": getattr(config.workflow.kind_routes.get(config.workflow.flow_metadata["flow_kind"]), "default_tier", ""),
            "normal_frontier_owner": config.workflow.orchestration.normal_frontier_owner,
            "task_pipeline": flow["spec"].get("taskPipeline", {}),
            "roles": sorted({str(r.instance_id or r.name) for r in config.roles}),
            "authorized_judges": authorized_judges(config),
            "reader_roles": sorted({str(r.instance_id or r.name) for r in config.roles if r.role_kind == "reader"}),
            "skills": sorted({str(s) for r in config.roles for s in r.skills}),
            "profiles": sorted(execution_profile_catalog(config)),
            "completion_profile": {
                "id": completion["id"], "delivery_policy": policies.get(flow["kind"], completion["delivery_policy"]),
                "completion_threshold": completion["completion_threshold"],
            },
            "assembly": "Replaces the controller configuration after explicit config approval. "
                        "Preserves project/session/local skill sources, snapshots only missing controller skills; "
                        "binds Requirement paths, current Git "
                        "branch and project verification_commands. Keeps controller gates and limits.",
        }
    return result


def selected_controller(
    parameters: Mapping[str, Any], *, family: str, catalog: Mapping[str, Any],
) -> dict[str, Any] | None:
    """No capability expansion without an exact registered package selection."""
    if not (set(parameters) & CONTROLLER_PARAMETERS):
        return None
    identity = parameters.get("controller_id")
    entry = catalog.get(identity) if isinstance(identity, str) else None
    if not entry or parameters.get("controller_digest") != entry["digest"]:
        raise ValueError("registered controller identity/digest is missing, unknown or stale")
    if family != entry["flow_family"]:
        raise ValueError("registered controller Flow family mismatch")
    if "task_pipeline" in parameters or parameters.get("lanes", entry["lanes"]) != entry["lanes"]:
        raise ValueError("registered controller selection preserves its lanes and pipeline; use a separate config revision")
    if entry.get("topology") == "light":
        approval = parameters.get("approval_requirements")
        if isinstance(approval, Mapping) and approval.get("plan") == "required":
            raise ValueError("light controller has no Plan stage for required owner approval")
        if {"plan_mode", "plan_critic_enabled", "plan_review", "stage_teams"} & parameters.keys():
            raise ValueError("light controller has no Plan or stage teams")
    elif entry.get("tier") == "light" and (
        parameters.get("plan_mode", "task_map_only") != "task_map_only"
        or parameters.get("skip_scan", True) is not True
    ):
        raise ValueError("light PRD requires task_map_only and skip_scan")
    commands = parameters.get("verification_commands")
    width = parameters.get("candidate_verify_width")
    if width is not None and (type(width) is not int or not 1 <= width <= int(entry["lanes"])
                              or entry["task_pipeline"].get("mode") != "blocking"):
        raise ValueError("candidate_verify_width must fit the registered blocking controller (1..lanes)")
    if (not isinstance(commands, list) or not 1 <= len(commands) <= 16
            or any(not isinstance(c, str) or not c.strip() or len(c) > 4096 or "\x00" in c for c in commands)):
        raise ValueError("registered controller requires 1..16 project verification_commands")
    return dict(entry)


def admit_capabilities(
    parameters: Mapping[str, Any], family: str, catalog: Mapping[str, Any],
    roles: list[str], skills: list[str], profiles: list[str],
) -> None:
    allowed = selected_controller(parameters, family=family, catalog=catalog.get("registered_controllers", {})) or catalog
    if "stage_teams" in parameters:
        from zf.core.config.stage_teams import normalize_stage_teams, team_roles

        if family != "PrdFlow":
            raise ValueError("stage_teams requires PrdFlow")
        teams = normalize_stage_teams(parameters["stage_teams"])
        if "judge" in teams and teams["judge"]["author"] not in allowed.get("authorized_judges", []):
            raise ValueError("judge.author requires a registered authorized Judge")
        chosen = team_roles(teams)
        if chosen - set(allowed.get("reader_roles", [])):
            raise ValueError("stage_teams selections require registered reader instances")
        if chosen - set(roles):
            raise ValueError("stage_teams roles must be included in requested_roles")
    for label, requested in (("role", roles), ("skill", skills), ("profile", profiles)):
        unknown = sorted(set(requested) - set(allowed[label + "s"]))
        if unknown:
            raise ValueError(f"workflow synthesis requested unknown {label}(s): " + ", ".join(unknown))


def bound_controller_candidate(
    state_dir: Path, request: Mapping[str, Any], base_path: Path, candidate_path: Path,
    synthesis_result_ref: Mapping[str, Any] | None, flow_kind: str,
    *, preview_review_ref: Mapping[str, Any] | None = None,
) -> Path:
    from zf.runtime.workflow_proposal import (
        WorkflowProposalError, cleanup_synthesized_workflow_candidate, materialize_synthesized_workflow_candidate,
    )
    generated = materialize_synthesized_workflow_candidate(
        state_dir, request=request, base_config_path=base_path,
        synthesis_result_ref=synthesis_result_ref, flow_kind=flow_kind,
    )
    if preview_review_ref is not None:
        from zf.runtime.workflow_review_controller import bound_reviewed_controller_candidate
        try:
            return bound_reviewed_controller_candidate(
                state_dir, request, base_path, candidate_path, synthesis_result_ref, preview_review_ref,
            )
        finally:
            cleanup_synthesized_workflow_candidate(generated, base_config_path=base_path)
    if candidate_path != base_path and candidate_path.read_bytes() != generated.read_bytes():
        cleanup_synthesized_workflow_candidate(generated, base_config_path=base_path)
        raise WorkflowProposalError("config candidate does not match the admitted registered controller")
    return generated


def _project_path(root: Path, value: Any, *, field: str, file: bool = False) -> str:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"registered controller requires Requirement {field}")
    path = Path(raw)
    path = path if path.is_absolute() else root / path
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"controller {field} must stay inside the project") from exc
    if file and not path.is_file():
        raise ValueError(f"controller {field} must be an existing project file")
    return str(relative)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10)
    if result.returncode or not result.stdout.strip():
        raise ValueError("controller assembly requires a committed project on a named Git branch")
    return result.stdout.strip()


def submit_reader_source(
    root: Path, config: Any, request: dict, manifest: dict, kind: str,
) -> str:
    """Keep the canonical Task provenance separate from the file consumed by readers."""
    from zf.runtime.workflow_requests import hydrate_workflow_requirement

    source = str(manifest.get("source_ref") or "")
    if (kind not in {"prd", "issue"} or not request or not manifest.get("task_input_binding")
            or not is_chat_source(root, source)):
        return source
    requirement = hydrate_workflow_requirement(root / config.project.state_dir, request)
    if requirement.get("source_ref") != source:
        raise ValueError("source_ref does not match the confirmed Requirement")
    return requirement_source(root, requirement, config=config)


def requirement_source(root: Path, requirement: Mapping[str, Any], *, config) -> str:
    """Resolve the same immutable reader input for assembly and submission."""
    source = str(requirement.get("source_ref") or "")
    if source and not is_chat_source(root, source):
        return _project_path(root, source, field="source_ref", file=True)
    if (requirement.get("schema_version") != "requirement-spec.v1"
            or requirement.get("confirmed") is not True
            or not requirement.get("task_input_binding")):
        raise ValueError("registered controller requires Requirement source_ref or a confirmed Task binding")
    from zf.runtime.workflow_request_acceptance import (
        assert_task_workflow_input_coverage, task_workflow_input_contract_digest,
    )
    contract_ref = _project_path(
        root, requirement.get("task_input_contract_ref"), field="task_input_contract_ref", file=True,
    )
    contract = json.loads((root / contract_ref).read_text(encoding="utf-8"))
    if (not isinstance(contract, dict) or task_workflow_input_contract_digest(contract)
            != requirement.get("task_input_contract_digest")):
        raise ValueError("Task input contract digest mismatch")
    if source:
        # A chat event is provenance. Resolve only a user message from this project's log.
        from zf.core.events.factory import event_log_from_project

        log = event_log_from_project(root / config.project.state_dir, config=config)
        if contract.get("source_ref") != source or not any(
            event.id == source and event.type == "user.message" for event in log.read_all()
        ):
            raise ValueError("controller source_ref must match the Task's project user message")
    assert_task_workflow_input_coverage(
        binding=requirement["task_input_binding"], input_contract=contract, source_ref=source,
        source_refs=requirement.get("source_refs") or {},
        artifact_refs=requirement.get("artifact_refs") or [],
        acceptance=requirement.get("acceptance") or [], constraints=requirement.get("constraints") or [],
        scope=requirement.get("scope") or [], project_root=root,
    )
    # The Task input projection alone omits behavior. Preserve the complete
    # confirmed Requirement, including objective, answers, and canonical refs.
    from zf.runtime.call_result_envelope import write_immutable_json_sidecar
    descriptor = write_immutable_json_sidecar(
        root, requirement, root="workflow/requirement-sources", kind="workflow_requirement_source",
        schema_version="requirement-spec.v1", created_by="registered-controller-assembly",
    )
    return str(descriptor["ref"])


def _preserve_delivery_providers(base_path: Path, flow: dict, config: dict) -> None:
    """Keep explicit provider choices between trusted versions of a delivery controller.

    Only provider settings come from the installed project. Skills, tools,
    execution profiles, approvals and role membership remain package-owned.
    """
    docs = _documents(base_path)
    originals = [d for d in docs if d.get("kind") in {"PrdFlow", "IssueFlow"}]
    installed = [d for d in docs if d.get("kind") == "ZfConfig"]
    if len(originals) != 1 or len(installed) != 1:
        return
    meta = originals[0].get("metadata", {})
    supported = {
        "zaofu-prd/v5-production", "zaofu-prd-light/v5-production", "zaofu-issue/v5-production",
        "zaofu-prd/v5-2-production", "zaofu-prd-light/v5-2-production", "zaofu-issue/v5-2-production",
    }
    if (meta.get("name") not in supported or flow["metadata"].get("name") not in supported
            or meta.get("version") != flow["metadata"].get("version")):
        return
    source, target = installed[0]["spec"], config["spec"]

    def bind(old: dict, new: dict) -> None:
        if old.get("backend") and old["backend"] != new.get("backend"):
            new.pop("model", None)
        for key in ("backend", "model", "model_reasoning_effort"):
            if old.get(key):
                new[key] = old[key]
        sandbox = (old.get("provider_session") or {}).get("sandbox")
        if sandbox and not (new.get("provider_session") or {}).get("sandbox"):
            new.setdefault("provider_session", {})["sandbox"] = sandbox

    for key in ("backend", "verifyBackend"):
        if originals[0]["spec"].get(key):
            flow["spec"][key] = originals[0]["spec"][key]
    defaults = flow["spec"].setdefault("roleDefaults", {})
    if flow["spec"]["backend"] != "codex" or flow["spec"].get("verifyBackend"):
        defaults.pop("model", None)
    bind(originals[0]["spec"].get("roleDefaults", {}), defaults)
    bind(source.get("orchestrator", {}), target.setdefault("orchestrator", {}))
    by_id = {row.get("instance_id") or row["name"]: row for row in source.get("roles", [])}
    for role in target.get("roles", []):
        match = by_id.get(role.get("instance_id") or role["name"])
        if match and match["name"] == role["name"]:
            bind(match, role)


def _checks_pre_apply_tree(command: str, head: str) -> bool:
    """Identify simple whole-tree cleanliness checks against the pre-Apply commit."""
    try:
        args = shlex.split(command)
    except ValueError:
        return False
    if args[:2] != ["git", "diff"] or not {"--exit-code", "--quiet"}.intersection(args):
        return False
    if any(token in {"&&", "||", ";", "|"} for token in args):
        return False
    end = args.index("--") if "--" in args else len(args)
    revisions = [arg for arg in args[2:end] if not arg.startswith("-")]
    paths = args[end + 1:]
    if len(revisions) != 1 or len(revisions[0]) < 7 or not head.startswith(revisions[0]):
        return False
    return all(path in {".", "./"} or (
        path.startswith(":(exclude)") and "/" in path and "*" not in path
    ) for path in paths)


def assemble_controller(
    *, base_path: Path, short_spec: Mapping[str, Any], requirement: Mapping[str, Any],
) -> list[dict[str, Any]]:
    parameters = short_spec["parameters"]
    entry = selected_controller(parameters, family=short_spec["flow_family"], catalog=controller_catalog())
    if entry is None:
        raise ValueError("registered controller selection is required")
    check_workflow_version(requirement, entry["flow_family"], entry["version"], entry["topology"])
    path = flow_path(entry["id"])
    if path is None:
        raise ValueError("registered controller is no longer available")
    documents = copy.deepcopy(_documents(path))
    if _digest(documents) != entry["digest"]:
        raise ValueError("registered controller changed during assembly")
    root = base_path.parent
    from zf.runtime.workflow_git_readiness import require_git_baseline
    require_git_baseline(root)
    from zf.runtime.workflow_controller_skills import SOURCE_NAME, controller_skill_source
    base_config = load_config(base_path)
    template = load_config(path)
    package = controller_skill_source(root=root, base=base_config, template=template)
    base = renderable_config_to_primitive(base_config)
    flow = next(d for d in documents if d.get("kind") == entry["flow_family"])
    if policy := _delivery_policies(base_path, requirement).get(flow["kind"]):
        flow["spec"].pop("delivery_policy", None)
        flow["spec"]["deliveryPolicy"] = policy
    if flow["kind"] == "PrdFlow":
        from zf.core.workflow.flow_metadata import flow_metadata_for

        from zf.runtime.workflow_controller_candidate import apply_prd_routing

        planning = flow_metadata_for(template, "prd")
        if planning.get("skip_scan") and (planning.get("plan_review") or {}).get("mode") == "none":
            teams = parameters.get("stage_teams")
            if (
                parameters.get("skip_scan") is False
                or parameters.get("plan_critic_enabled") is True
                or ("plan_review" in parameters and resolve_plan_review(parameters)["mode"] != "none")
                or (isinstance(teams, Mapping) and "plan" in teams)
            ):
                raise ValueError("registered direct PRD planning cannot add scans, a Plan team or Plan Critic")
        apply_prd_routing(flow["spec"], parameters)
        board_policy = flow_metadata_for(base_config, "prd").get("run_board_policy")
        if board_policy is not None:
            flow["spec"]["runBoard"] = {
                "enabled": board_policy["enabled"], "silenceSeconds": board_policy["silence_seconds"],
            }
    if "plan_critic_enabled" in parameters:
        value = parameters["plan_critic_enabled"]
        if short_spec["flow_family"] != "PrdFlow" or type(value) is not bool:
            raise ValueError("plan_critic_enabled requires PrdFlow and a boolean")
        flow["spec"]["planCriticEnabled"] = value
    if "plan_review" in parameters:
        if short_spec["flow_family"] != "PrdFlow":
            raise ValueError("plan_review requires PrdFlow")
        flow["spec"]["planReview"] = resolve_plan_review(parameters)
        for key in ("planCriticEnabled", "plan_critic_enabled", "plan_review"):
            flow["spec"].pop(key, None)
    if "stage_teams" in parameters:
        from zf.core.config.stage_teams import normalize_stage_teams
        flow["spec"]["stageTeams"] = normalize_stage_teams(parameters["stage_teams"])
        flow["spec"].pop("stage_teams", None)
    if "candidate_verify_width" in parameters:
        flow["spec"]["taskPipeline"].setdefault("candidate", {})["verifyWidth"] = parameters["candidate_verify_width"]
    config_docs = [d for d in documents if d.get("kind") == "ZfConfig"]
    if len(config_docs) != 1:
        raise ValueError("registered controller requires exactly one ZfConfig")
    spec = config_docs[0]["spec"]
    from zf.runtime.workflow_controller_candidate import bind_verification_checkpoint
    _preserve_delivery_providers(base_path, flow, config_docs[0])
    bind_verification_checkpoint(documents, flow["spec"].get("stageTeams") or {}, template)
    from zf.runtime.workflow_approval_requirements import validate_approval_requirements
    approval = validate_approval_requirements(parameters, requirement)
    if (flow["kind"] == "PrdFlow" and entry["topology"] == "fanout"
            and flow_metadata_for(base_config, "prd").get("topology") == "light"):
        # Adding planning must not widen provider access or discard project admission limits.
        spec.setdefault("runtime", {})["provider_home"] = copy.deepcopy(base["runtime"]["provider_home"])
        workflow = spec.setdefault("workflow", {})
        workflow.setdefault("work_units", {})["split_quality"] = copy.deepcopy(
            base["workflow"]["work_units"]["split_quality"]
        )
    # A template default or an absent request is not consent to drop a project gate.
    preserve_gate = (flow["kind"] == "PrdFlow" and entry["topology"] == "fanout"
                     and base_config.workflow.plan_approval_enabled)
    if preserve_gate or approval.get("plan") == "required":
        spec.setdefault("workflow", {})["plan_approval"] = True
    # Freeze the profile closure in the candidate so private validation and
    # later apply cannot depend on a checkout or mutable profile file.
    spec.pop("profile_sources", None)
    spec["project"] = copy.deepcopy(base["project"])
    spec["session"] = copy.deepcopy(base["session"])
    # Keep an explicit project opt-out, tighter budgets or a bound browser journey.
    if any("browser" in (doc.get("spec", doc) or {}) for doc in _documents(base_path)):
        spec["browser"] = copy.deepcopy(base["browser"])
    # These project policies bind real host effects and accepted handoffs.
    # Keep the complete scope (including disabled policies) in the reviewed proposal.
    for key in ("run_manager", "autoresearch_resident", "durable_mailbox",
                "host_verification", "reader_browser", "browser_recovery",
                "execution_preflight", "task_publication", "host_watchdog_seconds"):
        spec.setdefault("runtime", {})[key] = copy.deepcopy(base["runtime"][key])
    sources = copy.deepcopy(base.get("skill_sources") or [])
    sources = [s for s in sources if s["name"] != SOURCE_NAME]
    if package:
        sources.append(package)
    for document in documents:
        body = document.get("spec") or {}
        if "skill_sources" in body:
            body["skill_sources"] = copy.deepcopy(sources)
    spec["skill_sources"] = sources
    flow["spec"][_FAMILIES[entry["flow_family"]]] = requirement_source(root, requirement, config=base_config)
    target_root = requirement.get("target_root")
    if entry["flow_family"] == "IssueFlow" and not target_root:
        target_root = "."
    flow["spec"]["targetRoot"] = _project_path(root, target_root, field="target_root")
    if entry["flow_family"] == "RefactorFlow":
        flow["spec"]["sourceRoot"] = _project_path(root, requirement.get("source_root"), field="source_root")
    branch = _git(root, "symbolic-ref", "--short", "HEAD")
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if (any(_checks_pre_apply_tree(c, head) for c in parameters["verification_commands"])
            and _git(root, "ls-files", "--", base_path.name)):
        raise ValueError(
            f"Whole-tree verification against pre-Apply HEAD includes the approved {base_path.name} "
            "change. Scope git diff to product files or use project tests."
        )
    git = spec.setdefault("runtime", {}).setdefault("git", {})
    if issue_delivery_choice(requirement) == "ship_candidate":
        if flow["kind"] != "IssueFlow" or entry["topology"] != "light":
            raise ValueError("Manual follow-up Issue delivery requires a Light IssueFlow.")
        git.update(auto_ship_on_judge_passed=False, auto_ship_on_candidate_complete=False)
    git.update(candidate_base_ref=branch, ship_target_branch=branch)
    base_workdirs = base.get("runtime", {}).get("workdirs", {}) or {}
    target_workdirs = spec["runtime"].setdefault("workdirs", {})
    target_workdirs["provision_paths"] = copy.deepcopy(base_workdirs.get("provision_paths", []))
    target_workdirs["required_paths"] = copy.deepcopy(base_workdirs.get("required_paths", []))
    for wkey in ("copy_paths", "copy_max_bytes", "reader_strategy", "snapshot_max_retained"):
        if wkey in base_workdirs:
            target_workdirs[wkey] = copy.deepcopy(base_workdirs[wkey])
    static = spec.setdefault("quality_gates", {}).setdefault("static", {})
    static.update(enabled=True, required_checks=list(parameters["verification_commands"]))
    return documents
