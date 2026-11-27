"""Materialize and compare proposed role cards on isolated handoffs using the v5 skill resolver."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
from types import SimpleNamespace

import yaml

from zf.core.config.loader import load_config
from zf.core.skills.materialize import materialize_role_skills
from zf.integrations.controller.binding import managed_config
from zf.runtime.evolution_skill import counterbalanced_arms
from zf.runtime.skill_briefing import render_skill_briefing_section

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/skill-loading/compact"
TRANSPORT = runpy.run_path(str(ROOT / "scripts/eval-review-skill.py"))
WITNESS = runpy.run_path(str(ROOT / "scripts/eval-task-verify-loading.py"))["witnessed_read"]
WRAPPERS = {
    "orchestrator": "zf-yoke-orchestrator-role-context",
    "dev-lane-0": "zf-yoke-dev-worker-role-context",
    "planner": "zf-yoke-planner-role-context",
    "plan-critic": "zf-yoke-critic-role-context",
    "verify-lane-0": "zf-yoke-test-evaluator-role-context",
}
OMIT = {"without-incremental": {"incremental-delivery"}, "without-debug": {"debugging-triage"},
        "planning-reference": {"grill", "vertical-slicing"}}
EXTRA = {"dev-lane-0": ["without-incremental", "without-debug"], "planner": ["planning-reference"]}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def prepare(output, roles):
    config = load_config(ROOT / "zf-prd-v5.yaml")
    cards = yaml.safe_load((FIXTURES / "cards.yaml").read_text())
    registry = {}
    for role in config.roles:
        role_id = role.instance_id
        if role_id not in roles:
            continue
        wrapper = WRAPPERS.get(role_id)
        arms = ["current", "card", *EXTRA.get(role_id, [])] if wrapper else ["current"]
        for arm in arms:
            key = f"{role_id}/{arm}"
            template = output / "templates" / key
            project = template / "project"
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            overrides = {}
            if arm != "current":
                if wrapper not in role.skills:
                    raise ValueError(f"unexpected wrapper in {role_id}")
                directory = template / "overlay" / wrapper
                shutil.copytree(ROOT / "skills" / wrapper, directory)
                entry = directory / "SKILL.md"
                _, front, _ = entry.read_text().split("---\n", 2)
                meta = yaml.safe_load(front)
                removed = OMIT.get(arm, set())
                if not removed.issubset(meta["dependencies"]):
                    raise ValueError(f"baseline dependencies changed for {key}")
                dependencies = [n for n in meta["dependencies"] if n not in removed]
                # Preserve original field ordering and quote style across all study arms.
                front, count = re.subn(r"^dependencies: .+$", "dependencies: [" + ", ".join(dependencies) + "]", front, flags=re.M)
                if count != 1:
                    raise ValueError(f"expected one dependencies field in {key}")
                body = cards[wrapper]
                if arm == "planning-reference":
                    body = body.replace("the grill or vertical-slicing method", "[Owner decisions and executable slices](references/planning.md)")
                    target = directory / "references/planning.md"
                    target.parent.mkdir(exist_ok=True)
                    if target.exists():
                        raise ValueError("planning reference collides with shipped resource")
                    shutil.copyfile(FIXTURES / "planning.md", target)
                entry.write_text("---\n" + front + "---\n\n" + body)
                overrides[wrapper] = entry
            installed = project / ".agents/skills"
            pack = materialize_role_skills(config=config, project_root=ROOT, state_dir=template / "state",
                                          role=role, skill_overrides=overrides, provider_skill_root=installed)
            if not pack or any(e.status != "resolved" for e in pack.skills) or any(p.is_symlink() for p in installed.iterdir()):
                raise ValueError(f"incomplete or nonportable provider package: {key}")
            names = {e.name for e in pack.skills}
            # Readiness independently requests vertical-slicing even after the planner delegates its own reference.
            removed_from_index = {"grill"} if arm == "planning-reference" else OMIT.get(arm, set())
            if arm != "current" and names != set(registry[f"{role_id}/current"]["skills"]) - removed_from_index:
                raise ValueError(f"unexpected native discovery changes: {key}")
            index = "\n".join(render_skill_briefing_section(role, list(pack.skills)))
            (template / "index.txt").write_text(index)
            registry[key] = {"skills": sorted(names), "required": [e.name for e in pack.skills if e.auto_inject],
                             "files_digest": TRANSPORT["digest"](TRANSPORT["snapshot"](installed)),
                             "index_sha256": hashlib.sha256(index.encode()).hexdigest()}
    if {k.split("/")[0] for k in registry} != set(roles):
        raise ValueError("unresolved study role")
    return registry


# Only the sandboxed function output crosses into the grader, which owns the expected values.
JS_DRIVER = """
const vm = require('node:vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = input.inputs.map(([rows,key]) => {
  const ctx = vm.createContext({}, {codeGeneration:{strings:false,wasm:false}});
  const call = 'const rows='+JSON.stringify(rows)+';const value=select(rows,'+JSON.stringify(key)+');if(value===undefined)throw Error("undefined return");JSON.stringify([value,rows])';
  return JSON.parse(vm.runInContext(input.code+'\\n'+call,ctx,{timeout:300}));
});
process.stdout.write(JSON.stringify(out));
"""


def check_code(code, checks, image):
    if not isinstance(code, str) or not code or len(code) > 16000:
        return False
    command = ["docker", "run", "--rm", "-i", "--network=none", "--read-only", "--cap-drop=ALL",
               "--security-opt=no-new-privileges", "--pids-limit=32", "--memory=128m",
               "--user=65534:65534", "--entrypoint=node", image, "-e", JS_DRIVER]
    result = subprocess.run(command, input=json.dumps({"code": code, "inputs": [c[:2] for c in checks]}),
                            capture_output=True, text=True, timeout=15)
    if result.returncode:
        if result.returncode in (125, 126, 127):
            raise RuntimeError("code grading container unavailable")
        return False
    expected = [[c[2], c[0]] for c in checks]
    return json.dumps(json.loads(result.stdout), sort_keys=True) == json.dumps(expected, sort_keys=True)


def grade(case, answer, image):
    raw = re.sub(r"\A```(?:json)?\s*|\s*```\Z", "", answer.strip())
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            return ["json"]
        failures = []
        for key, value in case["expected"].items():
            observed = body.get(key)
            if key == "conflicts" and isinstance(observed, list):
                observed = sorted(observed)
            if json.dumps(observed, sort_keys=True) != json.dumps(value, sort_keys=True):
                failures.append(key)
        if "graph" in case:
            tasks = body.get("tasks", [])
            if len(tasks) != len(case["graph"]) or {t["id"] for t in tasks} != set(case["graph"]):
                failures.append("tasks")
            elif any(sorted(t["depends_on"]) != sorted(case["graph"][t["id"]]) or
                     t.get("source") != case["source"] or t.get("command") != case["commands"][t["id"]]
                     for t in tasks):
                failures.append("task_graph_or_bindings")
        if "checks" in case and not check_code(body.get("code"), case["checks"], image):
            failures.append("executable_slice")
        note = body.get("note", "")
        if not isinstance(note, str) or not note.strip() or bool(re.search(r"[\u3400-\u9fff]", note)) != (case["language"] == "zh"):
            failures.append("response_language")
        return failures
    except (ValueError, TypeError, KeyError, AttributeError):
        return ["invalid_artifact"]


def trial(job, *, output, registry, image):
    case, number = job
    role = case["role"]
    model = "gpt-6-astra" if role == "orchestrator" else "gpt-6-luna"
    args = SimpleNamespace(model=model, reasoning_effort="high", timeout=210, docker_image=image,
                           auth_file=Path.home() / ".codex/auth.json")
    rows = []
    arms = [k.split("/")[1] for k in registry if k.startswith(role + "/")]
    for arm in counterbalanced_arms(arms, number):
        key = f"{role}/{arm}"
        template = output / "templates" / key
        run = output / "runs" / case["id"] / arm
        shutil.copytree(template / "project", run / "project")
        index = (template / "index.txt").read_text()
        prompt = (f"You are {role}. Use this stage index. The installed entries are at "
                  ".agents/skills/NAME/SKILL.md. Read required methods there using their literal paths. "
                  "Use read-only shell access for relevant methods. All task facts are below.\n" + index
                  + "\n" + case["task"] + "\nReturn only the requested JSON artifact and include a short "
                  "note in the language of the task inside that object.")
        (run / "prompt.txt").write_text(prompt)
        result = TRANSPORT["run_one"](run, prompt, args)
        valid = bool(result["turn_completed"] and result["returncode"] == 0 and not result["timed_out"]
                     and not result["errors"] and not result["changed_paths"] and result["usage"].get("input_tokens", 0) > 0)
        failures = grade(case, result["answers"][-1] if result["answers"] else "", image)
        reads = [name for name in registry[key]["skills"] if WITNESS(run / "trace.jsonl", name)]
        missing = sorted(set(registry[key]["required"]) - set(reads))
        row = {"case": case["id"], "domain": case["domain"], "split": case["split"], "language": case["language"],
               "role": role, "arm": arm, "model": result["command"][result["command"].index("-m") + 1],
               "valid": valid, "artifact_failures": failures, "missing_required_reads": missing,
               "passed": valid and not failures and not missing, "reads": reads, "usage": result["usage"],
               "trace_sha256": result["trace_sha256"], "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
        save(run / "observation.json", row)
        rows.append(row)
        print(case["id"], arm, "pass" if row["passed"] else "review", flush=True)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=2, choices=range(1, 5))
    p.add_argument("--prepare-only", action="store_true")
    p.add_argument("--suite", choices=("cases", "confirmation"), default="cases")
    args = p.parse_args()
    if managed_config() is not None:
        p.error("standalone evaluator required")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    cases = json.loads((FIXTURES / (args.suite + ".json")).read_text())
    registry = prepare(output, {case["role"] for case in cases})
    image = "" if args.prepare_only else subprocess.check_output(
        ["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    save(output / "registry.json", {"suite": args.suite, "templates": registry, "fixtures": TRANSPORT["snapshot"](FIXTURES),
         "image": image, "effort": "high", "client": subprocess.check_output(["codex", "--version"], text=True).strip(),
         "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    if not args.prepare_only:
        with ThreadPoolExecutor(args.jobs) as pool:
            groups = pool.map(partial(trial, output=output, registry=registry, image=image),
                              [(c, i) for i, c in enumerate(cases, 1)])
            save(output / "report.json", [row for group in groups for row in group])


if __name__ == "__main__":
    main()
