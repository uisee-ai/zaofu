from __future__ import annotations

import pytest

from zf.core.events import ZfEvent
from zf.runtime.goal_claim_set import (
    GoalClaimSetError,
    build_goal_claim_set,
    canonical_task_map_generation,
    hydrate_pinned_goal_claim_set,
    mandatory_claim_continuity,
    pin_goal_claim_set_from_task_map,
)


def test_mandatory_claim_continuity_rejects_loss_and_accepts_additions() -> None:
    previous = {"claims": [
        {"goal_claim_id": "CLAIM-A", "text": "Keep A", "mandatory": True},
    ]}

    rejected = mandatory_claim_continuity(previous, {"claims": []})
    preserved = mandatory_claim_continuity(previous, {"claims": [
        {"goal_claim_id": "CLAIM-A", "text": "Keep A", "mandatory": True},
        {"goal_claim_id": "CLAIM-B", "text": "Add B", "mandatory": True},
    ]})

    assert rejected["status"] == "rejected"
    assert rejected["findings"][0]["code"] == "mandatory_claim_removed"
    assert preserved["status"] == "passed"


def test_mandatory_claim_continuity_requires_active_explicit_waiver() -> None:
    previous = {"claims": [
        {"goal_claim_id": "CLAIM-A", "text": "Keep A", "mandatory": True},
    ]}
    current = {"claims": []}

    stale = mandatory_claim_continuity(
        previous,
        current,
        claim_waivers={"CLAIM-A": "waiver:claim-a"},
        active_waiver_refs=[],
    )
    active = mandatory_claim_continuity(
        previous,
        current,
        claim_waivers={"CLAIM-A": "waiver:claim-a"},
        active_waiver_refs=["waiver:claim-a"],
    )

    assert stale["status"] == "rejected"
    assert active["status"] == "passed"
    assert active["waived"][0]["goal_claim_id"] == "CLAIM-A"


def test_canonical_task_map_generation_preserves_explicit_and_normalizes_legacy() -> None:
    assert canonical_task_map_generation(
        task_map_generation="generation-1",
        task_map_digest="ignored",
    ) == "generation-1"
    from_digest = canonical_task_map_generation(task_map_digest="digest-1")
    from_ref = canonical_task_map_generation(task_map_ref="artifacts/task-map.json")
    assert len(from_digest) == 64
    assert len(from_ref) == 64
    assert from_digest != from_ref


def test_goal_claim_set_is_stable_for_task_acceptance_fallback() -> None:
    task_map = {
        "tasks": [{
            "task_id": "TASK-1",
            "acceptance_criteria": [
                "AC-LOGIN: expired sessions return 401",
                "fresh sessions remain valid",
            ],
        }],
    }
    first = build_goal_claim_set(
        task_map,
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )
    replay = build_goal_claim_set(
        task_map,
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )

    assert first == replay
    assert first["claim_set_digest"]
    assert [item["goal_claim_id"] for item in first["claims"]] == [
        "AC-LOGIN",
        first["claims"][1]["goal_claim_id"],
    ]
    assert first["claims"][1]["goal_claim_id"].startswith("TASK-1-AC2-")


def test_explicit_goal_claims_take_precedence_over_task_fallback() -> None:
    claim_set = build_goal_claim_set(
        {
            "goal_claims": [{
                "id": "GOAL-PROVIDER",
                "text": "provider call succeeds",
                "mandatory": False,
            }],
            "tasks": [{
                "task_id": "TASK-IGNORED",
                "acceptance_criteria": ["must not become a top-level claim"],
            }],
        },
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )

    assert claim_set["source"] == "task_map.goal_claims"
    assert claim_set["claims"] == [{
        "goal_claim_id": "GOAL-PROVIDER",
        "text": "provider call succeeds",
        "mandatory": False,
        "source_ref": "",
    }]


def test_explicit_goal_claims_accept_planner_statement_field() -> None:
    claim_set = build_goal_claim_set(
        {
            "goal_claims": [{
                "goal_claim_id": "GOAL-FORMATTER",
                "statement": "Product callers can import the formatter.",
                "mandatory": True,
            }],
            "tasks": [{
                "task_id": "TASK-FORMATTER",
                "goal_claim_ids": ["GOAL-FORMATTER"],
                "acceptance_criteria": [{
                    "acceptance_id": "AC-FORMATTER",
                    "text": "fallback must not replace the explicit claim",
                }],
            }],
        },
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )

    assert claim_set["source"] == "task_map.goal_claims"
    assert claim_set["claims"] == [{
        "goal_claim_id": "GOAL-FORMATTER",
        "text": "Product callers can import the formatter.",
        "mandatory": True,
        "source_ref": "",
    }]


