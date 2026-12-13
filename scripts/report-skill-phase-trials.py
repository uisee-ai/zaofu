"""Verify paired trial manifests against local provider evidence and summarize matched comparisons."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
WORK = runpy.run_path(str(ROOT / "scripts/eval-compact-role-skills.py"))
CHANNEL = runpy.run_path(str(ROOT / "scripts/eval-channel-skill-protocol.py"))
TRANSPORT = WORK["TRANSPORT"]


def read(path):
    return json.loads(path.read_text())


def require(ok, location):
    if not ok:
        raise ValueError(f"inconsistent trial evidence: {location}")


def verified(folder, *, channel=False, suite="cases"):
    registry = read(folder / "registry.json")
    report = read(folder / "report.json")
    if channel:
        cases = CHANNEL["CASES"]
        expected = {(name, repeat, arm) for name in cases for repeat in (1, 2) for arm in ("current", "candidate")}
        template, error = CHANNEL["materialize_channel_template"]("prd-clarification")
        require(not error, "channel template")
        member = next(m for m in template["members"] if m["member_id"] == "synthesizer")
    else:
        cases = {c["id"]: c for c in read(WORK["FIXTURES"] / (suite + ".json"))}
        expected = {(name, 0, k.split("/")[1]) for name, case in cases.items()
                    for k in registry["templates"] if k.split("/")[0] == case["role"]}
    observations = []
    for row in report:
        name, arm, repeat = row["case"], row["arm"], row.get("repeat", 0)
        key = (name, repeat, arm)
        require(key in expected, key)
        expected.remove(key)
        case = cases[name]
        run = folder / (f"{name}-{repeat}" if channel else f"runs/{name}") / arm
        trace = run / "trace.jsonl"
        raw = read(run / "result.json")
        parsed = TRANSPORT["collect_trace"](trace)
        for field, value in parsed.items():
            require(raw[field] == value, (key, field))
        require(row["usage"] == parsed["usage"], key)
        model = raw["command"][raw["command"].index("-m") + 1]
        role = "synthesizer" if channel else case["role"]
        require(model == row["model"] == ("gpt-6-astra" if role == "orchestrator" else "gpt-6-luna"), key)
        require(model in raw["command"] and 'model_reasoning_effort="high"' in raw["command"], key)
        require(hashlib.sha256(trace.read_bytes()).hexdigest() == row["trace_sha256"] == raw["trace_sha256"], key)
        require(hashlib.sha256((run / "prompt.txt").read_bytes()).hexdigest() == row["prompt_sha256"], key)
        require(raw["before_digest"] == TRANSPORT["digest"](TRANSPORT["snapshot"](run / "project")) == raw["after_digest"], key)
        valid = bool(parsed["turn_completed"] and not raw["returncode"] and not raw["timed_out"] and
                     not raw["changed_paths"] and not parsed["errors"] and parsed["usage"].get("input_tokens", 0) > 0
                     and (not channel or not parsed["commands"]))
        require(valid == row["valid"], key)
        answer = parsed["answers"][-1] if parsed["answers"] else ""
        if channel:
            refs = row["method_digests"]
            require(all(hashlib.sha256((ROOT / ref).read_bytes()).hexdigest() == digest
                        for ref, digest in refs.items()), key)
            policy = registry.get("candidate_policy", "phase-v1")
            omitted = CHANNEL["expected_omissions"](case["stage"], policy) if arm == "candidate" else set()
            require(set(row["guidance"]) == {ref for ref in refs if ref.split("/")[1] not in omitted}, key)
            with TemporaryDirectory() as temp:
                ch, pack = CHANNEL["fixture"](Path(temp), case, member, [])
                ch["context_packs"] = [pack]
                grade = CHANNEL["grade"](answer, case, ch, {"context_pack_id": pack["context_pack_id"]})
            require(grade == row["grade"], key)
            failures = [] if grade == "pass" else [grade]
            reads = []
        else:
            package = registry["templates"][f"{role}/{arm}"]
            installed = run / "project/.agents/skills"
            require(package["files_digest"] == TRANSPORT["digest"](TRANSPORT["snapshot"](installed)), key)
            failures = WORK["grade"](case, answer, registry["image"])
            require(failures == row["artifact_failures"], key)
            reads = [n for n in package["skills"] if WORK["WITNESS"](trace, n)]
            missing = sorted(set(package["required"]) - set(reads))
            require(reads == row["reads"] and missing == row["missing_required_reads"], key)
            failures += ["unwitnessed:" + n for n in missing]
        observations.append({"case": name, "arm": arm, "repeat": repeat, "split": case["split"],
                             "language": case["language"], "role": role, "stage": case.get("stage", role),
                             "model": model, "passed": valid and not failures, "valid": valid, "failures": failures,
                             "input": parsed["usage"].get("input_tokens", 0), "cached": parsed["usage"].get("cached_input_tokens", 0),
                             "output": parsed["usage"].get("output_tokens", 0), "reads": reads,
                             "trace_sha256": row["trace_sha256"], "prompt_sha256": row["prompt_sha256"]})
    require(not expected, sorted(expected))
    return observations


def comparisons(rows):
    totals = defaultdict(list)
    for row in rows:
        totals[row["stage"], row["arm"], row["split"]].append(row)
    comparisons = []
    for (stage, arm, split), group in sorted(totals.items()):
        if arm == "current":
            continue
        baseline = "current" if arm in ("card", "candidate") else "card"
        base = totals[stage, baseline, split]
        require({(r["case"], r["repeat"]) for r in base} == {(r["case"], r["repeat"]) for r in group}, stage)
        orig, cand = (sum(r["input"] for r in g) for g in (base, group))
        delta = round(100 * (orig - cand) / orig, 2) if orig else None
        comparisons.append({"stage": stage, "baseline": baseline, "arm": arm, "split": split, "pairs": len(base),
                            "base_pass": sum(r["passed"] for r in base), "candidate_pass": sum(r["passed"] for r in group),
                            "base_input": orig, "candidate_input": cand, "saving_pct": delta})
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("roles", "confirmation", "channel", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    rows = (verified(args.roles) + verified(args.confirmation, suite="confirmation")
            + verified(args.channel, channel=True))
    versions = {key: {k: v for k, v in read(folder / "registry.json").items()
                      if k in ("client", "image", "effort", "script_sha256", "fixtures", "templates", "candidate_policy")}
                for key, folder in (("roles", args.roles), ("confirmation", args.confirmation), ("channel", args.channel))}
    versions["channel"]["method_digests"] = read(args.channel / "report.json")[0]["method_digests"]
    with args.output.open("x") as out:
        json.dump({"versions": versions, "comparisons": comparisons(rows), "observations": rows}, out, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
