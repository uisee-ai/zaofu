"""Freeze and run one bounded, counterbalanced developer-skill experiment. No publication."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile

from developer_skill_trials import (
    ARMS, CASES, ROOT, checkout, freeze, git, prompt, regression, regression_outcome, save, sha, trial,
)


def build_plan(group: str, model: str, effort: str, seed: int, base: str, timeout: int, image: str) -> dict:
    cases = []
    for case in json.loads(CASES.read_text()):
        if (not re.fullmatch(r"[a-z]+-[1-9][0-9]*", case["id"])
                or bool(case.get("oracle")) == bool(case.get("rubric"))):
            raise ValueError("Invalid task ID or missing independent criterion")
        if group != "all" and bool(case.get("oracle")) != (group == "implementation"):
            continue
        revision = freeze(case["revision"])
        before = freeze(revision + "^")
        if not git("diff", "--name-only", before, revision, "--", "src/zf").strip():
            raise ValueError(f"Missing historical change for {case['id']}")
        cases.append(dict(case, revision=revision, before=before, prompt_sha256=sha(prompt(case).encode())))
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Empty or duplicate cases")
    rng = random.Random(seed)
    rng.shuffle(cases)
    jobs = []
    for offset in range(len(ARMS)):
        batch = [(case["id"], ARMS[(idx + offset) % len(ARMS)]) for idx, case in enumerate(cases)]
        rng.shuffle(batch)
        jobs.extend(batch)
    return dict(version=1, model=model, effort=effort, seed=seed, base=freeze(base), cases=cases,
                jobs=jobs, timeout=timeout, image=image, group=group,
                runner=sha((ROOT / "scripts/developer_skill_trials.py").read_bytes()))


def execute(plan: dict, directory: Path, workers: int) -> None:
    plan_digest = sha((directory / "plan.json").read_bytes())
    cases = {c["id"]: c for c in plan["cases"]}

    def run(pair):
        key, arm = pair
        try:
            result = trial(cases[key], arm, plan["base"], plan["image"], plan["model"],
                           plan["effort"], plan["timeout"])
        except Exception as exc:
            result = dict(case=key, arm=arm, valid=False, failure=f"{type(exc).__name__}: {exc}"[:320])
        save(directory / f"{key}.{arm}.json", dict(result, plan=plan_digest))
        print(key, arm, "valid", result["valid"], "gate", result.get("acceptance", {}).get("passed"),
              "time", result.get("provider", {}).get("seconds"), flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(run, plan["jobs"]))


def calibrate(plan: dict, directory: Path, workers: int) -> bool:
    """Check that the original test catches the old behavior and accepts the historical fix."""
    def control(case):
        results = {}
        for phase in ("before", "revision"):
            with tempfile.TemporaryDirectory(prefix="zf-skill-control-", dir="/tmp") as tmp:
                project = Path(tmp) / "project"
                checkout(case[phase], project, fixture=True)
                results[phase] = regression(case, project, plan["image"])
        old = results["before"]
        # A failing assertion can also produce a teardown error. Keep both diagnostics visible.
        caught = old["exit"] == 1 and bool(re.search(r"\b[1-9]\d* failed\b", old["output"][-240:]))
        ok = caught and regression_outcome(results["revision"]) is True
        save(directory / f"{case['id']}.json", dict(results, calibrated=ok))
        print(case["id"], "calibrated", ok, flush=True)
        return ok

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(control, plan["cases"]))
    return all(results)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--group", choices=["implementation", "analysis", "all"], default="all")
    parser.add_argument("--model", default="gpt-6.3-astra")
    parser.add_argument("--effort", choices=["low", "medium", "high"], default="low")
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--seed", type=int, default=12181608)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--timeout", type=int, choices=range(30, 601), default=240, metavar="SECONDS")
    parser.add_argument("--image", default="mcr.microsoft.com/playwright:v1.62.0-noble")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="Use authenticated Codex. Default is offline preparation.")
    mode.add_argument("--calibrate", action="store_true", help="Run only historical controls in offline Docker")
    parser.add_argument("--max-calls", type=int, default=0)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use a fresh output directory")
    if args.calibrate and args.group == "analysis":
        parser.error("only implementation tasks have historical test controls")
    group = "implementation" if args.calibrate else args.group
    plan = build_plan(group, args.model, args.effort, args.seed, args.base, args.timeout, args.image)
    if args.run:
        if len(plan["jobs"]) > args.max_calls:
            parser.error("set --max-calls to cover the frozen jobs")
        plan["cli"] = subprocess.check_output(["codex", "--version"], text=True).strip()
    if (args.run or args.calibrate) and any(c.get("oracle") for c in plan["cases"]):
        plan["image"] = subprocess.check_output(
            ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True).strip()
    args.output.mkdir(parents=True, mode=0o700)
    save(args.output / "plan.json", plan)
    print("cases", len(plan["cases"]), "calls", len(plan["jobs"]) if args.run else 0, flush=True)
    if args.calibrate:
        return int(not calibrate(plan, args.output, args.jobs))
    if args.run:
        execute(plan, args.output, args.jobs)
        return int(any(not json.loads((args.output / f"{key}.{arm}.json").read_text())["valid"]
                       for key, arm in plan["jobs"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
