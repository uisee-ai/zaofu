import pytest
from zf.runtime.candidate_verification_authority import _aggregate_contract_snapshot, CandidateVerificationAuthorityError


def aggregate(commands):
    return _aggregate_contract_snapshot([{'task_id': f'T{i}', 'verification_commands': [c]}
        for i, c in enumerate(commands)], workflow_run_id='run', task_id='candidate',
        contract_revision='r1', task_map_generation='g1', base_commit='base', task_ref='candidate',
        candidate_event_id='event', freeze_descriptor={}, child_authorities=[], package_identity={})


def test_same_command_keeps_all_producer_paths_and_nondeterministic_flag():
    command = {'command_id': 'c', 'command_digest': 'a'*64, 'command': 'browser', 'tier': 'e2e'}
    result = aggregate([{**command, 'producer_paths': ['trace.zip']},
                        {**command, 'producer_paths': ['video.webm'], 'deterministic': False}])
    row = result['verification_commands'][0]
    assert row['producer_paths'] == ['trace.zip', 'video.webm']
    assert row['deterministic'] is False
    assert result['verification_tiers'] == ['e2e']


def test_conflicting_command_tiers_cannot_be_silently_coalesced():
    command = {'command_id': 'c', 'command_digest': 'a'*64, 'command': 'browser'}
    with pytest.raises(CandidateVerificationAuthorityError, match='conflicting'):
        aggregate([{**command, 'tier': 'e2e'}, {**command, 'tier': 'integration'}])


def test_mixed_commands_keep_their_original_verification_tiers():
    result = aggregate([
        {'command_id': 'api', 'command_digest': 'a'*64, 'command': 'api-test',
         'tier': 'integration', 'producer_paths': ['api.json']},
        {'command_id': 'browser', 'command_digest': 'b'*64, 'command': 'browser-test',
         'tier': 'e2e', 'producer_paths': ['trace.zip', 'video.webm']},
    ])
    assert result['verification_tier'] == 'integration'  # Candidate stage identity.
    assert [(row['tier'], row['producer_paths']) for row in result['verification_commands']] == [
        ('integration', ['api.json']), ('e2e', ['trace.zip', 'video.webm']),
    ]


def test_independent_frozen_command_ids_keep_each_tier_and_its_criteria():
    from zf.runtime.verification_commands import command_digest

    literal = "python3 hello.py"
    digest = command_digest(literal)
    commands = [
        {
            "command_id": "CMD-CLI",
            "command_digest": digest,
            "command": literal,
            "tier": "runtime",
            "acceptance_ids": ["AC-CLI"],
            "producer_paths": ["runtime.json"],
        },
        {
            "command_id": "CMD-REAL-CLI",
            "command_digest": digest,
            "command": literal,
            "tier": "e2e",
            "acceptance_ids": ["AC-E2E"],
            "producer_paths": ["e2e.json"],
        },
        {
            "command_id": "CMD-TEST",
            "command_digest": "b" * 64,
            "command": "python3 -m unittest",
            "tier": "runtime",
        },
    ]

    def snapshot(records):
        return _aggregate_contract_snapshot(
            [
                {
                    "task_id": "TASK-HELLO-CLI",
                    "verification_commands": records,
                    "acceptance_criteria": [
                        {
                            "acceptance_id": ac,
                            "verification_command_ids": [c["command_id"]],
                        }
                        for c in commands
                        for ac in c.get("acceptance_ids", [])
                    ],
                }
            ],
            workflow_run_id="run",
            task_id="candidate",
            contract_revision="r1",
            task_map_generation="g1",
            base_commit="base",
            task_ref="candidate",
            candidate_event_id="event",
            freeze_descriptor={},
            child_authorities=[],
            package_identity={},
        )

    frozen = snapshot(commands)
    assert frozen == snapshot(list(reversed(commands)))
    by_id = {row["command_id"]: row for row in frozen["verification_commands"]}
    assert len(by_id) == 3
    assert by_id["candidate-cmd-" + "b" * 20]["command"] == "python3 -m unittest"
    for ac in frozen["acceptance_criteria"]:
        assert len(ac["verification_command_ids"]) == 1
        row = by_id[ac["verification_command_ids"][0]]
        assert row["acceptance_ids"] == [ac["acceptance_id"]]
        assert row["command_digest"] == digest
        assert row["producer_paths"] == [row["tier"] + ".json"]


def test_planner_and_critic_preflight_reports_ambiguous_ids_without_losing_obligations(
    tmp_path,
):
    from tests.test_plan_candidate_preflight import _task_map, _source_index
    from zf.runtime.plan_candidate_preflight import evaluate_plan_candidate_preflight

    task_map = _task_map()
    original = task_map["tasks"][0]["validation"]["commands"][0]
    task_map["tasks"][0]["validation"]["commands"].append({**original, "tier": "e2e"})
    review = evaluate_plan_candidate_preflight(
        state_dir=tmp_path / "state",
        project_root=tmp_path,
        reports=[
            {
                "report": {
                    "task_map": task_map,
                    "source_index": _source_index(),
                    "source_index_ref": "inline:source-index",
                    "plan_md": "# Plan",
                }
            }
        ],
        manifest={
            "fanout_id": "plan",
            "stage_id": "prd-plan",
            "trigger_payload": {"flow_kind": "prd"},
        },
        metadata={},
        writer_policy={"frozen_candidate_reader": True},
    )
    assert review["status"] == "failed"
    detail = next(
        row for row in review["errors"] if row["code"] == "command_id_duplicate"
    )
    assert all(
        s in detail["message"]
        for s in ("test-command", "runtime", "e2e", "distinct stable command IDs")
    )


