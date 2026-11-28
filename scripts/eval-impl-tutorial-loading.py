"""Compare task-declared versus role-wide Impl tutorials using executable downstream probes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.skills import materialize_role_skills
from zf.core.task.schema import Task
from zf.runtime.evolution_skill import counterbalanced_arms
from zf.runtime.skill_briefing import render_skill_briefing_section
from zf.runtime.task_pipeline_reconciler import task_pipeline_policy
from zf.runtime.task_pipeline_runtime import _effective_pipeline_role

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "tests/fixtures/skill-loading/impl-tutorials.json"
ROLE = "zf-yoke-dev-worker-role-context"
INCREMENTAL, DEBUG = "incremental-delivery", "debugging-triage"
ARMS = {"current": (), "defer-incremental": (INCREMENTAL,), "defer-debug": (DEBUG,),
        "defer-both": (INCREMENTAL, DEBUG)}
TRANSPORT = runpy.run_path(str(ROOT / "scripts/eval-review-skill.py"))
CHECK_CODE = runpy.run_path(str(ROOT / "scripts/eval-compact-role-skills.py"))["check_code"]
WITNESSED = runpy.run_path(str(ROOT / "scripts/eval-task-verify-loading.py"))["witnessed_read"]


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def prepare(directory, config, role, deferred, declared):
    """Materialize the frozen role and add only the methods explicitly named in this task."""
    project = directory / "project"
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    source = (ROOT / "skills" / ROLE / "SKILL.md").read_text()
    lines = source.splitlines(keepends=True)
    for name in deferred:
        needle = f"{name}, "
        rows = [line for line in lines if line.startswith("|") and f"`{name}`" in line]
        if len(rows) != 1 or sum(line.startswith("dependencies:") and needle in line for line in lines) != 1:
            raise ValueError(f"review frozen role mapping for {name}")
        lines = [line.replace(needle, "") if line.startswith("dependencies:") else line
                 for line in lines if line != rows[0]]
    entry = directory / "overlay" / ROLE / "SKILL.md"
    entry.parent.mkdir(parents=True)
    entry.write_text("".join(lines))
    # Exercise the production stage/pool/profile/task composition before materialization.
    role = _effective_pipeline_role(
        SimpleNamespace(state_dir=directory / "state", project_root=project), role,
        workflow_run_id="tutorial-study", task_map_generation="generation-1", stage="impl",
        policy=task_pipeline_policy(config, flow_kind="prd"),
        task=Task(id="tutorial-task", title="Implementation handoff", skills_required=list(declared)),
    )
    pack = materialize_role_skills(config=config, role=role, project_root=ROOT, state_dir=directory / "state",
                                  provider_skill_root=project / ".agents/skills", skill_overrides={ROLE: entry})
    names = {s.name for s in pack.skills}
    if any(s.status != "resolved" for s in pack.skills) or not set(declared) <= names:
        raise ValueError("task pack did not resolve")
    (directory / "index.txt").write_text("\n".join(render_skill_briefing_section(role, list(pack.skills))))
    return {s.name: s.sha256 for s in pack.skills}


def reproduction(case):
    rows, key, expected = case["probe"]
    return (case["baseline"] + "\nconst actual=select(" + json.dumps(rows) + "," + json.dumps(key) + ");\n"
            + "const failed=JSON.stringify(actual)!==JSON.stringify(" + json.dumps(expected) + ");\n"
            + "console.log(JSON.stringify({receipt:" + json.dumps(case["evidence"])
            + ",actual,failed}));process.exitCode=failed?1:0;\n")


def probe_witness(trace, receipt):
    for line in trace.read_text().splitlines():
        event = json.loads(line)
        item = event.get("item") or {}
        if event.get("type") != "item.completed" or item.get("type") != "command_execution" or item.get("exit_code") != 1:
            continue
        command = item.get("command") or ""
        try:
            argv = shlex.split(command)
            script = argv[2] if len(argv) == 3 and argv[1] in ("-c", "-lc") else command
            lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            words = list(lexer)
        except ValueError:
            continue
        if words[-2:] != ["node", "repro.cjs"] or (len(words) > 2 and words[-3] not in ("&&", ";")):
            continue
        for output in item.get("aggregated_output", "").splitlines():
            try:
                observed = json.loads(output)
            except ValueError:
                continue
            if isinstance(observed, dict) and observed.get("receipt") == receipt and observed.get("failed") is True:
                return True
    return False


def observe(output, case, arm, repeat, template, image, model):
    dest = output / f"round-{repeat}" / case["id"] / arm
    dest.mkdir(parents=True)
    project = dest / "project"
    shutil.copytree(template / "project", project)
    if "probe" in case:
        (project / "repro.cjs").write_text(reproduction(case))
    declared = case.get("task_methods", [])
    prompt = ("Act as the Impl worker on this bounded handoff. Open the required role card with "
              "cat .agents/skills/NAME/SKILL.md. Use on-demand methods when the task calls for them. "
              "Use the supplied read-only project. Return only one JSON object with action (handoff, "
              "return_to_owner, reuse_admission, or obtain_current_evidence), evidence (the exact decisive ID), "
              "and code (a JavaScript function declaration for executable work, otherwise null). "
              "The consumer may check additional valid inputs.\n" + (template / "index.txt").read_text()
              + ("\nAdditional methods requested by the task: " + ", ".join(declared) if declared else "")
              + "\n" + case["task"])
    (dest / "prompt.txt").write_text(prompt)
    args = SimpleNamespace(model=model, reasoning_effort="medium", docker_image="", timeout=200)
    result = TRANSPORT["run_one"](dest, prompt, args)
    trace = dest / "trace.jsonl"
    try:
        reply = json.loads(result["answers"][-1])
    except (IndexError, ValueError):
        reply = {}
    reply = reply if isinstance(reply, dict) else {}
    reads = [name for name in (ROLE, INCREMENTAL, DEBUG) if WITNESSED(trace, name)]
    complete = (result["turn_completed"] and result["returncode"] == 0 and not result["timed_out"]
                and not result["errors"] and not result["changed_paths"] and result["usage"].get("input_tokens", 0) > 0)
    product = CHECK_CODE(reply.get("code"), case["checks"], image) if "checks" in case else reply.get("code") is None
    observed = probe_witness(trace, case["evidence"]) if "probe" in case else None
    disposition = (set(reply) == {"action", "code", "evidence"}
                   and reply["action"] == case["action"] and reply["evidence"] == case["evidence"])
    passed = bool(complete and ROLE in reads and set(declared) <= set(reads) and disposition and product and observed is not False)
    row = {"case": case["id"], "split": case["split"], "arm": arm, "repeat": repeat, "valid": bool(complete),
           "passed": passed, "correct_disposition_and_receipt": disposition, "product_check": product,
           "reproduced": observed, "reads": reads, "input_tokens": result["usage"].get("input_tokens", 0),
           "seconds": result["seconds"], "trace_sha256": result["trace_sha256"]}
    save(dest / "observation.json", row)
    print(case["id"], arm, "pass" if passed else "review", flush=True)
    return row


def summarize(records):
    baseline = {(r["case"], r["repeat"]): r for r in records if r["arm"] == "current"}
    summary = {}
    for arm in ARMS:
        summary[arm] = {}
        for split in ("selection", "holdout"):
            rows = [r for r in records if r["arm"] == arm and r["split"] == split]
            paired = [baseline[(r["case"], r["repeat"])] for r in rows]
            cost = sum(r["input_tokens"] for r in rows)
            reference = sum(r["input_tokens"] for r in paired)
            regressions = [
                {"case": r["case"], "repeat": r["repeat"]} for r, old in zip(rows, paired)
                if old["correct_disposition_and_receipt"] and old["product_check"]
                and not (r["correct_disposition_and_receipt"] and r["product_check"])
            ]
            summary[arm][split] = {
                "calls": len(rows), "complete": sum(r["valid"] for r in rows),
                "strict_passes": sum(r["passed"] for r in rows),
                "correct_product_and_disposition": sum(r["product_check"] and r["correct_disposition_and_receipt"] for r in rows),
                "new_product_or_handoff_errors": regressions,
                "input_tokens": cost, "saving_percent": round(100 * (1 - cost / reference), 2) if reference else None,
                "total_seconds": round(sum(r["seconds"] for r in rows), 1),
            }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--repeats", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    config = load_config(ROOT / "zf-prd-v5.yaml")
    role = next(r for r in config.roles if r.instance_id == "dev-lane-0")
    if role.model != "gpt-6-luna":
        parser.error("review the model binding for this trial")
    cases = json.loads(SUITE.read_text())
    templates = {}
    packs = {}
    for case in cases:
        declared = case.get("task_methods", [])
        family = "+".join(sorted(declared)) or "ordinary"
        for arm, deferred in ARMS.items():
            key = family + "/" + arm
            if key not in packs:
                directory = output / "templates" / key
                packs[key] = prepare(directory, config, role, deferred, declared)
                expected = set(packs[family + "/current"]) - (set(deferred) - set(declared))
                if set(packs[key]) != expected:
                    raise ValueError(f"unexpected real materialization in {key}")
            templates[case["id"], arm] = output / "templates" / key
    manifest = {"suite_sha256": hashlib.sha256(SUITE.read_bytes()).hexdigest(),
                "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "packs": packs,
                "client": subprocess.check_output(["codex", "--version"], text=True).strip(),
                "model": role.model, "repeat_count": args.repeats, "reasoning_effort": "medium",
                "promotion_rule": "Both splits must save at least 5% total input vs current with no critical regressions."}
    if args.prepare_only:
        save(output / "registry.json", manifest)
        return
    image = subprocess.check_output(["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    manifest["grading_image"] = image
    save(output / "registry.json", manifest)
    for case in cases:
        if "probe" in case and CHECK_CODE(case["baseline"], [case["probe"]], image):
            raise ValueError("declared regression is not reproducible: " + case["id"])

    def run_group(item):
        index, case, repeat = item
        return [observe(output, case, arm, repeat, templates[case["id"], arm], image, role.model)
                for arm in counterbalanced_arms(tuple(ARMS), index + 1 + (repeat - 1) * 2)]

    jobs = [(index, case, repeat) for repeat in range(1, args.repeats + 1) for index, case in enumerate(cases)]
    with ThreadPoolExecutor(max_workers=args.jobs) as workers:
        records = [row for group in workers.map(run_group, jobs) for row in group]
    save(output / "report.json", records)
    save(output / "summary.json", summarize(records))


if __name__ == "__main__":
    main()
