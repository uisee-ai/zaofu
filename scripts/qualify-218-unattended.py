"""Launch the Spec 218 Sudoku from a fresh baseline through the native approved PRD entry.

The sole post-submit activity of this launcher is writing its original submit receipt.
The evaluator stays outside the delivery repository.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace

import yaml

from zf.core.config.loader import load_config
from zf.core.events.log import EventLog
from zf.core.events.model import ZfEvent
from zf.core.events.writer import EventWriter
from zf.core.skills.provenance import _normalize_dependency_name, read_skill_metadata, resolve_builtin_skill_source, resolve_skill
from zf.core.state.session import SessionStore
from zf.runtime.backend_session_reader import CodexSessionReader
from zf.runtime.control_actions import ControlledActionService
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.runtime.workflow_budget_guard import usage_meter_snapshot
from zf.runtime.workflow_registered_controller import controller_catalog
from zf.runtime.workflow_runtime_start import ensure_project_runtime

BASE = "153bedeffe354464e9c4b226fdfa55e21c0d2fda"
OA, WORKER = "gpt-6-astra", "gpt-6.1-sol"
OA_TOKENS, OA_SECONDS = 500_000, 300
LIMITS = {"token_budget": 30_000_000 - OA_TOKENS, "timeout_seconds": 7200 - OA_SECONDS, "cost_budget_usd": 0}
POLICY = {"required_milestones": ["moves", "status"], "independent": True, "retry_reader_execution_once": True}


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def model(row, value):
    row.update(model=value, model_reasoning_effort="high")


def git(project, *args):
    return subprocess.check_output(["git", *args], cwd=project, text=True).strip()


TEAM_REASON = (
    "Use the admitted Task Map and local acceptance evidence to decide which Task Verify units need an "
    "independent contract opinion. Where separate slices produce and consume the same representation, "
    "assign a specialist to assess an interface obligation the local signer alone cannot establish. "
    "Identify the concrete obligation and choose its Reader at this checkpoint. Keep self-contained checks with their signer."
)
TEAM_ROLES = ["product-scan", "tech-scan"]


def configure(docs, *, oa_verify_team=False):
    for doc in docs:
        spec = doc["spec"]
        if doc["kind"] == "PrdFlow":
            model(spec["roleDefaults"], WORKER)
            spec["taskPipeline"]["candidate"]["verifyWidth"] = 2
            spec["stageTeams"] = {"plan": {"author": "planner", "members": [], "reason": "Direct plan for a two-journey PRD."}}
            if oa_verify_team:
                spec["stageTeams"]["task_verify"] = {
                    "mode": "oa_run_plan", "reason": TEAM_REASON, "specialist_roles": TEAM_ROLES,
                }
        if doc["kind"] == "ZfConfig":
            if oa_verify_team:
                policy = spec["workflow"]["orchestration"]["flow_policies"]["prd"]
                policy["checkpoint_policies"]["pre_impl"] = "blocking"
            for role in spec["roles"]:
                model(role, OA if role["instance_id"] == "orchestrator" else WORKER)
            spec.setdefault("channel", {}).update(codex_model=WORKER, codex_reasoning_effort="high")
            runtime = spec.setdefault("runtime", {})
            manager = runtime.setdefault("run_manager", {})
            runtime["autoresearch_resident"] = {"enabled": False}
            for helper in [manager.setdefault(k, {}) for k in ("resident_agent", "source_repair")] + [runtime.setdefault("evolution", {})]:
                model(helper, WORKER)
            spec["workflow"].update(product_milestone_policy=POLICY, run_limits=LIMITS)


def check_config(config, *, oa_verify_team=False):
    oa = config.workflow.orchestration.oa_profile
    roles = {r.instance_id: [r.model, r.model_reasoning_effort] for r in config.roles}
    require(oa in roles and all(v == [OA if k == oa else WORKER, "high"] for k, v in roles.items()), "role models")
    require([config.channel.codex_model, config.channel.codex_reasoning_effort] == [WORKER, "high"], "channel model")
    for h in (config.runtime.run_manager.resident_agent, config.runtime.run_manager.source_repair,
              config.runtime.evolution):
        require((h.model, h.model_reasoning_effort) == (WORKER, "high"), "auxiliary model")
    require(not config.runtime.autoresearch_resident.enabled, "unregistered autonomous research helper")
    require(config.workflow.product_milestone_policy == POLICY, "owner milestone policy")
    require(all(getattr(config.workflow.run_limits, k) == v for k, v in LIMITS.items()), "native budgets")
    if oa_verify_team:
        from zf.core.workflow.flow_metadata import flow_metadata_for
        from zf.runtime.task_verify_specialists import specialist_catalog

        flow = flow_metadata_for(config, flow_kind="prd")
        policy = config.workflow.orchestration.flow_policies["prd"]
        require(policy.checkpoint_policies["pre_impl"] == "blocking", "OA team decision must be binding")
        require(flow["task_pipeline"].get("verify_assignment_mode") == "oa_run_plan", "OA verification authority")
        require(flow["stage_teams"]["task_verify"]["reason"] == TEAM_REASON, "approved Task Verify mandate")
        require(set(specialist_catalog(config)) == set(TEAM_ROLES), "optional independent Reader catalog")
    return roles


def oa_meter(project, state, operation):
    matches = [json.loads(p.read_text()) for p in (state / "operator/threads").glob("*.json")]
    threads = [t for t in matches if t["thread_key"] == "workflow-synthesis:" + operation]
    require(len(threads) == 1, "OA thread identity")
    sid = threads[0]["providers"]["codex-headless"]["provider_session_id"]
    path = CodexSessionReader().session_path(str(project), sid)
    require(path and path.name.endswith(sid + ".jsonl"), "OA native usage rollout")
    models, total = set(), 0
    for line in path.open():
        e = json.loads(line)
        p = e.get("payload") or {}
        if e["type"] == "turn_context":
            models.add((p.get("model"), p.get("effort")))
        if p.get("type") == "token_count" and p.get("info"):
            total = max(total, p["info"]["total_token_usage"]["total_tokens"])
    require(models == {(OA, "high")} and 0 < total <= OA_TOKENS, "OA model or reserved tokens")
    return {"session": sid, "tokens": total, "model": OA, "effort": "high"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--oa-verify-team", action="store_true", help="Exercise a binding, evidence-based OA Verify team choice")
    args = parser.parse_args()
    home = args.directory.resolve()
    engine = Path(__file__).resolve().parents[1]
    project = home / "project"
    require(project.is_dir() and git(project, "rev-parse", "HEAD") == BASE and not git(project, "status", "--porcelain"),
            "expected clean, isolated Sudoku Git baseline")
    require(git(engine, "status", "--porcelain") == "" and engine == home / "engine", "immutable qualification checkout")
    require((project / "prd.md").read_bytes() == (engine / "tests/e2e/fixtures/spec218-sudoku-prd.md").read_bytes(),
            "the product PRD differs from the fixture")
    catalog = home / "catalog"
    catalog.mkdir()
    shutil.copytree(engine / "examples/prod/controller/common", catalog / "examples/prod/controller/common")
    shutil.copytree(engine / "skills", catalog / "skills")
    docs = list(yaml.safe_load_all((engine / "zf-prd-v5.yaml").read_text()))
    configure(docs, oa_verify_team=args.oa_verify_team)
    (catalog / "zf-prd-v5.yaml").write_text(yaml.safe_dump_all(docs, sort_keys=False, allow_unicode=True))
    os.environ.pop("TMUX", None)
    for key in ("ZF_PROJECT_ROOT", "ZF_STATE_DIR"):
        os.environ.pop(key, None)
    os.environ.update(TMUX_TMPDIR=str(home / "tmux"), ZF_WORKSPACE_HOME=str(home / "workspaces"),
                      ZF_EXAMPLES_DIR=str(catalog / "examples"))
    for path in [home / "tmux", home / "workspaces"]:
        path.mkdir(exist_ok=True, mode=0o700)
    os.chdir(project)
    cfg = load_config(project / "zf.yaml")
    state = project / cfg.project.state_dir
    require(not state.exists(), "runtime state already exists")
    intake_roles = {r.instance_id: (r.model, r.model_reasoning_effort) for r in cfg.roles}
    oa = cfg.workflow.orchestration.oa_profile
    require(intake_roles.get(oa) == (OA, "high") and all(v == (WORKER, "high") for name, v in intake_roles.items() if name != oa),
            "clean intake config model assignments")
    registered_config = load_config(catalog / "zf-prd-v5.yaml")
    roles = check_config(registered_config, oa_verify_team=args.oa_verify_team)
    if args.oa_verify_team:
        from zf.core.workflow.inspection import build_workflow_inspection_report

        report = build_workflow_inspection_report(registered_config, project_root=catalog)
        blockers = [d["message"] for d in report["diagnostics"] if d["severity"] == "STOP"]
        require(not blockers, f"registered workflow failed proposal preflight: {blockers}")
    registered = controller_catalog()
    require(len(registered) == 1, "qualification requires one registered controller")
    controller = next(iter(registered.values()))
    require(controller.get("product_milestone_policy") == POLICY, "registered policy visible before OA")
    require(not git(project, "status", "--porcelain", "--untracked-files=no"), "intake dirtied the delivery baseline")
    require(controller["task_pipeline"]["mode"] == "blocking" and controller["completion_profile"]["id"] == "software_delivery",
            "expected blocking registered controller")
    pending = [name for r in load_config(catalog / "zf-prd-v5.yaml").roles for name in r.skills]
    skills = {}
    while pending:
        name = _normalize_dependency_name(pending.pop())
        if name in skills:
            continue
        resolved = resolve_skill(project_root=project, state_dir=state, name=name, config=cfg).path or resolve_builtin_skill_source(name)
        require(resolved and any(resolved.resolve().is_relative_to(p) for p in (engine, catalog)), "missing pinned Skill " + name)
        skills[name] = hashlib.sha256(resolved.read_bytes()).hexdigest()
        pending.extend(read_skill_metadata(resolved, expected_name=name).dependencies)
    require((catalog / "examples/prod/controller/common/skill-adapter-policy.yaml").is_file(), "missing controller adapter policy")
    state.mkdir()
    SessionStore(state / "session.yaml").create(project_root=str(project))
    meter = usage_meter_snapshot(SimpleNamespace(state_dir=state))
    require(meter["meter_available"] and meter["total_tokens"] == 0, "expected clean native meter")
    dump(home / "preflight.json", {"engine": git(engine, "rev-parse", "HEAD"), "baseline": BASE,
         "prd_sha256": hashlib.sha256((project / "prd.md").read_bytes()).hexdigest(), "policy": POLICY,
         "controller_digest": controller["digest"], "skill_digests": skills, "roles": roles, "oa_verify_team": args.oa_verify_team,
         "budget": {"oa_tokens": OA_TOKENS, "oa_seconds": OA_SECONDS, "run": LIMITS}, "meter": meter})
    objective = ("Deliver prd.md using this project's registered Codex v5 blocking controller and its two "
                 "Candidate Verify seats, automatic Plan approval and independent Judge. Use the documented "
                 "python3 -m unittest discover -s tests -v command and honor the approved milestone policy.")
    if args.oa_verify_team:
        objective += (" Use the registered controller's approved blocking pre_impl Task Verify team mandate and "
                      "offered Reader catalog. Make concrete specialist assignments from the independently signed Plan package "
                      "at that checkpoint, before implementation.")
    start = monotonic()
    with (home / "preview.json").open("w") as output:
        result = subprocess.run(["zf", "flow", "run-workflow", objective, "--kind", "prd", "--source-ref", str(project / "prd.md"),
                                 "--target-root", str(project), "--allow-revision", "--format", "json"], cwd=project,
                                stdout=output, timeout=OA_SECONDS)
    preview = json.loads((home / "preview.json").read_text())
    p, request = preview.get("proposal") or {}, preview.get("request") or {}
    if request.get("synthesis_operation_id"):
        dump(home / "oa-meter.json", oa_meter(project, state, request["synthesis_operation_id"]))
    require(result.returncode == 0 and preview["ok"] and p.get("approval_status") == "approvable",
            f"prepare did not produce an approvable proposal: {preview.get('preparation', {}).get('blockers', [])}")
    signed = hydrate_sidecar_ref(state, preview["artifacts"]["run_program"]["reference"]).payload
    require(signed["product_milestone_policy"] == POLICY and signed["controller_digest"] == controller["digest"],
            "signed program disagrees with qualification policy")
    check_config(load_config(Path(p["private_config_candidate_ref"])), oa_verify_team=args.oa_verify_team)
    require((home / "oa-meter.json").is_file() and monotonic() - start < OA_SECONDS,
            "OA preparation lacks native metering or exceeded its fixed allocation")
    log = EventLog(state / "events.jsonl")
    writer = EventWriter(log)
    rid = request["request_id"]
    refs = {"proposal_ref": request["proposal_ref"], "proposal_digest": p["proposal_digest"]}
    def action(name, details):
        service = ControlledActionService(state, writer, config=load_config(project / "zf.yaml"), project_root=project,
                                         actor="qualification-owner", source="cli", surface="cli")
        body = {**refs, **details, "idempotency_key": name + ":" + p["proposal_digest"]}
        requested = writer.append(ZfEvent(type="control.action.requested", actor=service.actor, correlation_id=rid,
                                           payload={"action": name, **body}))
        result = service.execute(action=name, requested_action=name, payload=body, requested=requested)
        dump(home / (name + ".json"), result)
        require(result.get("ok"), f"{name} failed: {result.get('reason') or result.get('error')}")
    action("workflow-config-apply", {"proposal_id": p["proposal_id"], "validation_result_ref": p["validation_result_ref"],
                                     "approval_ref": "owner:unattended-sudoku:" + p["proposal_digest"]})
    check_config(load_config(project / "zf.yaml"), oa_verify_team=args.oa_verify_team)
    started = ensure_project_runtime(project_root=project, state_dir=state, writer=writer, timeout_seconds=40)
    require(started.get("ok") or started.get("status") == "starting", f"runtime startup: {started.get('reason')}")
    intake = json.loads(Path(request["workflow_input_manifest_ref"]).read_text())["intake_ref"]
    require(monotonic() - start < OA_SECONDS, "preparation and admission exceeded the reserved startup time")
    action("workflow-submit", {"request_id": rid, "intake_ref": intake, "kind": "prd",
                               "reason": "Owner-authorized unattended qualification", "allow_missing_env": True})
    print(rid, flush=True)


if __name__ == "__main__":
    main()
