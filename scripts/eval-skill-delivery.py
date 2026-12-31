"""Compare supplied developer methods on isolated historical code, without changing publication."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import re
import runpy
import subprocess
import tempfile

import developer_skill_trials as trials
from developer_skill_trials import ROOT, freeze, git, sha
from skill_margin_score import digest, encode, read

LEAN = trials.CASES.parent / "lean"
ARMS = ("original", "lean", "none")
METHODS = {"bug": "zf-bug-reproduction", "feature": "zf-verify-zaofu", "review": "zf-cr"}
HISTORY = runpy.run_path(str(ROOT / "scripts/eval-developer-history.py"))


def variants(base, name, *, checkout_candidate=False):
    original = git("show", f"{base}:skills/{name}/SKILL.md").decode()
    if checkout_candidate:
        # Freeze the edited entry point before any model call. Rules and attachments
        # still come from the same base for both methods.
        candidate = (ROOT / "yoke" / name / "SKILL.md").read_text()
        return dict(original=original, lean=candidate, none="")
    front, body = original.split("\n---\n", 1)
    replacement = (LEAN / (name + ".md")).read_text()
    if not replacement.strip() or len(replacement.encode()) >= len(body.encode()):
        raise ValueError(f"Expected shorter nonempty body for {name}")
    return dict(original=original, lean=front + "\n---\n\n" + replacement, none="")


def request(case, method):
    context = ("\n\n本次适用的方法如下。仅在任务范围内使用，不能扩大权限。\n" + method) if method else ""
    return dict(case, task=case["task"] + context)


def runner_id():
    return {p.name: sha(p.read_bytes()) for p in (Path(__file__), Path(trials.__file__))}


def prepare(base, model, seed, timeout, image, selected=(), *, checkout_candidate=False):
    base = freeze(base)
    methods = {n: variants(base, n, checkout_candidate=checkout_candidate) for n in METHODS.values()}
    cases, jobs = {}, []
    transfer = read(LEAN / "transfer.json")
    for row in read(trials.CASES) + transfer:
        category = row["id"].partition("-")[0]
        if category not in METHODS:
            continue
        key, revision = row["id"], freeze(row["revision"])
        if selected and key not in selected:
            continue
        if (not re.fullmatch(r"[a-z]+-[1-9][0-9]*", key) or key in cases
                or ("oracle" in row) != (category != "review") or ("rubric" in row) != (category == "review")):
            raise ValueError("Duplicate or invalid historical task")
        case = dict(row, revision=revision, before=freeze(revision + "^"),
                    method=METHODS[category], transfer=row in transfer)
        if "oracle" in case:
            test = case["oracle"].split("::")[0]
            case["test_sha"] = sha(git("show", f"{revision}:{test}"))
        cases[key] = case
    if selected and set(cases) != set(selected):
        raise ValueError("Unknown case selection")
    if checkout_candidate:
        for name in {case["method"] for case in cases.values()}:
            if not methods[name]["lean"].strip() or methods[name]["original"] == methods[name]["lean"]:
                raise ValueError(f"Expected an edited entry point for {name}")
    rng = random.Random(seed)
    keys = sorted(cases)
    rng.shuffle(keys)
    for offset in range(len(ARMS)):
        batch = []
        for i, key in enumerate(keys):
            arm = ARMS[(i + offset) % len(ARMS)]
            case = cases[key]
            text = trials.prompt(request(case, methods[case["method"]][arm]))
            batch.append(dict(case=key, arm=arm, prompt_sha=digest(text)))
        rng.shuffle(batch)
        jobs.extend(batch)
    return dict(version=2, model=model, effort="low", timeout=timeout, seed=seed, base=base,
                candidate_source="checkout" if checkout_candidate else "fixture",
                runner=runner_id(), image=image, methods=methods, cases=cases, jobs=jobs)


def validate(plan, signature):
    if plan["version"] not in (1, 2) or digest(encode(plan)) != signature:
        raise ValueError("Frozen plan digest required")
    expected = {(k, arm) for k in plan["cases"] for arm in ARMS}
    for job in plan["jobs"]:
        key, arm = job["case"], job["arm"]
        if (key, arm) not in expected:
            raise ValueError("Duplicate or unplanned arm")
        expected.remove((key, arm))
        case = plan["cases"][key]
        method = plan["methods"][case["method"]][arm]
        if job["prompt_sha"] != digest(trials.prompt(request(case, method))):
            raise ValueError("Prompt drift")
    if expected or not plan["jobs"]:
        raise ValueError("Unbalanced plan")


def supplies(base, project, name, arm):
    # No implicit catalog in any arm. The target text is supplied exactly once in the request.
    paths = ["AGENTS.md", ".claude/rules"]
    if arm != "none":
        if name == "zf-verify-zaofu":
            paths += ["skills/zf-verify-zaofu/references", "skills/zf-harness-verification-checklist"]
        if name == "zf-cr":
            paths += ["skills/zf-cr/references", "skills/zf-cr/scripts"]
    trials.extract(base, project, paths)
    if (project / ".codex/skills").exists() or any(
        (project / folder / name / "SKILL.md").exists() for folder in ("yoke", "skills")
    ):
        raise ValueError("Unexpected discovery or fallback copy")


def run_one(plan, job):
    case, arm = plan["cases"][job["case"]], job["arm"]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.TemporaryDirectory(prefix=f"zf-delivery-{stamp}-", dir="/tmp") as tmp:
        folder = Path(tmp) / "project"
        trials.checkout(case["before"], folder)
        supplies(plan["base"], folder, case["method"], arm)
        if plan["version"] >= 2:
            # Keep the repository's own ignores for generated runtime files.
            trials.extract(case["before"], folder, [".gitignore"])
        trials.init_repo(folder)
        bound = request(case, plan["methods"][case["method"]][arm])
        obs = trials.observe(folder, bound, plan["model"], plan["effort"], plan["timeout"])
        obs.pop("diagnostic", None)
        row = dict(provider=obs, acceptance={})
        if completed(obs) and "oracle" in case:
            try:
                check = trials.assess_patch(case, folder, plan["image"])
                row["acceptance"] = check
                safe = folder.parent / "candidate"
                # Preserve exactly the source handed to Docker for fresh, offline follow-up tests.
                row["sources"] = {p: (safe / p).read_text() for p in check.get("source_sha256", {})}
            except Exception as error:
                row["gate_error"] = type(error).__name__
        return row


def completed(obs):
    return bool(obs.get("completed") and obs.get("exit") == 0 and not obs.get("timed_out")
                and not obs.get("errors") and obs.get("answer", "").strip())


def filename(job):
    return job["case"] + "." + job["arm"] + ".json"


def run(folder, plan, signature, budget, workers):
    validate(plan, signature)
    calls = folder / "calls"
    pending = [j for j in plan["jobs"] if not (calls / filename(j)).exists()]
    if not 1 <= workers <= 6 or len(pending) > budget or plan["runner"] != runner_id():
        raise ValueError("Check runner identity, worker bound and remaining call budget")
    image = subprocess.check_output(["docker", "image", "inspect", plan["image"], "--format", "{{.Id}}"],
                                    text=True).strip()
    client = dict(cli=subprocess.check_output(["codex", "--version"], text=True).strip(),
                  image=image, plan=signature)
    path = folder / "client.json"
    if not path.exists():
        trials.save(path, client)
    if read(path) != client:
        raise ValueError("Cannot mix clients or images")
    live = dict(plan, image=image)

    def execute(job):
        try:
            result = run_one(live, job)
        except Exception as error:
            result = dict(failure=type(error).__name__)
        record = dict(job=job, client=client, result=result)
        trials.save(calls / filename(job), dict(record=record, sha256=digest(encode(record))))
        obs = result.get("provider", {})
        print(job["case"], job["arm"], completed(obs), result.get("acceptance", {}).get("passed"),
              obs.get("seconds"), result.get("failure", ""), flush=True)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(execute, pending))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["prepare", "calibrate", "run", "review", "score"])
    p.add_argument("folder", type=Path)
    p.add_argument("--base", default="HEAD")
    p.add_argument("--model", default="gpt-6.3-astra")
    p.add_argument("--seed", type=int, default=12190423)
    p.add_argument("--timeout", type=int, default=330, choices=range(30, 601), metavar="SECONDS")
    p.add_argument("--image", default="mcr.microsoft.com/playwright:v1.62.0-noble")
    p.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    p.add_argument("--max-calls", type=int, default=0)
    p.add_argument("--plan-sha")
    p.add_argument("--grades", type=Path)
    p.add_argument("--case", action="append", default=[], help="Prepare all three arms of this task")
    p.add_argument("--checkout-candidate", action="store_true", help="Freeze the working SKILL.md as the lean arm")
    args = p.parse_args()
    folder = args.folder
    if args.action == "prepare":
        plan = prepare(args.base, args.model, args.seed, args.timeout, args.image, args.case,
                       checkout_candidate=args.checkout_candidate)
        signature = digest(encode(plan))
        validate(plan, signature)
        folder.mkdir(parents=True, mode=0o700)
        (folder / "calls").mkdir()
        trials.save(folder / "plan.json", plan)
        print(signature, len(plan["jobs"]), "calls")
        return
    plan = read(folder / "plan.json")
    validate(plan, args.plan_sha)
    if args.action == "calibrate":
        out = folder / "controls"
        out.mkdir()
        controls = dict(plan, cases=[c for c in plan["cases"].values() if "oracle" in c])
        if not HISTORY["calibrate"](controls, out, args.workers):
            raise SystemExit("Historical controls did not separate the versions")
    elif args.action == "run":
        run(folder, plan, args.plan_sha, args.max_calls, args.workers)
    else:
        from skill_delivery_score import report
        result = report(folder, plan, args.plan_sha, args.action, args.grades)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
