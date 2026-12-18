"""Project bindings for versioned PRD and Issue controllers."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import yaml

from zf.cli.flow_draft_support import default_tmux_session
from zf.core.profile.detector import declared_profile, detect
from zf.core.profile.flows import read_flow_yaml
from zf.core.profile.schema import ProjectProfile

DEFAULT_PROJECT_CONTROLLER = "zaofu-prd-v5-production-codex"
ISSUE_LIGHT_CONTROLLER = "zaofu-issue-v5-2-production-codex"
PROJECT_CONTROLLERS = {
    DEFAULT_PROJECT_CONTROLLER: "prd",
    "zaofu-prd-v5-2-production-codex": "prd",
    "zaofu-prd-light-v5-2-production-codex": "prd",
    ISSUE_LIGHT_CONTROLLER: "issue",
}


def project_controller_id(kind: str, controller_id: str) -> str:
    if not controller_id:
        return ISSUE_LIGHT_CONTROLLER if kind == "issue" else ""
    expected = PROJECT_CONTROLLERS.get(controller_id)
    if not expected:
        raise ValueError("unsupported project controller")
    if kind != expected:
        raise ValueError(f"registered project controller requires kind={expected}")
    return controller_id


def materialize_project_assets(controller_id: str, project_root: Path) -> dict:
    """Copy a registered controller's profiles alongside its local skills."""
    from zf.core.profile.apply import materialize_config_skills, materialize_flow_assets

    path = project_root / "zf.yaml"
    if controller_id:
        return materialize_flow_assets(controller_id, project_root, config_path=path)
    return materialize_config_skills(path, project_root)


def draft_project_controller(
    *, controller_id: str, project_root: Path, project_name: str,
    project_description: str = "", backend: str = "codex", verify_backend: str = "",
    state_dir: str = "", lanes: int = 0, source_ref: str = "", target_root: str = "",
    stack: str = "", surface: str = "",
) -> list[dict[str, Any]]:
    if controller_id not in PROJECT_CONTROLLERS:
        raise ValueError("unsupported project controller")
    content = read_flow_yaml(controller_id)
    if content is None:
        raise ValueError("registered project controller is unavailable")
    docs = list(yaml.safe_load_all(content))
    kind = PROJECT_CONTROLLERS[controller_id]
    flow = next(d["spec"] for d in docs if d["kind"] == f"{kind.capitalize()}Flow")
    spec = next(d["spec"] for d in docs if d["kind"] == "ZfConfig")
    if lanes and lanes != flow["lanes"]:
        raise ValueError("controller initialization preserves its lane pools; revise the Workflow configuration after initialization")
    flow.update(backend=backend, targetRoot=target_root or ".")
    if source_ref:
        flow[f"{kind}Ref"] = source_ref
    if verify_backend:
        flow["verifyBackend"] = verify_backend
    if backend != "codex" or verify_backend:
        # A Codex model must not be sent to a Claude primary or verify lane.
        # Mixed teams use each provider's default until an explicit revision.
        flow["roleDefaults"].pop("model", None)
    spec["project"] = {
        "name": project_name, "description": project_description,
        "state_dir": state_dir or f".zf-{project_name}",
    }
    spec["session"] = {"tmux_session": f"${{ZF_TMUX_SESSION:-{default_tmux_session(project_name)}}}"}
    for role in (spec["orchestrator"], *spec.get("roles", [])):
        if role.get("backend") != backend:
            role.pop("model", None)
        role["backend"] = backend
    runtime = spec["runtime"]
    manager = runtime["run_manager"]
    manager["backend"] = backend
    if backend == "mock":
        manager["backend"] = ""
        manager.setdefault("resident_agent", {})["enabled"] = False
        runtime.setdefault("autoresearch_resident", {})["enabled"] = False
    if backend != "codex":
        for auxiliary in (manager.get("resident_agent", {}), manager.get("source_repair", {}), runtime.get("evolution", {})):
            if (auxiliary.get("backend") or backend) != "codex":
                auxiliary.pop("model", None)
    branch = subprocess.run(
        ["git", "-C", str(project_root), "symbolic-ref", "--short", "HEAD"],
        capture_output=True, text=True, timeout=10,
    )
    branch_name = branch.stdout.strip() if branch.returncode == 0 else "main"
    runtime["git"].update(candidate_base_ref=branch_name, ship_target_branch=branch_name)
    runtime["workdirs"]["provision_paths"] = [
        path for path in runtime["workdirs"].get("provision_paths", [])
        if (project_root / path).exists()
    ]
    profile = declared_profile(stack, surface) if stack else (
        detect(project_root) if project_root.is_dir() else ProjectProfile()
    )
    # Keep the static gate, binding its commands to this project's stack rather
    # than the ZaoFu repository's src/tests + web toolchain.
    spec["quality_gates"]["static"]["required_checks"] = list(profile.all_gate_cmds)
    return docs
