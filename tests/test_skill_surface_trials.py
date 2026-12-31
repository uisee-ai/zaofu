import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
TRIAL = runpy.run_path(str(ROOT / "scripts/eval-skill-surface-loading.py"))
SUITE = json.loads(TRIAL["SUITE"].read_text())


def test_templates_preserve_authoritative_inputs_and_expose_only_intended_methods(tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_CLI_CMD", "zf")
    templates = TRIAL["make_trials"](SimpleNamespace(output=tmp_path), SUITE)
    for case in SUITE["cases"]:
        for arm in TRIAL["ARMS"][case["surface"]]:
            path = tmp_path / "templates" / case["id"] / arm
            prompt = (path / "prompt.txt").read_text()
            assert case["ask"] in prompt
            assert all(body in prompt for body in case["sources"].values())
            assert templates[f"{case['id']}/{arm}"]["prompt_bytes"] == len(prompt.encode())
            native = path / "project/.agents/skills"
            if case["surface"] == "kanban":
                assert (native / TRIAL["DOC"] / "SKILL.md").exists() == (arm == "candidate")
                assert (TRIAL["document_method_context"]() in prompt) == (arm == "current")
            if case["surface"] == "impl":
                assert (native / TRIAL["ROLE"] / "SKILL.md").is_file()
                enabled = arm == "current" or (arm == "candidate" and bool(case.get("requested_skill")))
                assert (native / TRIAL["SIMPLIFY"] / "SKILL.md").exists() == enabled
            if case["surface"] == "channel":
                assert not native.exists()
                assert "Do not call tools." in prompt
                same = templates[f"{case['id']}/current"] == templates[f"{case['id']}/candidate"]
                assert same == (case["stage"] not in TRIAL["OMIT"])


@pytest.mark.parametrize("case_id,arm,target_read,role_read,commands,passed", [
    ("prd-invite", "candidate", False, None, 0, False),
    ("prd-invite", "current", False, None, 0, True),
    ("audit-parser", "candidate", False, True, 1, False),
    ("build-filter", "current", False, False, 0, False),
    ("dedup-expiry", "candidate", None, None, 1, False),
    ("cross-browser", "candidate", None, None, 0, True),
])
def test_obligations_apply_even_with_a_correct_decision(case_id, arm, target_read, role_read, commands, passed):
    case = next(c for c in SUITE["cases"] if c["id"] == case_id)
    row = dict(answer=case["expected"], complete=True, arm=arm, role_read=role_read,
               target_read=target_read, commands=commands)
    assert TRIAL["quality"](row, case)["passed"] is passed
    row["answer"] = {"decision": case["expected"]["decision"], "refs": ["old-version"]}
    assert not TRIAL["quality"](row, case)["passed"]
    row["answer"] = None
    assert not TRIAL["quality"](row, case)["passed"]


def test_protocol_requires_current_ledger_and_exact_source_coverage(tmp_path):
    protocol = runpy.run_path(str(ROOT / "scripts/eval-channel-skill-protocol.py"))
    member = {"member_id": "synthesizer", "channel_role": "synthesizer",
              "role_context_ref": "channel_roles/synthesizer.md"}
    for name in ("owner-window", "no-browser-trace"):
        case = protocol["CASES"][name]
        channel, pack = protocol["fixture"](tmp_path / name, case, member, [])
        channel["context_packs"] = [pack]
        request = {"context_pack_id": pack["context_pack_id"]}
        if case["stage"] == "cross_review":
            field, valid, wrong = "consumed_message_digests", pack["semantic_source_required_digests"], []
            body = {"outcome": "unresolved", "summary": "Only a reducer check is available."}
        else:
            field, valid, wrong = "ledger_digest", pack["question_ledger_digest"], "stale"
            body = {"groups": [{"canonical_question_id": "q2", "merge_question_ids": ["q1"]}]}
        for value, accepted in ((valid, True), (wrong, False)):
            envelope = {"channel_" + case["stage"]: {**body, field: value}}
            answer = "User-facing reply\n" + protocol["CHANNEL_CONTRACT_MARKER"] + "\n" + json.dumps(envelope)
            assert (protocol["grade"](answer, case, channel, request) == "pass") is accepted


def test_replay_rejects_an_observation_that_disagrees_with_the_trace(tmp_path):
    case = SUITE["cases"][0]
    suite_path = tmp_path / "suite.json"
    TRIAL["save"](suite_path, {**SUITE, "replicates": 1, "cases": [case]})
    key = case["id"] + "/current"
    template = tmp_path / "templates" / key
    template.mkdir(parents=True)
    (template / "prompt.txt").write_text("frozen")
    treatment = {"prompt_sha256": TRIAL["sha"](b"frozen"), "prompt_bytes": 6, "project_digest": "input"}
    TRIAL["save"](tmp_path / "registry.json", {"suite_sha256": TRIAL["sha"](suite_path.read_bytes()),
                                              "templates": {key: treatment}})
    run = tmp_path / "runs" / (case["id"] + "-1-current")
    run.mkdir(parents=True)
    trace = run / "trace.jsonl"
    trace.write_text('{"type":"turn.completed","usage":{"input_tokens":42}}\n')
    TRIAL["save"](run / "result.json", {"before_digest": "input", "trace_sha256": TRIAL["sha"](trace.read_bytes()),
                                       "returncode": 0, "changed_paths": [], "timed_out": False, "seconds": 1})
    TRIAL["save"](run / "observation.json", {"answer": case["expected"]})
    with pytest.raises(ValueError, match="observation differs from provider evidence"):
        TRIAL["summarize"](tmp_path)


@pytest.mark.parametrize("policy", ["phase-v1", "phase-v2"])
def test_channel_protocol_prepares_both_versions_without_provider(tmp_path, monkeypatch, policy):
    import sys

    study = runpy.run_path(str(ROOT / "scripts/eval-channel-skill-protocol.py"))
    output = tmp_path / "offline"
    monkeypatch.setattr(sys, "argv", ["study", "--output", str(output), "--candidate-policy", policy,
                                     "--prepare-only", "--jobs", "1"])
    study["main"]()
    rows = json.loads((output / "inputs.json").read_text())
    assert not (output / "report.json").exists()
    assert len(rows) == len(study["CASES"]) * 4
    browser = "skills/zf-browser-e2e-contract/SKILL.md"
    for row in rows:
        if row["arm"] == "current":
            assert browser in row["guidance"]
        elif row["stage"] == "cross_review":
            assert (browser in row["guidance"]) == (policy == "phase-v1")
        assert "grade" not in row and row["prompt_bytes"] > 0
