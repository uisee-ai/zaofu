"""Planner-owned product milestones and continuity of mandatory journeys across approved Plans."""

import re
from collections.abc import Mapping

from zf.core.workflow.run_program_schema import digest
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def _names(raw, field):
    if (
        not isinstance(raw, list)
        or not raw
        or not all(isinstance(s, str) and s and s == s.strip() for s in raw)
        or len(set(raw)) != len(raw)
    ):
        raise ValueError(f"Product milestone {field} requires distinct nonempty IDs")
    return set(raw)


def milestones(spec):
    if "product_milestones" not in spec:
        return {}
    rows = spec["product_milestones"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ValueError("Declare between 1 and 32 product milestones")
    journeys = {j["journey_id"]: j for j in spec["user_journeys"]}
    result, covered = {}, set()
    fields = {"milestone_id", "task_ids", "journey_ids", "interfaces"}
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            raise ValueError(f"product_milestones[{index}] must be an object")
        if row.keys() != fields:
            missing = sorted(fields - row.keys())
            unexpected = sorted(str(key) for key in row.keys() - fields)
            raise ValueError(
                f"product_milestones[{index}] field mismatch: missing={missing}, "
                f"unexpected={unexpected}. Assign Readers in candidate_reader_assignments."
            )
        name = row["milestone_id"]
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", name)
            or name in result
        ):
            raise ValueError("Invalid or duplicate product milestone ID")
        ids = _names(row["journey_ids"], "journey_ids")
        _names(row["task_ids"], "task_ids")
        if ids & covered or not ids <= journeys.keys():
            raise ValueError("Assign each declared user journey to a single milestone")
        interfaces = row["interfaces"]
        if not isinstance(interfaces, dict) or any(
            not isinstance(k, str)
            or not k.strip()
            or not isinstance(v, str)
            or not re.fullmatch(r"[0-9a-f]{64}", v)
            for k, v in interfaces.items()
        ):
            raise ValueError(
                "Each declared interface requires the SHA-256 of a formal Plan port"
            )
        result[name] = dict(row)
        covered.update(ids)
    assigned = {
        i
        for slot in spec.get("candidate_reader_assignments", [])
        for i in slot.get("journey_ids", [])
    }
    if covered - assigned:
        raise ValueError(
            "Each milestone journey requires a Plan-assigned independent Reader"
        )
    final_only = {i for i, j in journeys.items() if j.get("verification_owner") == "candidate_verify"}
    if final_only & covered:
        raise ValueError(f"Final-only journeys {sorted(final_only & covered)} must stay outside product_milestones; "
                         "keep them in candidate_reader_assignments for the assembled candidate")
    mandatory = {i for i, j in journeys.items() if j.get("mandatory", True)}
    if mandatory - final_only - covered:
        raise ValueError("Product milestones omit mandatory journeys; assign a stage journey to a milestone or "
                         "mark an assembled journey verification_owner=candidate_verify")
    if (mandatory & final_only) - assigned:
        raise ValueError("Each mandatory final-only journey needs a final Candidate Reader")
    return result


def contract_from_package(state, package):
    if not package:
        return {}
    ports = [*package.get("produced", []), *package.get("inherited", [])]
    port = next(
        (p for p in ports if p["logical_name"] == "product_acceptance_spec"), None
    )
    return hydrate_sidecar_ref(state, port).payload if port else {}


def check_plan_continuity(state, spec, *, prior_package, ports, task_ids, run_id):
    previous = contract_from_package(state, prior_package)
    before, after = milestones(previous), milestones(spec)
    if not (before or after):
        return
    if previous and previous.get("workflow_run_id") != run_id:
        raise ValueError("Milestones cannot inherit a different Run's Plan")
    if set(before) - set(after):
        raise ValueError(
            "A successor Plan omits a previously approved product milestone"
        )
    previous_tasks = {t for row in before.values() for t in row["task_ids"]}
    for name, row in after.items():
        if set(row["task_ids"]) - set(task_ids) - previous_tasks:
            raise ValueError(
                f"Milestone {name} references a Task outside the approved Plan"
            )
        for key, sha in row["interfaces"].items():
            if (
                key == "product_acceptance_spec"
                or (ports.get(key) or {}).get("sha256") != sha
            ):
                raise ValueError(
                    f"Milestone {name} has no bound interface Plan port {key}"
                )
    prior_journeys = {
        j["journey_id"]: j
        for j in previous.get("user_journeys", [])
        if j.get("mandatory", True)
    }
    current = {
        j["journey_id"]: j for j in spec["user_journeys"] if j.get("mandatory", True)
    }
    if set(prior_journeys) - set(current):
        raise ValueError(
            "A successor Plan omits or downgrades a mandatory product journey"
        )
    from zf.runtime.plan_requirement_amendment import current_owner_amendment

    amendment = None
    for identity, old in prior_journeys.items():
        new = current[identity]
        old_assertions = {
            a["assertion_id"]: a for a in old["assertions"] if a.get("mandatory", True)
        }
        new_assertions = {
            a["assertion_id"]: a for a in new["assertions"] if a.get("mandatory", True)
        }
        if old.get("verification_owner", "task_verify") != new.get("verification_owner", "task_verify"):
            raise ValueError("A successor Plan must preserve the mandatory journey's verification owner")
        if old["verification_tier"] != new["verification_tier"]:
            raise ValueError(
                "A successor Plan must preserve the mandatory journey's verification tier"
            )
        for assertion_id, prior in old_assertions.items():
            update = new_assertions.get(assertion_id)
            if update == prior:
                continue
            if not update or {k: v for k, v in update.items() if k != "statement"} != {
                k: v for k, v in prior.items() if k != "statement"
            }:
                raise ValueError(
                    "A successor Plan dropped or changed a mandatory assertion"
                )
            if amendment is None:
                amendment = current_owner_amendment(state, run_id)
            changes = (amendment.get("contract_changes") or {}).get("requirement", [])
            if not any(
                p.get("path", "").startswith("/acceptance/")
                and (p.get("before"), p.get("after"))
                == (prior["statement"], update["statement"])
                for p in changes
            ):
                raise ValueError(
                    "A changed mandatory assertion requires its exact owner-approved acceptance amendment"
                )
    for name, row in before.items():
        if not set(row["journey_ids"]) <= set(after[name]["journey_ids"]):
            raise ValueError("A successor Plan lost an inherited milestone journey")


def acceptance_signature(spec, row):
    ids = set(row["journey_ids"])
    return digest(
        {
            "journeys": sorted(
                (j for j in spec["user_journeys"] if j["journey_id"] in ids),
                key=lambda j: j["journey_id"],
            ),
            "interfaces": row["interfaces"],
            "task_ids": sorted(row["task_ids"]),
        }
    )


def verify_signed_journeys(report, spec):
    """A mandatory milestone cannot close on a historical receipt or a silently waived assertion."""
    if not spec.get("product_milestones") or report.get("verdict") != "passed":
        return
    expected = {
        j["journey_id"]: j for j in spec["user_journeys"] if j.get("mandatory", True)
    }
    for row in report.get("journey_results", []):
        if row.get("journey_id") not in expected:
            continue
        if row.get("status") != "passed":
            raise ValueError(
                "A mandatory milestone journey still needs passing evidence on the final target"
            )
        required = {
            a["assertion_id"]
            for a in expected[row["journey_id"]]["assertions"]
            if a.get("mandatory", True)
        }
        passed = {
            a.get("assertion_id")
            for a in row.get("assertion_results", [])
            if a.get("status") == "passed"
        }
        if required - passed:
            raise ValueError(
                "The final milestone target lacks a passing mandatory assertion"
            )
