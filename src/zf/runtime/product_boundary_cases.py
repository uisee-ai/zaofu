"""Bind Plan-owned counterexamples to task criteria and the current Reader's measurements."""

from __future__ import annotations

import re
from collections.abc import Mapping

from zf.core.security.redaction import redact_text
from zf.runtime.product_milestone_assertions import assertion_bindings


def _check(condition, message):
    if not condition:
        raise ValueError(f"Independent product boundary_cases require {message}")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def validate_boundary_plan(policy: dict, task_map: Mapping) -> None:
    """Check task-qualified coverage without interpreting business-specific inputs or outputs."""
    from zf.runtime.candidate_reader_assignments import plan_acceptance_criteria

    _, rows = plan_acceptance_criteria(task_map)
    criteria = {(r["source_task_id"], r["source_acceptance_id"]): r for r in rows}
    _check(criteria and len(criteria) == len(rows), "unique Task Map acceptance IDs")
    cases = policy.get("boundary_cases")
    _check(isinstance(cases, list) and cases, "a nonempty list of probes")
    ids = set()
    covered = set()
    for case in cases:
        _check(isinstance(case, dict) and set(case) == {"case_id", "input", "expected", "acceptance_refs"},
               "case_id, input, expected and acceptance_refs for each probe")
        key = case["case_id"]
        _check(_text(key) and re.fullmatch(r"[\w.-]{1,64}", key) and key not in ids,
               "unique short case IDs containing letters, digits, dots, underscores or hyphens")
        ids.add(key)
        _check(_text(case["input"]) and _text(case["expected"])
               and len(case["expected"].splitlines()) == 1, f"input and single-line expected strings for {key}")
        line = f"[{key}] {case['expected']}"
        _check(len(line) <= 1024 and redact_text(line, product_observations=True) == line,
               f"a publishable work-record observation for {key}")
        covered.update(assertion_bindings(case, (), criteria))
    missing = {key for key, row in criteria.items() if row["mandatory"]} - covered
    _check(not missing, f"coverage of mandatory task criteria: {sorted(missing)}")


def validate_boundary_results(policy: dict, checks: dict, actions: list) -> None:
    """A pass needs the exact set of cases, their planned outputs and labelled action evidence."""
    if "boundary_cases" not in policy:
        _check("boundary_results" not in checks, "a Plan for reported probes")
        return  # Existing admitted packages predate mandatory boundary probes.
    expected = {row["case_id"]: row["expected"] for row in policy["boundary_cases"]}
    rows = checks.get("boundary_results")
    _check(isinstance(rows, list) and len(rows) == len(expected) and expected,
           "one boundary_results observation per planned case")
    for row in rows:
        _check(isinstance(row, dict) and set(row) == {"case_id", "actual"}
               and _text(row["case_id"]) and row["case_id"] in expected, "each planned case exactly once")
        key = row["case_id"]
        _check(row["actual"] == expected.pop(key), f"the planned result for {key}")
        # Labels are standalone tokens. A selector such as a[download] is part of the action.
        label = re.compile(rf"(?<!\S)\[{re.escape(key)}\](?!\S)")
        observations = [line[match.end():] for action in actions if isinstance(action, str)
                        for line in action.splitlines() for match in label.finditer(line)]
        _check(observations == [" " + row["actual"]],
               f"one completed_actions line ending in a standalone [{key}] <actual>")
