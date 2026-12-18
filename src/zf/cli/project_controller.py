"""Project bindings for versioned delivery controller templates."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from zf.cli.flow_draft_support import default_tmux_session
from zf.core.profile.detector import declared_profile, detect
from zf.core.profile.flows import bind_controller_backend, read_flow_yaml
from zf.core.profile.schema import ProjectProfile

DEFAULT_PROJECT_CONTROLLER = "zaofu-prd-v5-production-codex"
ISSUE_CONTROLLER = "zaofu-issue-v5-production-codex"
LIGHT_CONTROLLER = "zaofu-prd-light-v5-production-codex"
PROJECT_CONTROLLERS = {DEFAULT_PROJECT_CONTROLLER: "prd", LIGHT_CONTROLLER: "prd", ISSUE_CONTROLLER: "issue"}


def delivery_controller(kind: str, tier: str, *, default_prd: bool = False) -> str:
    if tier and (kind, tier) not in {("prd", "light"), ("prd", "standard"), ("issue", "standard")}:
        raise ValueError("Unsupported delivery tier for this project kind")
    if kind == "issue":
        return ISSUE_CONTROLLER
    if kind == "prd" and (default_prd or tier):
        return LIGHT_CONTROLLER if tier == "light" else DEFAULT_PROJECT_CONTROLLER
    return ""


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
        raise ValueError("registered delivery v5.1 project controller is unavailable")
    docs = list(yaml.safe_load_all(content))
    issue = controller_id == ISSUE_CONTROLLER
    family = "IssueFlow" if issue else "PrdFlow"
    flow = next(d["spec"] for d in docs if d["kind"] == family)
    spec = next(d["spec"] for d in docs if d["kind"] == "ZfConfig")
    if lanes and lanes != flow["lanes"]:
        raise ValueError("delivery v5.1 initialization preserves its lane pools; revise the Workflow configuration after initialization")
    flow["targetRoot"] = target_root or "."
    if source_ref:
        flow["issueRef" if issue else "prdRef"] = source_ref
    bind_controller_backend(flow, spec, backend, verify_backend)
    spec["project"] = {
        "name": project_name, "description": project_description,
        "state_dir": state_dir or f".zf-{project_name}",
    }
    spec["session"] = {"tmux_session": f"${{ZF_TMUX_SESSION:-{default_tmux_session(project_name)}}}"}
    from zf.core.profile.flows import bind_project_runtime

    bind_project_runtime(spec, project_root)
    profile = declared_profile(stack, surface) if stack else (
        detect(project_root) if project_root.is_dir() else ProjectProfile()
    )
    # Keep the static gate, binding its commands to this project's stack rather
    # than the ZaoFu repository's src/tests + web toolchain.
    spec["quality_gates"]["static"]["required_checks"] = list(profile.all_gate_cmds)
    return docs
