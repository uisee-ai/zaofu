"""Regenerate the reviewed delivery variants from the production PRD package."""
from __future__ import annotations

import argparse
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def generate(variant: str) -> str:
    flow, config = yaml.safe_load_all((ROOT / "zf-prd-v5.yaml").read_text())
    issue = variant == "issue"
    name = f"zaofu-{variant}"
    flow["metadata"]["name"] = f"{name}/v5-production"
    config["metadata"]["name"] = f"{name}-v5-production"
    spec = flow["spec"]
    pipeline = spec["taskPipeline"]
    spec["lanes"] = 1
    pipeline["maxActiveTaskPipelines"] = 1
    pipeline["backpressure"].update(maxUnverifiedTasks=1, maxIntegrationQueue=1)
    for stage, pool in pipeline["pools"].items():
        prefix = ("fix" if issue else "dev") if stage == "impl" else "verify"
        pool.update(capacity=1, roleInstances=[f"{prefix}-lane-0"])
    workflow = config["spec"]["workflow"]
    rework = workflow["rework_routing"]
    if issue:
        flow["kind"] = "IssueFlow"
        for key in ("milestoneHandoff", "artifactWorkerCgroups", "prdRef"):
            del spec[key]
        spec.update(flowProfile="issue-flow-v4-task-pipeline", issueRef="${ZF_ISSUE_REF:-docs/issues/TODO.md}",
                    qualityFloor="issue-regression", roleSkillBundles={"fix": spec["roleSkillBundles"]["impl"]})
        policies = workflow["orchestration"]["flow_policies"]
        policies["issue"] = policies.pop("prd")
        policies["issue"]["pilot_id"] = "oa-wrc-issue-v5"
        policies["issue"]["checkpoints"].remove("plan_source")
        del policies["issue"]["checkpoint_policies"]["plan_source"]
        workflow["kind_routes"] = {"issue": {"pattern_id": "issue-triage", "default_tier": "standard"}}
        workflow["dag"]["external_triggers"] = ["issue.requested"]
        workflow["admission_replan"]["resynth_trigger"] = "issue.requested"
        workflow["rework_routing"] = {"issue.triage.failed": "issue-triage",
                                      **{key: "fix-lane-0" for key in rework if not key.startswith("prd.")}}
    else:
        # Shorten planning, never the independent acceptance or delivery gates.
        workflow["orchestration"]["flow_policies"]["prd"] = {"mode": "exception_advisor"}
        spec.update(planMode="task_map_only", skipScan=True)
        workflow["kind_routes"]["prd"].update(pattern_id="prd-plan", default_tier="light")
        workflow["admission_replan"]["resynth_trigger"] = "prd.requested"
        del rework["prd.scan.failed"]
        rework["prd.plan.failed"] = "orchestrator"
    catalog = config["metadata"]["zaofu"]["catalog"]
    catalog.update(
        id=f"{name}-v5-production-codex", label=f"ZaoFu {'Issue' if issue else 'PRD Light'} v5.1 (Codex)",
        description=("Reproduce and triage a defect before a bounded fix and independent regression verification."
                     if issue else "One approved change with OA task-map compilation and independent verification."),
        roles=13 if issue else 11, preferred=issue, order=20 if issue else 180,
        intent="maintain" if issue else "build",
        recommended_for=["maintain", "review", "issue"] if issue else ["prd-light"],
    )
    return "# Generated from zf-prd-v5.yaml by scripts/generate-delivery-controllers.py.\n" + yaml.safe_dump_all(
        [flow, config], sort_keys=False, allow_unicode=True, width=110,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    for variant in ("issue", "prd-light"):
        path = ROOT / f"zf-{variant}-v5.yaml"
        content = generate(variant)
        if not check:
            path.write_text(content)
        elif not path.exists() or path.read_text() != content:
            raise SystemExit(f"Stale controller: {path.name}")