def test_duplicate_explicit_goal_claim_ids_fail_closed() -> None:
    with pytest.raises(GoalClaimSetError, match="duplicate goal claim id"):
        build_goal_claim_set(
            {
                "goal_claims": [
                    {"id": "GOAL-DUP", "text": "first"},
                    {"id": "GOAL-DUP", "text": "second"},
                ],
            },
            workflow_run_id="run-1",
            goal_id="GOAL-1",
            task_map_generation="generation-1",
        )


def test_pin_goal_claim_set_keeps_confirmed_objective_acceptance(
    tmp_path,
) -> None:
    task_map = tmp_path / "artifacts" / "task-map.json"
    objective = tmp_path / "artifacts" / "requirements.json"
    task_map.parent.mkdir(parents=True)
    task_map.write_text(
        '{"tasks":[{"task_id":"TASK-1","acceptance_criteria":["unit tests pass"]}]}',
        encoding="utf-8",
    )
    objective.write_text(
        '{"acceptance":["browser E2E passes","workflow reaches delivery"]}',
        encoding="utf-8",
    )

    claim_set, _ = pin_goal_claim_set_from_task_map(
        state_dir=tmp_path / ".zf",
        project_root=tmp_path,
        task_map_ref="artifacts/task-map.json",
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
        objective_ref="artifacts/requirements.json",
    )

    assert claim_set["source"] == (
        "objective.acceptance+task_map.acceptance_criteria_fallback"
    )
    assert [claim["text"] for claim in claim_set["claims"]] == [
        "browser E2E passes",
        "workflow reaches delivery",
        "unit tests pass",
    ]


def test_hydrate_pinned_goal_claim_set_preserves_immutable_body(tmp_path) -> None:
    task_map = tmp_path / "artifacts" / "task-map.json"
    task_map.parent.mkdir(parents=True)
    task_map.write_text(
        '{"tasks":[{"task_id":"TASK-1","acceptance_criteria":'
        '["AC-PINNED: pinned acceptance"]}]}',
        encoding="utf-8",
    )
    claim_set, descriptor = pin_goal_claim_set_from_task_map(
        state_dir=tmp_path / ".zf",
        project_root=tmp_path,
        task_map_ref="artifacts/task-map.json",
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )
    event = ZfEvent(
        type="goal.claim_set.pinned",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": "generation-1",
            "goal_claim_set_ref": descriptor["ref"],
            "goal_claim_set_digest": descriptor["sha256"],
        },
    )

    hydrated = hydrate_pinned_goal_claim_set(
        state_dir=tmp_path / ".zf",
        events=[event],
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation="generation-1",
    )

    assert hydrated == claim_set
    assert all(claim["mandatory"] for claim in claim_set["claims"])


def test_hydrate_pinned_goal_claim_set_accepts_equivalent_generation_encodings(
    tmp_path,
) -> None:
    generation = "536e8b2e05d5acd499e79694e96973276da40d031bf62632b3d7395e360a1760"
    shortened = f"task-map-{generation[:20]}"
    task_map = tmp_path / "artifacts" / "task-map.json"
    task_map.parent.mkdir(parents=True)
    task_map.write_text(
        '{"tasks":[{"task_id":"TASK-1","acceptance_criteria":'
        '["AC-PINNED: pinned acceptance"]}]}',
        encoding="utf-8",
    )
    claim_set, descriptor = pin_goal_claim_set_from_task_map(
        state_dir=tmp_path / ".zf",
        project_root=tmp_path,
        task_map_ref="artifacts/task-map.json",
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation=generation,
    )
    event = ZfEvent(
        type="goal.claim_set.pinned",
        payload={
            "workflow_run_id": "run-1",
            "goal_id": "GOAL-1",
            "task_map_generation": shortened,
            "goal_claim_set_ref": descriptor["ref"],
            "goal_claim_set_digest": descriptor["sha256"],
        },
    )

    hydrated = hydrate_pinned_goal_claim_set(
        state_dir=tmp_path / ".zf",
        events=[event],
        workflow_run_id="run-1",
        goal_id="GOAL-1",
        task_map_generation=shortened,
    )

    assert hydrated == claim_set


