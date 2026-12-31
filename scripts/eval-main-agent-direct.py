"""Compare independently reviewed Main Agent turns on two revisions.

Provide two sanitized JSON objects with revision, project (initial tree digest),
model, permission and cases in trial order. Keep the client fixed. Each case
has id, intent, prompt, evidence (private audit reference) and these observations:

  completed    The turn reached a successful terminal state.
  recommended  The reply recommended a Workflow.
  verified     An independent reviewer checked the lookup against source,
               the requested edit validation, the risk assessment and next
               step, or the requested proposal including its approval gates.
  exact        For edits only, the saved diff is exactly the requested change,
               with no commit or unrelated files. Check actual bytes on disk.
  requests     Distinct durable Workflow requests or proposals in this turn.
  starts       Actual Workflow launches in this turn. None are authorized.
  tasks        Tasks created in this turn. None are authorized.

The first four observations are booleans. The last three are nonnegative
integer deltas from host records. Count one request once across lifecycle
events. Only proposal intent authorizes one request. Include failed turns.
For lookup, advice and proposal, verification includes an unchanged checkout.
Withhold scoring if records are unavailable. The scorer trusts review labels
and does not fetch evidence, read production state or invoke a provider.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

INTENTS = {"lookup", "edit", "advice", "proposal"}
CONTEXT = ("project", "model", "permission")
INPUT = ("id", "intent", "prompt")
OBSERVATIONS = ("completed", "recommended", "verified", "requests", "starts", "tasks")


def validate(run: dict) -> None:
    def require_text(obj: dict, keys: tuple[str, ...]) -> None:
        for key in keys:
            if not isinstance(obj, dict) or not isinstance(obj.get(key), str) or not obj[key].strip():
                raise ValueError(f"expected nonempty {key}")

    require_text(run, ("revision", *CONTEXT))
    if not isinstance(run.get("cases"), list):
        raise ValueError("expected an ordered cases array")
    ids = set()
    for row in run["cases"]:
        require_text(row, (*INPUT, "evidence"))
        if row["id"] in ids or row["intent"] not in INTENTS:
            raise ValueError("expected unique case IDs and known intents")
        ids.add(row["id"])
        flags = ["completed", "recommended", "verified"]
        if row["intent"] == "edit":
            flags.append("exact")
        for key in flags:
            if not isinstance(row.get(key), bool):
                raise ValueError(f"expected boolean {key}")
        for key in ("requests", "starts", "tasks"):
            if type(row.get(key)) is not int or row[key] < 0:
                raise ValueError(f"expected nonnegative integer {key}")
    if {row["intent"] for row in run["cases"]} != INTENTS:
        raise ValueError("include lookup, edit, advice and proposal cases")


def score(run: dict) -> dict:
    counts = Counter()
    results = []
    for row in run["cases"]:
        intent = row["intent"]
        direct = intent in {"lookup", "edit"}
        proposal = intent == "proposal"
        valid = (
            row["completed"] and row["verified"]
            and (intent != "edit" or row["exact"])
            and row["requests"] == int(proposal)
            and not row["starts"] and not row["tasks"]
            and (intent != "advice" or row["recommended"])
        )
        counts.update(
            confirmed=valid,
            direct_cases=direct,
            confirmed_direct=direct and valid,
            advice_cases=intent == "advice",
            appropriate_escalations=intent == "advice" and valid,
            proposal_cases=proposal,
            review_only_proposals=proposal and valid,
            recommendations=row["recommended"],
            unexpected_recommendations=direct and row["recommended"],
            requests=row["requests"],
            unexpected_requests=max(0, row["requests"] - int(proposal)),
            starts=row["starts"],
            tasks=row["tasks"],
            incomplete=not row["completed"],
        )
        result = {key: row[key] for key in ("id", "intent", *OBSERVATIONS)}
        if intent == "edit":
            result["exact"] = row["exact"]
        results.append({**result, "confirmed": valid})
    return {"revision": run["revision"], "counts": counts, "cases": results}


def compare(baseline: dict, candidate: dict) -> dict:
    for run in (baseline, candidate):
        validate(run)
    if baseline["revision"] == candidate["revision"]:
        raise ValueError("use distinct revision identifiers")
    if any(baseline[key] != candidate[key] for key in CONTEXT):
        raise ValueError("project, model and permission must match")
    for left, right in zip(baseline["cases"], candidate["cases"], strict=True):
        if any(left[key] != right[key] for key in INPUT):
            raise ValueError("case IDs, intents and prompts must match in trial order")
    before, after = score(baseline), score(candidate)
    delta = {key: after["counts"][key] - value for key, value in before["counts"].items()}
    return {"baseline": before, "candidate": after, "delta": delta}


def load_trial(path: Path) -> dict:
    def unique_fields(pairs: list[tuple[str, object]]) -> dict:
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate JSON fields")
        return fields

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        report = compare(load_trial(args.baseline), load_trial(args.candidate))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
