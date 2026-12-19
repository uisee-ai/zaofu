"""Read-only design board contracts. Members select risks and judge design quality."""

from __future__ import annotations

import hashlib
import json

from zf.core.security.redaction import redact_text

PROFILES = {
    "transactions": "Follow ownership of quantities and money across reservations, settlement and reversal.",
    "access": "Trace identity, effective privileges and object boundaries across every access path.",
    "time": "Check intervals, recurring exceptions, clocks and concurrent changes to one resource.",
    "delivery": "Trace external effects across duplicate, delayed, reordered or interrupted operations.",
    "product": "Check the smallest user journey, visible outcomes, recovery and scope tradeoffs.",
}
NOTES = ("rule", "invariant", "counterexample", "decision", "acceptance", "assumption")
FINDING = ("trigger", "steps", "failure", "fix", "expected")
PLAN = (
    'Choose 1-2 relevant profiles from ' + ', '.join(PROFILES) + '. Assign distinct risks across ALL '
    'authors by potential harm, including the interface each should challenge. Give scope, exclusions '
    'and an observable done condition, not document sections. Only JSON '
    '{"profiles":["profile name"],"assignments":{"exact author name":"brief"}}. '
    'Use each author exactly once. Each brief <= 500 characters.'
)
DRAFT = (
    "Deliver the complete design in the requested structure. Resolve conflicts, preserve key rules, "
    "invariants, counterexamples and observable checks. Distinguish assumptions from requirements. "
    "No review recap or claims of execution."
)
REPAIR = (
    "Return the entire corrected design. Address the listed blockers with observable checks. Preserve "
    "unaffected decisions, scope and structure. Do not add optional features or a review recap."
)
REVIEW = (
    "Independently try to falsify the WHOLE candidate against the latest goal. Check assumptions, "
    "cross-section consistency, identity/resource boundaries, state vs real effects, races, retries, "
    "reordering, partial failure, observable tests and unnecessary complexity where applicable. "
    "Block only demonstrable material flaws within scope. Respect reasonable stated assumptions. "
    "Give a trigger, ordered steps, actual wrong outcome, minimal fix and testable expected result "
    "per blocker. Separate suggestions and open questions. Pass if no blockers. No tools. "
    'Only JSON {"version":"copy exact Version","verdict":"pass or revise","evidence":"why",'
    '"blocking":[],"advice":[],"questions":[]}. Arrays of strings for advice and questions. '
    'For revise put 1-3 objects in blocking with string keys ' + ", ".join(FINDING) +
    ". Keep all blockers combined under 800 characters. Use [] for empty lists."
)


def select_profiles(plan: dict) -> list[str]:
    profiles = plan.get("profiles")
    if (not isinstance(profiles, list) or not 1 <= len(profiles) <= 2
            or any(not isinstance(p, str) or p not in PROFILES for p in profiles)
            or len(set(profiles)) != len(profiles)):
        raise ValueError("Choose one or two distinct design risk profiles.")
    return profiles


def risk_rule(run: dict, stage: str) -> str:
    if stage == "plan":
        return PLAN
    if stage not in ("work", "integrate", "revise", "verify", "design_review"):
        return ""
    lenses = " ".join(PROFILES[p] for p in run["profiles"])
    if stage == "verify":
        return (lenses + " Review only the assigned risk. Defer whole-design requirements to final review. "
                "Accept defensible assumptions. Require a concrete failure for revision.")
    if stage == "design_review":
        return lenses
    limit = min(1000, 2100 // len(run["authors"]))
    return (
        f"{lenses} Stay within your risk brief. Unless asking a peer or coordinator, return ONLY a JSON "
        f"object with these six string fields: {', '.join(NOTES)}. Include a concrete failure sequence, "
        "resolve tradeoffs and give observable outcomes. State unknowns or use '-' where inapplicable. "
        f"Keep the entire object within {limit} characters."
    )


def _record(value: object, keys: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(value, dict) or set(value) != set(keys) or any(
        not isinstance(v, str) or not v.strip() for v in value.values()
    ):
        raise ValueError("Expected non-empty design fields: " + ", ".join(keys))
    return {k: redact_text(value[k].strip()) for k in keys}


def notes(value: dict) -> str:
    """Preserve complete fields in a stable order, including decisions in the middle."""
    return "\n".join(f"{k}: {v}" for k, v in _record(value, NOTES).items())


def version(run: dict, draft: dict) -> str:
    parts = [run["id"], run["goal"], run["verified"], draft["number"], draft["delivery"], draft["answer"]]
    return "sha256:" + hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def review_body(run: dict, version_id: str, answer: str) -> str:
    evidence = []
    if run.get("quality"):
        for post in run["posts"]:
            proof = post.get("evidence")
            if (not proof or post.get("superseded") or post.get("verdict") != "pass"
                    or proof["status"] != "passed"):
                continue
            if post["stage"] == "verify" and run["verified"].get(post["sender"]) == post["version"]:
                owner = run["names"][post["sender"]]
            elif post["stage"] == "team_verify" and post["versions"] == run["verified"]:
                owner = "Combined"
            else:
                continue
            evidence.append(f"Passed ({owner}): {proof['artifact_ref']}")
    return "\n".join([f"Version: {version_id}", *evidence, "Candidate:", answer])


def review(run: dict, row: dict, response: dict) -> tuple[dict, str]:
    draft = run["posts"][row["ref"] - 1]
    if (run["phase"] != "pending" or not (run.get("design") or run.get("quality")) or draft["stage"] != "draft"
            or draft["state"] != "answered" or draft["target"] != run["coordinator"]
            or draft["versions"] != run["verified"] or row["sender"] != run["coordinator"]
            or row["body"] != review_body(run, row["version"], draft["answer"])
            or row["target"] != run["verifier"] or row["target"] == draft["target"]
            or row["number"] != len(run["posts"]) or row["ref"] != row["number"] - 1
            or row["version"] != version(run, draft) or response.get("version") != row["version"]):
        raise ValueError("Design review must cite the current candidate version.")
    blocking = response.get("blocking")
    if (not isinstance(blocking, list) or len(blocking) > 3
            or response.get("verdict") != ("revise" if blocking else "pass")):
        raise ValueError("Design verdict and blocking findings disagree.")
    findings = [_record(item, FINDING) for item in blocking]
    feedback = "\n".join(" / ".join(f"{k}: {v}" for k, v in item.items()) for item in findings)
    for field in ("advice", "questions"):
        items = response.get(field, [])
        if not isinstance(items, list) or any(not isinstance(v, str) or not v.strip() for v in items):
            raise ValueError("Expected a list of design review notes.")
        row[field] = [redact_text(v.strip()) for v in items]
    row.update(blocking=findings, verdict=response["verdict"])
    return draft, feedback
