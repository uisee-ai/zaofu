"""Export shuffled answers for review and re-score developer trials without any model calls."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import secrets
from statistics import median

from developer_skill_trials import ARMS, CORE, git, prompt, regression_outcome, save, sha
from zf.runtime.evolution_skill_claim import paired_skill_lifts


def read(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("Linked evidence is not supported")
    return json.loads(path.read_text(encoding="utf-8"))


def gather(folders: list[Path]) -> tuple[dict, dict]:
    records, signatures = {}, {}
    identity = None
    image = None
    for folder in folders:
        plan = read(folder / "plan.json")
        digest = sha((folder / "plan.json").read_bytes())
        if plan["version"] != 1 or "cli" not in plan:
            raise ValueError("A completed, versioned run is required")
        setup = {k: plan[k] for k in ("cli", "model", "effort", "base", "timeout", "runner", "seed")}
        if identity and identity != setup:
            raise ValueError("Incompatible model, baseline, client or harness")
        identity = setup
        if any("oracle" in case for case in plan["cases"]):
            if image and plan["image"] != image:
                raise ValueError("Incompatible regression environments")
            image = plan["image"]
        manifest = json.loads(git("show", f"{plan['base']}:skills/publication.json"))
        catalogs = {"current": set(manifest["developer_mirrors"]), "core": CORE, "explicit": set()}
        expected = {(c["id"], arm) for c in plan["cases"] for arm in ARMS}
        if len(expected) != len(plan["jobs"]) or set(map(tuple, plan["jobs"])) != expected:
            raise ValueError("The planned jobs are not balanced")
        if {p.name for p in folder.glob("*.json")} != {"plan.json", *(f"{k}.{a}.json" for k, a in expected)}:
            raise ValueError("Missing or unplanned trial receipt")
        for case in plan["cases"]:
            if not re.fullmatch(r"[a-z]+-[1-9][0-9]*", case["id"]) or case["prompt_sha256"] != sha(prompt(case).encode()):
                raise ValueError("Prompt drift")
            for arm in ARMS:
                key = f"{case['id']}.{arm}"
                path = folder / (key + ".json")
                row = read(path)
                if (key in records or row["case"] != case["id"] or row["arm"] != arm or row["plan"] != digest):
                    raise ValueError("Duplicate or mismatched receipt")
                signatures[key] = sha(path.read_bytes())
                provider = row.get("provider", {})
                valid = bool(provider.get("completed") and provider.get("exit") == 0
                             and not provider.get("timed_out") and provider.get("answer", "").strip())
                if valid is not row["valid"]:
                    raise ValueError("Inconsistent model completion")
                if valid and row.get("visible") != sorted(catalogs[arm]):
                    raise ValueError("Unexpected catalog")
                records[key] = (case, row)
    return records, {"setup": dict(identity, image=image), "receipts": signatures}


def export(folders: list[Path], output: Path) -> None:
    """Only review.json is for the grader. Neither filenames nor timing identify the arms."""
    records, bindings = gather(folders)
    review, mapping = {}, {}
    for key, (case, row) in records.items():
        if "oracle" in case or not row["valid"]:
            continue
        token = secrets.token_hex(6)
        mapping[token] = key
        review[token] = {"id": case["id"], "task": case["task"], "rubric": case["rubric"],
                         "answer": row["provider"]["answer"]}
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    save(output / "review.json", review)
    save(output / "mapping.json", dict(bindings, mapping=mapping, review_sha256=sha((output / "review.json").read_bytes())))


def adjudicate(case: dict, row: dict, grade: dict | None) -> tuple[bool | None, str]:
    if not row["valid"]:
        return None, "timeout" if row.get("provider", {}).get("timed_out") else "no_valid_response"
    if "oracle" not in case:
        if (not grade or type(grade.get("passed")) is not bool
                or not isinstance(grade.get("evidence"), str) or not grade["evidence"].strip()):
            raise ValueError("Review requires a boolean and evidence")
        return grade["passed"], grade["evidence"]
    acceptance = row["acceptance"]
    check = acceptance.get("check")
    if not check:
        if acceptance.get("passed") is not False:
            raise ValueError("Missing regression evidence")
        return False, "missing_or_out_of_scope_patch"
    test = case["oracle"].split("::")[0]
    if check["oracle_sha256"] != sha(git("show", f"{case['revision']}:{test}")):
        raise ValueError("Regression test changed")
    outcome = regression_outcome(check)
    if outcome is None:
        return None, "incomplete_test_evidence"
    if acceptance["passed"] is not outcome:
        raise ValueError("Inconsistent regression result")
    return acceptance["passed"], case["oracle"]


def summarize(rows: list[dict]) -> dict:
    grouped, paired = {}, {}
    for arm in ARMS:
        samples = [r for r in rows if r["arm"] == arm]
        durations = [r["seconds"] for r in samples if r["seconds"] is not None]
        usage = [r["usage"] for r in samples]
        totals = {}
        for field in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens"):
            present = [u[field] for u in usage if type(u.get(field)) is int]
            totals[field] = sum(present) if len(present) == len(samples) and min(present) >= 0 else None
        total, cached = totals["input_tokens"], totals["cached_input_tokens"]
        totals["uncached_input_tokens"] = total - cached if None not in (total, cached) and cached <= total else None
        grouped[arm] = dict(
            total=len(samples), passed=sum(r["passed"] is True for r in samples),
            failed=sum(r["passed"] is False for r in samples), unknown=sum(r["passed"] is None for r in samples),
            headers=Counter(n for r in samples for n in r["headers"]),
            median_seconds=median(durations) if durations else None, usage=totals, cost_usd=None,
        )
        paired[arm] = [{"pairing": {"replicate": 1}, "case_results": [
            {"case_id": r["id"], "gate_passed": r["passed"], "score": int(r["passed"] is True)}
            for r in samples]}]
    pairs = paired_skill_lifts(baseline=paired["current"], candidate=paired["core"], control=paired["explicit"])
    if pairs["status"] != "available":
        raise ValueError("No valid pairings")
    return {"counts": grouped, "comparisons": {name.replace("raw", "explicit").replace("candidate", "core"):
            {k: item[k] for k in ("matched_pair_count", "unknown_gate_pairs", "unmatched_pairs",
                                  "rescued_pairs", "regressed_pairs", "net_pass_rate_delta")}
            for name, item in pairs["comparisons"].items()}}


def score(folders: list[Path], output: Path, grades: dict) -> dict:
    records, signatures = gather(folders)
    index = read(output / "mapping.json")
    packets = read(output / "review.json")
    mapping = index["mapping"]
    expected = {key for key, (case, row) in records.items() if "oracle" not in case and row["valid"]}
    if (any(index[key] != value for key, value in signatures.items())
            or index["review_sha256"] != sha((output / "review.json").read_bytes())
            or set(mapping.values()) != expected or len(mapping) != len(expected)
            or mapping.keys() != grades.keys() or grades.keys() != packets.keys()):
        raise ValueError("Changed inputs, mismatched or incomplete grades")
    review = {}
    for token, key in mapping.items():
        case, row = records[key]
        packet = packets[token]
        if (packet["answer"] != row["provider"]["answer"] or packet["id"] != case["id"]
                or packet["rubric"] != case["rubric"] or packet["task"] != case["task"]):
            raise ValueError("Review does not match frozen evidence")
        review[key] = grades[token]
    rows = []
    for key, (case, row) in records.items():
        passed, evidence = adjudicate(case, row, review.get(key))
        provider = row.get("provider", {})
        rows.append(dict(id=case["id"], arm=row["arm"], passed=passed, evidence=evidence,
                         seconds=provider.get("seconds"), usage=provider.get("usage", {}),
                         headers=provider.get("witnessed_headers", []), commands=len(provider.get("steps", []))))
    domains = sorted({r["id"].split("-")[0] for r in rows})
    incomplete = {r["id"] for r in rows if r["passed"] is None}
    complete = [r for r in rows if r["id"] not in incomplete]
    return dict(**summarize(rows), setup=signatures["setup"], rows=rows,
                complete_triplets=summarize(complete) if complete else None,
                excluded_from_triplets=sorted(incomplete),
                domains={g: summarize([r for r in rows if r["id"].startswith(g + "-")]) for g in domains})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["export", "score"])
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--grades", type=Path)
    args = parser.parse_args()
    if args.mode == "export":
        export(args.runs, args.review)
    elif not args.grades:
        parser.error("score requires --grades")
    else:
        print(json.dumps(score(args.runs, args.review, read(args.grades)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