def test_scoped_candidate_defers_post_delivery_checks_but_keeps_shared_probes():
    from zf.runtime.candidate_reader_assignments import scope_reader_contract
    from zf.runtime.task_pipeline_briefing import verification_result_template

    probe = {"command_id": "head", "command_digest": "a"*64, "command": "git rev-parse HEAD",
             "tier": "fast", "owner": "candidate_verify", "acceptance_ids": ["scope", "delivery"]}
    human = {"command_id": "dev", "command_digest": "b"*64, "command": "git rev-parse dev",
             "tier": "fast", "owner": "human", "acceptance_ids": ["delivery"]}
    snapshot = {"task_id": "audit", "verification_commands": [probe, human],
                "acceptance_criteria": [
                    {"acceptance_id": "scope", "verification_command_ids": ["head"]},
                    {"acceptance_id": "delivery", "verification_owner": "human",
                     "verification_command_ids": ["head", "dev"]}]}
    contract = _aggregate_contract_snapshot(
        [snapshot], workflow_run_id="run", task_id="candidate", contract_revision="r1",
        task_map_generation="g1", base_commit="base", task_ref="candidate",
        candidate_event_id="event", freeze_descriptor={}, child_authorities=[],
        package_identity={"plan_artifact_package_digest": "d"*64},
    )
    spec = {"candidate_reader_assignments": [{
        "role_instance": "reader", "journey_ids": [],
        "acceptance": [{"task_id": "audit", "acceptance_id": name} for name in ("scope", "delivery")],
    }]}
    scope = scope_reader_contract(contract, spec, role="reader", target="a"*40)
    template = verification_result_template(contract)
    assert [p["command"] for p in template["probe_receipts"]] == [probe["command"]]
    assert len(template["requirement_results"]) == 2
    rows = {r["verification_owner"]: r for r in template["requirement_results"]}
    assert rows["candidate_verify"]["status"] == "passed"
    assert scope["human_acceptance_ids"] == [rows["human"]["acceptance_id"]]
    assert rows["human"]["status"] == "not_applicable"
    assert rows["human"]["evidence_refs"] == rows["human"]["reproduction_commands"] == []
    assert snapshot["verification_commands"] == [probe, human]


def test_unbound_impl_self_check_stays_out_of_scoped_candidate_contract():
    from zf.runtime.candidate_reader_assignments import scope_reader_contract
    from zf.runtime.verification_commands import command_digest

    unbound_impl = {
        "command_id": "check-impl-only",
        "command_digest": command_digest("python3 -m compileall -q src/mini_calc.py"),
        "command": "python3 -m compileall -q src/mini_calc.py",
        "owner": "impl_self_check",
        "tier": "static",
        "acceptance_ids": [],
    }
    bound_impl = {
        "command_id": "check-impl-bound",
        "command_digest": command_digest("python3 -m unittest tests/test_unit.py"),
        "command": "python3 -m unittest tests/test_unit.py",
        "owner": "impl_self_check",
        "tier": "runtime",
        "acceptance_ids": ["AC-UNIT"],
    }
    bound_candidate = {
        "command_id": "check-candidate",
        "command_digest": command_digest("python3 -m unittest discover -s tests -v"),
        "command": "python3 -m unittest discover -s tests -v",
        "owner": "candidate_verify",
        "tier": "runtime",
        "acceptance_ids": ["AC-E2E"],
    }
    snapshot = {
        "task_id": "TASK-1",
        "verification_commands": [unbound_impl, bound_impl, bound_candidate],
        "acceptance_criteria": [
            {
                "acceptance_id": "AC-UNIT",
                "statement": "unit tests pass",
                "verification_command_ids": ["check-impl-bound"],
            },
            {
                "acceptance_id": "AC-E2E",
                "statement": "full suite passes",
                "verification_command_ids": ["check-candidate"],
            },
        ],
    }
    aggregate = _aggregate_contract_snapshot(
        [snapshot],
        workflow_run_id="run",
        task_id="candidate",
        contract_revision="r1",
        task_map_generation="g1",
        base_commit="base",
        task_ref="candidate",
        candidate_event_id="evt-freeze",
        freeze_descriptor={},
        child_authorities=[],
        package_identity={"plan_artifact_package_digest": "d" * 64},
    )
    commands = [row["command"] for row in aggregate["verification_commands"]]
    assert "python3 -m compileall -q src/mini_calc.py" not in commands
    assert sorted(commands) == [
        "python3 -m unittest discover -s tests -v",
        "python3 -m unittest tests/test_unit.py",
    ]

    spec = {
        "candidate_reader_assignments": [
            {
                "role_instance": "verify-lane-0",
                "acceptance": [
                    {"task_id": "TASK-1", "acceptance_id": "AC-UNIT"},
                    {"task_id": "TASK-1", "acceptance_id": "AC-E2E"},
                ],
                "journey_ids": ["j1"],
            }
        ]
    }
    scope = scope_reader_contract(aggregate, spec, role="verify-lane-0", target="a" * 40)
    assert scope["role_instance"] == "verify-lane-0"

    # Unbound candidate_verify commands must still fail closed.
    bad = _aggregate_contract_snapshot(
        [{**snapshot, "verification_commands": [bound_impl, bound_candidate, {
            **unbound_impl, "owner": "candidate_verify",
        }]}],
        workflow_run_id="run",
        task_id="candidate",
        contract_revision="r1",
        task_map_generation="g1",
        base_commit="base",
        task_ref="candidate",
        candidate_event_id="evt-freeze",
        freeze_descriptor={},
        child_authorities=[],
        package_identity={"plan_artifact_package_digest": "d" * 64},
    )
    with pytest.raises(ValueError, match="scoped Candidate commands require an explicit AC binding"):
        scope_reader_contract(bad, spec, role="verify-lane-0", target="a" * 40)