def test_exact_unnumbered_objectives_use_unique_plan_criterion_ids():
    criteria = [{"id": f"AC-0{i}", "statement": text} for i, text in
                enumerate(("deadline", "tests", "owner review"), 1)]
    def claims(acceptance, **extra):
        return build_goal_claim_set(
            {"tasks": [{"task_id": "T1", "acceptance_criteria": criteria}]},
            workflow_run_id="R", goal_id="G", task_map_generation="g",
            objective_ref="requirements.json", objective={"acceptance": acceptance, **extra},
        )["claims"]
    rows = claims(["deadline", {"text": "tests"}, "owner review"])
    assert [row["goal_claim_id"] for row in rows] == ["AC-01", "AC-02", "AC-03"]
    assert all(row["mandatory"] and row["source_ref"] == "requirements.json" for row in rows)
    assert len(claims(["OTHER: deadline"])) == 4
    assert len(claims(["deadline"], acceptance_claim_ids=["PIN-1"])) == 4
    assert len(claims(["owner review!"])) == 4
    assert len(claims(["owner review", "owner review"])) == 5
    criteria.append({"id": "AC-04", "statement": "owner review"})
    assert len(claims(["owner review"])) == 5


@pytest.mark.parametrize("variant", [
    "inherited", "override", "pinned", "changed", "unconfirmed", "digest", "binding", "explicit",
])
def test_pin_restated_criteria_requires_confirmed_task_identity(tmp_path, variant):
    import json

    from zf.runtime.workflow_request_acceptance import task_workflow_input_contract_digest

    root = tmp_path / "artifacts"
    root.mkdir()
    contract = {
        "schema_version": "task-workflow-input-contract.v1",
        "task_id": "TASK-1", "task_contract_digest": "task-digest",
        "acceptance_criteria": [
            {"id": "AC-01", "text": "Wait for human signoff", "verification_owner": "human"},
            "AC-02 Verify the exported CSV",
        ],
    }
    digest = task_workflow_input_contract_digest(contract)
    binding = {
        "schema_version": "task-workflow-input-binding.v1",
        "task_id": "TASK-2" if variant == "binding" else "TASK-1",
        "task_contract_digest": "task-digest", "task_input_contract_digest": digest,
        "override_fields": ["acceptance"] if variant == "override" else [],
        "inherited_fields": ["acceptance"],
    }
    spec = {
        "schema_version": "requirement-spec.v1", "confirmed": variant != "unconfirmed",
        "task_input_binding": binding, "task_input_contract_ref": "artifacts/task-input-contract.json",
        "task_input_contract_digest": digest if variant != "digest" else "stale",
        "acceptance": ["Wait for human signoff", "AC-02 Verify the exported CSV"],
    }
    if variant == "changed":
        spec["acceptance"][0] = "Revised after intake"
    if variant == "pinned":
        spec["acceptance_claim_ids"] = ["OLD-1", "OLD-2"]
    plan = {"tasks": [{"task_id": "TASK-1", "acceptance_criteria": [
        {"id": "AC-01", "statement": "Display the signoff form"},
        {"id": "AC-02", "statement": "Test the CSV headers"},
        {"id": "AC-03", "statement": "Preserve sort order"},
    ]}]}
    if variant == "explicit":
        plan["goal_claims"] = [{"id": "AC-01", "text": "Different top-level obligation"}]
    for name, doc in [("task-input-contract", contract), ("requirements", spec), ("task-map", plan)]:
        (root / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
    result, _ = pin_goal_claim_set_from_task_map(
        state_dir=tmp_path / "state", project_root=tmp_path, task_map_ref="artifacts/task-map.json",
        workflow_run_id="run-1", goal_id="GOAL-1", task_map_generation="generation-1",
        objective_ref="artifacts/requirements.json",
    )
    claims = {c["goal_claim_id"]: c["text"] for c in result["claims"]}
    if variant == "inherited":
        assert claims == {
            "AC-01": "Wait for human signoff",
            "AC-02": "AC-02 Verify the exported CSV",
            "AC-03": "Preserve sort order",
        }
    elif variant == "explicit":
        assert len(claims) == 3 and claims["AC-01"] == "Different top-level obligation"
    else:
        assert len(claims) == 5
        if variant == "pinned":
            assert claims["OLD-1"] == "Wait for human signoff"
