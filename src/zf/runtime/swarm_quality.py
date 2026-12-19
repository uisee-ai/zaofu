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
    if not run.get("quality"):
        return base
    if stage in ("verify", "team_verify"):
        return base + PROBE + DECISION
    if stage == "design_review":
        return (base if run.get("design") else REVIEW) + DECISION
    if stage == "draft":
        if not run.get("design"):
            return DRAFT + " Address any listed blockers."
        return base + " Omit unrequested policy. Only the goal confirms business rules."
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
