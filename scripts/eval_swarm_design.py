"""Prepare anonymized design responses and score a complete, predeclared trial matrix."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from math import isfinite
from pathlib import Path
from secrets import SystemRandom, token_hex
from statistics import mean

WEIGHTS = dict(requirements=20, architecture=20, failure_modes=20, feasibility=15, testability=15, simplicity=10)


def _slots(spec: dict) -> set[tuple[str, str, int]]:
    arms, cases, repeats = spec["arms"], spec["cases"], spec["repeats"]
    if (not arms or not cases or type(repeats) is not int or repeats <= 0
            or any(not isinstance(s, str) or not s for s in [*arms, *cases])
            or len(set(arms)) != len(arms) or len(set(cases)) != len(cases)):
        raise ValueError("Invalid comparison matrix.")
    held_out = spec.get("held_out", [])
    if not isinstance(held_out, list) or not set(held_out) < set(cases):
        raise ValueError("Held-out cases must leave a nonempty reference suite.")
    return {(arm, case, i) for arm in arms for case in cases for i in range(1, repeats + 1)}


def _slot(row: dict) -> tuple[str, str, int]:
    return row["arm"], row["case"], row["repeat"]


def _validate(spec: dict, rows: list[dict]) -> None:
    slots = _slots(spec)
    if len(rows) != len(slots) or {_slot(r) for r in rows} != slots:
        raise ValueError("Expected one observation per trial, including failures.")
    for row in rows:
        seconds = row["seconds"]
        if (type(seconds) not in (int, float) or not isfinite(seconds) or seconds <= 0
                or type(row["repeat"]) is not int):
            raise ValueError("Invalid repetition or elapsed seconds.")


def blind(spec: dict, rows: list[dict]) -> tuple[list[dict], dict]:
    """Keep the key private until grading. Only the case and final text reach the reviewer."""
    _validate(spec, rows)
    packet, key = [], {}
    for row in rows:
        ident = token_hex(12)
        answer, failure = row.get("answer", ""), row.get("failure", "")
        if (not isinstance(answer, str) or not isinstance(failure, str)
                or bool(answer.strip()) == bool(failure.strip())):
            raise ValueError("Record either the published answer or the reason for failure.")
        key[ident] = {k: row[k] for k in ("arm", "case", "repeat", "seconds")}
        if failure.strip():
            key[ident]["failure"] = failure
            continue
        digest = hashlib.sha256(answer.encode()).hexdigest()
        key[ident]["digest"] = digest
        packet.append(dict(id=ident, case=row["case"], answer=answer, digest=digest))
    SystemRandom().shuffle(packet)
    return packet, dict(spec=spec, trials=key)


def _grade(grade: dict, digest: str) -> dict:
    scores = grade["scores"]
    if (grade["digest"] != digest or set(scores) != set(WEIGHTS)
            or any(type(s) is not int or not 0 <= s <= 5 for s in scores.values())):
        raise ValueError("Expected the exact response digest and six integer grades from 0 through 5.")
    for field, size in (("checks", 20), ("probes", 3)):
        flags = grade[field]
        if not isinstance(flags, str) or len(flags) != size or set(flags) - set("01"):
            raise ValueError(f"Expected {size} binary judgments for {field}.")
    if not isinstance(grade["critical"], str) or not isinstance(grade["reason"], str) or not grade["reason"].strip():
        raise ValueError("Supply a reason and a critical counterexample or an empty string.")
    weighted = sum(scores[name] * weight for name, weight in WEIGHTS.items()) / 5
    veto = bool(grade["critical"].strip())
    return dict(weighted=weighted, accepted=not veto, points=0 if veto else weighted,
                checks=grade["checks"].count("1"), probes=grade["probes"].count("1"))


def score(key: dict, grades: list[dict]) -> dict:
    """Keep completion, selected-answer quality and failure-inclusive quality separate."""
    spec, trials = key["spec"], key["trials"]
    _validate(spec, list(trials.values()))
    answered = {k for k, r in trials.items() if "failure" not in r}
    if Counter(g["id"] for g in grades) != Counter(answered):
        raise ValueError("Missing, duplicate or unknown design grade.")
    decisions = {g["id"]: g for g in grades}
    rows = []
    for ident, trial in trials.items():
        row = dict(id=ident, **trial)
        if ident in answered:
            row.update(_grade(decisions[ident], row["digest"]))
        rows.append(row)
    arms = spec["arms"]
    held_out = set(spec.get("held_out", []))
    groups = {arm: summarize([r for r in rows if r["arm"] == arm]) for arm in arms}
    baseline = groups[arms[0]]["seconds"]
    for arm, group in groups.items():
        suite = [r for r in rows if r["arm"] == arm]
        group["reference"] = reference = summarize([r for r in suite if r["case"] not in held_out])
        if held_out:
            group["held_out"] = summarize([r for r in suite if r["case"] in held_out])
        group["targets"] = dict(
            coverage=(reference["coverage"] or 0) >= 0.95,
            probes=(reference["probes"] or 0) >= 2 / 3,
            no_vetoes=not group["vetoes"] and bool(group["completed"]),
            completion=group["completion"] >= 0.90,
            latency=group["seconds"] <= 1.30 * baseline,
        )
    return dict(weights=WEIGHTS, baseline=arms[0], trials=rows, groups=groups)


def summarize(rows: list[dict]) -> dict:
    completed = [r for r in rows if "failure" not in r]
    valid = [r for r in completed if r["accepted"]]
    return dict(
        trials=len(rows), completed=len(completed), vetoes=len(completed)-len(valid),
        completion=len(completed)/len(rows), seconds=mean(r["seconds"] for r in rows),
        completed_seconds=mean(r["seconds"] for r in completed) if completed else None,
        weighted=mean(r["weighted"] for r in completed) if completed else None,
        effective=mean(r.get("points", 0) for r in rows),
        coverage=sum(r["checks"] for r in completed)/(20*len(completed)) if completed else None,
        probes=sum(r["probes"] for r in completed)/(3*len(completed)) if completed else None,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["blind", "score"])
    parser.add_argument("input", type=Path, help="Comparison manifest for blind, completed grades for score")
    parser.add_argument("key", type=Path, help="Private key file created by blind and read by score")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if len({path.resolve() for path in (args.input, args.key, args.output)}) != 3:
        parser.error("Input, key and output must be distinct paths.")
    data = json.loads(args.input.read_text(encoding="utf-8"))
    if args.step == "blind":
        result, key = blind(data["spec"], data["trials"])
        with args.key.open("x", encoding="utf-8") as handle:
            json.dump(key, handle, ensure_ascii=False, indent=2)
    else:
        result = score(json.loads(args.key.read_text(encoding="utf-8")), data)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
