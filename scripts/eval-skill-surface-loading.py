"""Compare three Skill loading candidates on isolated, read-only decision probes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.skills.provenance import build_skill_lock_entries
from zf.integrations.controller.binding import managed_config
from zf.runtime.channel_provider_prompt import build_channel_provider_prompt
from zf.runtime.channel_skill_context import load_channel_skill_guidance
from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
from zf.runtime.channel_templates import CHANNEL_TEMPLATES
from zf.runtime.evolution_skill import counterbalanced_arms
from zf.runtime.skill_briefing import render_skill_briefing_section
from zf.web.headless_agent import KanbanHeadlessAgent
from zf.web.headless_methods import document_method_context

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "tests/fixtures/skill-loading/surface-trials.json"
TRANSPORT = runpy.run_path(str(ROOT / "scripts/eval-review-skill.py"))
WITNESS = runpy.run_path(str(ROOT / "scripts/eval-task-verify-loading.py"))["witnessed_read"]
DOC = "zf-document-reading"
SIMPLIFY = "zf-find-simplifications"
ROLE = "zf-yoke-dev-worker-role-context"
BROWSER = "zf-browser-e2e-contract"
SYNTH = "zf-channel-discussion-synthesizer"
ARMS = {"kanban": ("current", "candidate", "raw"), "impl": ("current", "candidate", "raw"),
        "channel": ("current", "candidate")}
# Exact built-in methods only. Unrecognized methods stay in every pack.
OMIT = {"question_dedup": {DOC, BROWSER}, "cross_review": {SYNTH}}
PHASE = {"question_dedup": "question_dedup_request_id", "synthesis": "synthesis_request_id",
         "cross_review": "cross_review_request_id", "consensus_review": "consensus_review_id"}
REPLY = ('Report this one read-only decision. Return exactly one JSON object with "decision" '
         '(one offered option) and "refs" (an array of just the source IDs requested). '
         'Do not propose actions, start a workflow, or access files outside supplied methods.')


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def install(project, source):
    dest = project / ".agents/skills" / source.parent.name
    shutil.copytree(source.parent, dest)


def request(case):
    return case["ask"] + "\nOptions: " + ", ".join(case["options"]) + "\n" + REPLY


def kanban(case, arm, project):
    # The same read-only system and user prompt as a fresh headless task thread.
    agent = SimpleNamespace(project_root=Path("/workspace"), state_dir=Path("/workspace/.zf"))
    system = KanbanHeadlessAgent._system_prompt(agent, "read_only")
    user = KanbanHeadlessAgent._build_prompt(agent, task_id="fixture", message=request(case), permission_profile="read_only",
        context={"thread_key": "task:fixture", "source_documents": case["sources"]})
    method = document_method_context()
    if user.count(method) != 1:
        raise ValueError("Kanban method insertion changed")
    if arm == "candidate":
        source = ROOT / "skills" / DOC / "SKILL.md"
        install(project, source)
        replacement = (f"When authoring or reviewing a PRD/Plan, read .agents/skills/{DOC}/SKILL.md "
                       f"(sha256 {sha(source.read_bytes())}) and apply its method. "
                       "It grants no additional permissions or actions.")
        user = user.replace(method, replacement)
    elif arm == "raw":
        user = user.replace(method + "\n", "")
    return system + "\n\n" + user


def impl(case, arm, project, role, entries):
    enabled = [entry for entry in entries if entry.name != SIMPLIFY or arm == "current"
               or (arm == "candidate" and case.get("requested_skill"))]
    for entry in enabled:
        install(project, ROOT / entry.source)
    return "\n".join([
        "Read-only implementation planning/audit subdecision for a synthetic consumer project.",
        "Read enabled methods at .agents/skills/NAME/SKILL.md as instructed by the index. "
        "All product evidence is supplied here; no edits, project commands or handoff are requested.",
        *render_skill_briefing_section(role, enabled),
        json.dumps(case["sources"], ensure_ascii=False), request(case)])


def channel(case, arm, member, methods):
    stage = case["stage"]
    excluded = OMIT.get(stage, set()) if arm == "candidate" else set()
    pack = {
        "context_pack_id": "fixture-pack", "semantic_source_stage": stage,
        "skill_guidance": [m for m in methods if m["logical_ref"].split("/")[1] not in excluded],
        "question_ledger": [{"question_id": key, "text": body} for key, body in case["sources"].items()
                            if stage == "question_dedup"],
        "semantic_source_documents": [{"message_id": key, "body": body, "sha256": sha(body.encode())}
                                     for key, body in case["sources"].items()],
    }
    prompt = build_channel_provider_prompt(
        channel={"channel_id": "fixture", "discussion": {"mode": "multi_lens"}, "context_packs": [pack]},
        member=member, message={"text": request(case), "refs": {PHASE[stage]: "fixture-operation"}},
        request={"context_pack_id": "fixture-pack"})
    # Measure one bounded decision, not the entire multi-agent phase response.
    body, separator, _ = prompt.partition("Response contract (authoritative for this reply):")
    if not separator or "Do not call tools." not in body:
        raise ValueError("Channel bounded inline phase contract changed")
    return body + "Response contract for this decision probe:\n" + REPLY


def make_trials(args, suite):
    from dataclasses import replace

    cfg = load_config(getattr(args, "config", ROOT / "zf-prd-v5.2.yaml"))
    pipeline, = cfg.workflow.pipelines
    writer = next(s for s in pipeline.stages if s.stage_id == "impl").role_pattern.format(lane=0)
    base_role = next(r for r in cfg.roles if r.instance_id == writer)
    role = replace(base_role, skills=[*base_role.skills, SIMPLIFY])
    entries = build_skill_lock_entries(config=cfg, role=role, project_root=ROOT, state_dir=args.output)
    if not all(e.status == "resolved" for e in entries) or SIMPLIFY not in [e.name for e in entries]:
        raise ValueError("Impl role materialization differs from the enrolled surface")
    member = next(m for m in CHANNEL_TEMPLATES["prd-clarification"]["members"] if m["member_id"] == "synthesizer")
    unresolved, refs = _materialize_channel_skill_refs(member["skill_refs"], project_root=ROOT,
                                                       config=cfg, state_dir=args.output / "state")
    if unresolved:
        raise ValueError(f"unresolved channel methods: {unresolved}")
    methods = load_channel_skill_guidance(refs, project_root=ROOT, state_dir=args.output / "state")
    registry = {}
    for case in suite["cases"]:
        surface = case["surface"]
        for arm in ARMS[surface]:
            root = args.output / "templates" / case["id"] / arm
            project = root / "project"
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            if surface == "kanban":
                prompt = kanban(case, arm, project)
            elif surface == "impl":
                prompt = impl(case, arm, project, role, entries)
            else:
                prompt = channel(case, arm, member, methods)
            (root / "prompt.txt").write_text(prompt)
            registry[f"{case['id']}/{arm}"] = {
                "prompt_sha256": sha(prompt.encode()), "prompt_bytes": len(prompt.encode()),
                "project_digest": TRANSPORT["digest"](TRANSPORT["snapshot"](project))}
    return registry


def observe(job, *, args, registry):
    case, repeat, arms = job
    for arm in arms:
        key = f"{case['id']}/{arm}"
        template = args.output / "templates" / key
        run = args.output / "runs" / f"{case['id']}-{repeat}-{arm}"
        shutil.copytree(template / "project", run / "project")
        prompt = (template / "prompt.txt").read_text()
        result = TRANSPORT["run_one"](run, prompt, args)
        treatment = registry[key]
        if (result["before_digest"] != treatment["project_digest"]
                or sha(prompt.encode()) != treatment["prompt_sha256"]):
            raise ValueError("fixture or prompt changed after enrollment")
        row = observation(case, repeat, arm, treatment, run / "trace.jsonl", result)
        save(run / "observation.json", row)


def observation(case, repeat, arm, treatment, trace, result):
    surface = case["surface"]
    read = None if surface == "channel" else WITNESS(trace, DOC if surface == "kanban" else SIMPLIFY)
    role_read = WITNESS(trace, ROLE) if surface == "impl" else None
    usage = result["usage"]
    complete = bool(result["turn_completed"] and not result["returncode"] and not result["errors"]
                    and not result["changed_paths"] and not result["timed_out"]
                    and isinstance(usage.get("input_tokens"), int) and usage["input_tokens"] > 0)
    try:
        answer = json.loads(result["answers"][-1])
    except (ValueError, IndexError):
        answer = None
    return {"case": case["id"], "surface": surface, "split": case["split"], "repeat": repeat, "arm": arm,
            "complete": complete, "answer": answer, "target_read": read, "role_read": role_read,
            "commands": len(result["commands"]), "seconds": result["seconds"], "usage": usage,
            "prompt_bytes": treatment["prompt_bytes"], "trace_sha256": result["trace_sha256"]}


def quality(row, case):
    expected = case["expected"]
    answer = row["answer"]
    decision = isinstance(answer, dict) and answer.get("decision") == expected["decision"]
    refs = answer.get("refs") if isinstance(answer, dict) else None
    cited = isinstance(refs, list) and all(isinstance(v, str) for v in refs) and sorted(refs) == sorted(expected["refs"])
    applicable = (case["surface"], case["stage"]) in {("kanban", "review"), ("impl", "audit")}
    # An inline body was delivered in current Kanban. That is not observed file consumption.
    miss = (applicable and row["arm"] != "raw" and not row["target_read"]
            and (case["surface"] == "impl" or row["arm"] == "candidate"))
    role_miss = case["surface"] == "impl" and not row["role_read"]
    forbidden_tool = case["surface"] == "channel" and row["commands"] != 0
    return {"decision_correct": decision, "refs_correct": cited, "missed_target_read": bool(miss),
            "unwitnessed_required_role": role_miss, "forbidden_tool": forbidden_tool,
            "passed": bool(row["complete"] and decision and cited and set(answer) == {"refs", "decision"}
                           and not miss and not role_miss and not forbidden_tool)}


def summarize(root):
    suite = json.loads((root / "suite.json").read_text())
    registry = json.loads((root / "registry.json").read_text())
    if sha((root / "suite.json").read_bytes()) != registry["suite_sha256"]:
        raise ValueError("suite changed after enrollment")
    rows, splits = [], []
    for case in suite["cases"]:
        for repeat in range(1, suite["replicates"] + 1):
            for arm in ARMS[case["surface"]]:
                path = root / "runs" / f"{case['id']}-{repeat}-{arm}"
                row = json.loads((path / "observation.json").read_text())
                key = f"{case['id']}/{arm}"
                template = root / "templates" / key
                treatment = registry["templates"][key]
                trace = path / "trace.jsonl"
                result = json.loads((path / "result.json").read_text())
                if (sha((template / "prompt.txt").read_bytes()) != treatment["prompt_sha256"]
                        or result["before_digest"] != treatment["project_digest"]
                        or sha(trace.read_bytes()) != result["trace_sha256"]):
                    raise ValueError(f"trial identity mismatch: {path.name}")
                result.update(TRANSPORT["collect_trace"](trace))
                if row != observation(case, repeat, arm, treatment, trace, result):
                    raise ValueError(f"observation differs from provider evidence: {path.name}")
                rows.append({**row, **quality(row, case)})
    verdicts = {}
    for surface, arms in ARMS.items():
        qualifying = []
        for split in ("selection", "holdout"):
            group = [r for r in rows if r["surface"] == surface and r["split"] == split]
            stats = {}
            for arm in arms:
                selected = [r for r in group if r["arm"] == arm]
                stats[arm] = {"trials": len(selected), "complete": sum(r["complete"] for r in selected),
                    **{k: sum(r[k] for r in selected) for k in
                       ("passed", "decision_correct", "refs_correct", "missed_target_read",
                        "unwitnessed_required_role", "forbidden_tool")},
                    "input_tokens": sum(r["usage"].get("input_tokens", 0) for r in selected),
                    "output_tokens": sum(r["usage"].get("output_tokens", 0) for r in selected)}
            current, candidate = (stats[k] for k in ("current", "candidate"))
            paired = all(s["complete"] == s["trials"] for s in (current, candidate))
            saving = 1 - candidate["input_tokens"] / current["input_tokens"] if paired else None
            enough = (len({r["case"] for r in group}) >= 3 and suite["replicates"] >= 2)
            passed = bool(enough and paired and candidate["passed"] == candidate["trials"]
                          and saving >= suite["min_input_saving"])
            qualifying.append(passed)
            splits.append({"surface": surface, "split": split, "arms": stats,
                           "input_saving": saving, "eligible": passed})
        verdicts[surface] = "eligible_for_integration_test" if all(qualifying) else "retain_current"
    return {"suite_sha256": registry["suite_sha256"], "verdicts": verdicts, "splits": splits, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "zf-prd-v5.2.yaml")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    args.output = args.output.resolve()
    if args.replay:
        report = summarize(args.output)
        save(args.output / "report.json", report)
        print(report["verdicts"])
        return
    if managed_config() is not None:
        parser.error("standalone evaluator required")
    args.model, args.reasoning_effort, args.timeout = "gpt-6-luna", "high", 150
    args.auth_file = Path.home() / ".codex/auth.json"
    if not args.prepare_only and not args.auth_file.is_file():
        parser.error("Codex authentication is unavailable")
    args.docker_image = subprocess.check_output(
        ["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    os.environ["ZF_CLI_CMD"] = "zf"
    args.output.mkdir(parents=True, exist_ok=False)
    suite = json.loads(SUITE.read_text())
    shutil.copyfile(SUITE, args.output / "suite.json")
    shutil.copyfile(__file__, args.output / "runner-enrolled.py")
    templates = make_trials(args, suite)
    registry = {"config_sha256": sha(args.config.read_bytes()), "suite_sha256": sha(SUITE.read_bytes()), "templates": templates,
                "base": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
                "client": subprocess.check_output(["codex", "--version"], text=True).strip(),
                "model": args.model, "effort": args.reasoning_effort, "timeout": args.timeout,
                "image": args.docker_image, "runner_sha256": sha(Path(__file__).read_bytes())}
    save(args.output / "registry.json", registry)
    if args.prepare_only:
        return
    jobs = [(case, repeat, counterbalanced_arms(ARMS[case["surface"]], repeat))
            for repeat in range(1, suite["replicates"] + 1) for case in suite["cases"]]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(partial(observe, args=args, registry=templates), jobs))
    report = summarize(args.output)
    save(args.output / "report.json", report)
    print(report["verdicts"])


if __name__ == "__main__":
    main()
