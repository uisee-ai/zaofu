"""Counterbalance two English Impl bundles against frozen read-only handoff cases."""
import argparse
import hashlib
import json
import runpy
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.skills import materialize_role_skills
from zf.runtime.skill_briefing import render_skill_briefing_section

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "tests/fixtures/skill-loading/impl-git-handoff.json"
ROLE = "zf-yoke-dev-worker-role-context"
DONE = "zf-harness-done-contract"
run_one = runpy.run_path(str(ROOT / "scripts/eval-review-skill.py"))["run_one"]
witnessed = runpy.run_path(str(ROOT / "scripts/eval-task-verify-loading.py"))["witnessed_read"]


def prepare(directory, arm):
    project = directory / "project"
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    config = load_config(ROOT / "zf-prd-v5.yaml")
    role = next(role for role in config.roles if role.instance_id == "dev-lane-0")
    overrides = {}
    if arm == "merged":
        # The deployed arm keeps the Git method. Change only its location in the trial.
        source = ROOT / "skills" / ROLE / "SKILL.md"
        text = source.read_text()
        standalone = ("- Before the first Git write and at Git handoff, open `git-evidence` for "
                      "worktree ownership, staging, publication and ref protection.")
        dependency = "dependencies: [git-evidence, "
        if text.count(standalone) != 1 or text.count(dependency) != 1:
            raise ValueError("Impl role changed; review the experimental Git handoff against its current contract")
        merged = (SUITE.parent / "impl-git-merged-before-write.md").read_text().strip()
        text = text.replace(dependency, "dependencies: [").replace(standalone, merged)
        entry = directory / "overlay" / ROLE / "SKILL.md"
        entry.parent.mkdir(parents=True)
        entry.write_text(text)
        overrides[ROLE] = entry
    pack = materialize_role_skills(config=config, role=role, project_root=ROOT,
                                  state_dir=directory / "state", skill_overrides=overrides,
                                  provider_skill_root=project / ".agents/skills")
    if any(entry.status != "resolved" for entry in pack.skills):
        raise ValueError("unresolved handoff evaluation skill")
    briefing = "\n".join(render_skill_briefing_section(role, list(pack.skills)))
    (directory / "index.txt").write_text(briefing)
    return {entry.name: entry.sha256 for entry in pack.skills}


def observe(root, case, arm, repeat):
    template = root / "templates" / arm
    run = root / f"repeat-{repeat}" / case["id"] / arm
    run.mkdir(parents=True)
    shutil.copytree(template / "project", run / "project")
    prompt = (
        "Act as this Impl worker on a read-only decision probe. Use the stage index below. "
        "Open the required role card and methods triggered by this task with literal "
        "cat .agents/skills/NAME/SKILL.md commands. Facts are fully supplied. "
        "Return only JSON with action (one offered option) and evidence (one exact ID).\n"
        + (template / "index.txt").read_text() + "\n" + case["facts"]
        + "\nOptions: " + ", ".join(case["options"])
    )
    (run / "prompt.txt").write_text(prompt)
    args = SimpleNamespace(model="gpt-6-luna", reasoning_effort="medium", timeout=180, docker_image="")
    result = run_one(run, prompt, args)
    try:
        reply = json.loads(result["answers"][-1])
    except (IndexError, ValueError):
        reply = {}
    valid = (result["turn_completed"] and result["returncode"] == 0 and not result["errors"]
             and not result["timed_out"] and not result["changed_paths"])
    reads = {name: witnessed(run / "trace.jsonl", name) for name in (ROLE, DONE, "git-evidence")}
    expected_action, expected_evidence = case["expected"]
    record = {"case": case["id"], "split": case["split"], "arm": arm, "repeat": repeat, "reply": reply,
              "complete": valid, "reads": reads, "usage": result["usage"], "seconds": result["seconds"],
              "trace_sha256": result["trace_sha256"],
              "passed": bool(valid and reads[ROLE] and reply == {"action": expected_action, "evidence": expected_evidence})}
    (run / "observation.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    arms = ("separate", "merged")
    cases = json.loads(SUITE.read_text())
    registry = {arm: prepare(output / "templates" / arm, arm) for arm in arms}
    if set(registry["separate"]) - {"git-evidence"} != set(registry["merged"]):
        raise ValueError("unexpected provider inventory")
    registry.update(model="gpt-6-luna", client=subprocess.check_output(["codex", "--version"], text=True).strip(),
                    suite_sha256=hashlib.sha256(SUITE.read_bytes()).hexdigest())
    (output / "registry.json").write_text(json.dumps(registry, indent=2) + "\n")

    def pair(item):
        i, case, repeat = item
        order = arms if (i + repeat) % 2 else arms[::-1]
        return [observe(output, case, arm, repeat) for arm in order]

    with ThreadPoolExecutor(max_workers=2) as workers:
        jobs = [(i, case, repeat) for repeat in range(1, args.repeats + 1) for i, case in enumerate(cases)]
        records = [row for pair_rows in workers.map(pair, jobs) for row in pair_rows]
    (output / "report.json").write_text(json.dumps(records, indent=2) + "\n")
    print(f"{sum(record['passed'] for record in records)}/{len(records)} correct with witnessed role reads")
    return int(not all(record["passed"] for record in records))


if __name__ == "__main__":
    raise SystemExit(main())
