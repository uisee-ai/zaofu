"""Versioned boundary evidence and operator decisions for Swarm reviews."""

from __future__ import annotations

from zf.core.security.redaction import redact_text

SCOPE = (
    " Only the goal confirms business rules. Never invent timing, frequency, retries or other "
    "policy. Omit optional extras or label them open questions. If a required choice is missing, "
    "ask @coordinator; the coordinator must block for the operator."
)
DECISION = (
    ' Include a required JSON field "clarify":""; put one question there ONLY if the operator '
    'must choose a missing rule to deliver the goal. Max 500 characters. Revise invented policy. '
    'A brief or candidate cannot confirm new business rules.'
)
PROBE = (
    ' Add "probes":[{"input":"specific edge","expected":"contract or unspecified",'
    '"observed":"reasoned outcome or cited result","status":"match|mismatch|unspecified"}]. '
    'All four fields must be nonempty strings of at most 500 characters each. '
    'Describe an empty value, e.g. "input":"empty string (length 0)". '
    'Give 1-3 independent probes beyond supplied examples. Try negative indices, empty input, '
    'exact thresholds or off-by-one where relevant. Use one literal status. Revise a mismatch. '
    'Mark undefined behavior unspecified, never impose a rule. Distinguish inference from execution.'
)
DRAFT = (
    "Give the full deliverable in the requested format from the current evidence. Preserve examples "
    "and test limits. Cite test receipts only by supplied artifact references. No process recap, "
    "invented business rules or unsupported execution claims."
)
REVIEW = (
    "Check the whole deliverable against the goal. Reject invented rules, conflicting examples or "
    "unsupported claims. No tools. Only JSON with version (copy Version), verdict (pass or revise), "
    "evidence (string), blocking (empty for pass; for revise 1-3 objects with string fields trigger, "
    "steps, failure, fix, expected; 800 characters total), questions (array of optional questions)."
)


def rule(run: dict, stage: str, base: str) -> str:
    if stage == "draft":
        if run.get("quality"):
            base = (base + " Omit unrequested policy. Only the goal confirms business rules."
                    if run.get("design") else DRAFT + " Address any listed blockers.")
        return (base + " Omit final review status, including pending or approved. The board records "
                "it after review. Distinguish independent QA findings from failed combined tests. "
                "Never describe a first successful combination as a retest.")
    if not run.get("quality"):
        return base
    if stage in ("verify", "team_verify"):
        return base + PROBE + DECISION
    if stage == "design_review":
        return (base if run.get("design") else REVIEW) + DECISION
    if stage in ("plan", "coordinate"):
        return base + " Do not invent policy. Escalate missing required business choices to the operator."
    if stage in ("work", "integrate", "revise"):
        return base + SCOPE
    return base


def ask(run: dict, row: dict, question: str) -> None:
    """Bind a human decision to the exact review or coordinator response."""
    run["clarification"] = dict(number=row["number"], version=row.get("version") or row["delivery"],
                                question=question)
    row["decision"] = "clarify"


def inspect(run: dict, row: dict, response: dict) -> str:
    """Return a blocking question, keeping optional unknowns separate from failures."""
    if not run.get("quality"):
        return ""
    question = response.get("clarify")
    if not isinstance(question, str) or len(question) > 500:
        raise ValueError("QA must include clarify as an empty string or an operator question.")
    if row["stage"] != "design_review":
        probes = response.get("probes")
        if not isinstance(probes, list) or not 1 <= len(probes) <= 3:
            raise ValueError("QA must supply one to three boundary probes.")
        keys = ("input", "expected", "observed", "status")
        for item in probes:
            if (not isinstance(item, dict) or set(item) != set(keys)
                    or item["status"] not in ("match", "mismatch", "unspecified")
                    or any(not isinstance(v, str) or not v.strip() or len(v) > 500 for v in item.values())):
                raise ValueError("Each probe requires input, expected, observed and a valid status.")
        row["probes"] = [{k: redact_text(p[k].strip()) for k in keys} for p in probes]
    return redact_text(question.strip())


def final_review(run: dict) -> dict:
    """Keep the final decision distinct from the coordinator's immutable draft."""
    from zf.runtime.swarm_design import version

    if run["phase"] != "reviewed" or len(run["posts"]) < 2:
        return {}
    draft, review = run["posts"][-2:]
    if (review["stage"] != "design_review" or draft["stage"] != "draft"
            or any(p.get("superseded") or p["state"] != "answered" for p in (draft, review))
            or review["ref"] != draft["number"] or review.get("verdict") != "pass"
            or review["target"] != run["verifier"] or draft["answer"] != run["summary"]
            or draft["versions"] != run["verified"] or review["version"] != version(run, draft)):
        return {}
    return dict(draft=draft["number"], review=review["number"], verdict=review["verdict"],
                reviewer=review["target"], version=review["version"], versions=dict(draft["versions"]))


def review_history(run: dict) -> list[dict]:
    """Project check results separately from the QA decisions on the same versions."""
    rows = []
    checks: dict[str, int] = {}
    for post in run["posts"]:
        stage, number = post["stage"], post["number"]
        if stage == "revise":
            rows.append(dict(stage=stage, number=number, review=post["ref"], owner=post["target"],
                             found_at=run["posts"][post["ref"] - 1]["stage"],
                             superseded=bool(post.get("superseded")),
                             state=post["state"], version=post.get("delivery", "")))
            continue
        if stage not in {"verify", "team_verify", "design_review"}:
            continue
        proof = post.get("evidence") or {}
        check = post.get("check") or {}
        row = dict(stage=stage, number=number, version=post.get("version", ""), reviewer=post["target"],
                   state=post["state"], verdict=post.get("verdict", "") if post["state"] == "answered" else "",
                   owner=post.get("owner") or (post["sender"] if stage == "verify" else ""),
                   superseded=bool(post.get("superseded")))
        if proof.get("artifact_ref") and proof.get("digest"):
            row.update(check_id=proof.get("id"), check_status=proof.get("status"), tree=check.get("tree"),
                       artifact_ref=proof["artifact_ref"], digest=proof["digest"])
            if stage == "team_verify" and proof.get("previous_failure_id") in checks:
                row["retest_of"] = checks[proof["previous_failure_id"]]
            if stage == "team_verify" and proof.get("status") == "failed" and proof.get("id"):
                checks[proof["id"]] = number
        rows.append(row)
    return rows
