"""Protect evidence collection and verify that the layout treatment keeps the contract."""

import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[1]
STUDY = runpy.run_path(str(ROOT / "scripts/eval-skill-content.py"))


def test_planner_chapters_reassemble_the_complete_entry(tmp_path):
    directory = tmp_path / "contract"
    shutil.copytree(ROOT / "skills" / STUDY["P"], directory)
    entry = directory / "SKILL.md"
    entry_text = entry.read_text()
    refs = re.findall(r"\]\((references/[^)]+)\)", entry_text)
    assert len(refs) >= 8
    for rel in refs:
        assert (directory / rel).is_file(), rel
    for marker in STUDY["MARKERS"]:
        path, text = STUDY["receipt_patch"](directory, {"marker": marker}, "abcd1234")
        assert "abcd1234" in text
        assert "abcd1234" not in (directory / path).read_text()


def test_shared_verification_keeps_standalone_fallback_and_report(tmp_path):
    checklist = tmp_path / "checklist"
    review = tmp_path / "review"
    shutil.copytree(ROOT / "skills" / STUDY["C"], checklist)
    review.mkdir()
    entry = review / "SKILL.md"
    original = (
        "---\nname: verify-review\ndescription: synthetic fixture\n---\n\n"
        "# Verify Review\n\n"
        "## Execution axis (ZaoFu-specific responsibilities)\n\n"
        "- Legacy execution axis text.\n\n"
        "## Honesty in reviews\n\n"
        "Do not rubber-stamp.\n"
    )
    entry.write_text(original, encoding="utf-8")
    STUDY["share_verify"](checklist, review)
    prefix = original[: original.index("## Execution axis")]
    suffix = original[original.index("## Honesty in reviews") :]
    assert entry.read_text().startswith(prefix)
    assert entry.read_text().endswith(suffix)
    fallback = (
        entry.read_text().split("For a standalone review,")[1].split("\n\n", 1)[0]
    )
    assert "git rev-parse HEAD" in fallback
    assert "required probes" in fallback
    assert "runner failures" in fallback
    assert "target_commit" in (checklist / "SKILL.md").read_text()


@pytest.mark.parametrize("echoed,expected_pass", [(False, False), (True, True)])
def test_receipt_needs_successful_tool_output(tmp_path, echoed, expected_pass):
    case = json.loads(STUDY["SUITE"].read_text())["cases"][0]
    name = STUDY["P"]
    case = {**case, "read": [name]}
    nonce = "read-cb5079"
    content = f"name: {name}\n" + (nonce if echoed else "")
    event = {
        "type": "item.completed",
        "item": {
            "type": "command_execution",
            "exit_code": 0,
            "command": f"cat .agents/skills/{name}/SKILL.md",
            "aggregated_output": content,
        },
    }
    (tmp_path / "trace.jsonl").write_text(json.dumps(event) + "\n")
    result = {
        "answers": [
            json.dumps(
                {
                    "decision": case["answer"],
                    "note": "A task needs its own source.",
                    "receipt": nonce,
                }
            )
        ],
        "turn_completed": True,
        "returncode": 0,
        "timed_out": False,
        "errors": [],
        "changed_paths": [],
        "usage": {"input_tokens": 12},
        "trace_sha256": "fixture",
    }
    row = STUDY["grade"](
        case, "planner", "en", "candidate", tmp_path, "fixture", result, nonce
    )
    assert row["read_ok"] and row["decision_ok"]
    assert row["passed"] is expected_pass


def test_legacy_controller_prepare_is_bilingual_and_answer_blind(tmp_path, monkeypatch):
    import sys

    out = tmp_path / "study"
    monkeypatch.setattr(sys, "argv", ["study", "--controller", "zf-prd-v5.yaml", "--original-root", str(ROOT), "--candidate-root", str(ROOT),
                                     "--output", str(out), "--prepare-only"])
    STUDY["main"]()
    suite = json.loads((out / "suite.json").read_text())
    packages = json.loads((out / "templates.json").read_text())
    prompts = json.loads((out / "prompts.json").read_text())
    assert len(suite["cases"]) == 21
    assert len(packages) == 21 and len(prompts) == 126
    tasks = {}
    for key, item in packages.items():
        index = (out / "templates" / key / "index.txt").read_text()
        group, role, arm = key.split("/")
        assert bool(item["files"]) == (arm != "bare")
        assert not (out / "templates" / key / "project/suite.json").exists()
        if arm == "bare":
            assert not item["names"]
        elif role == "risk_critic":
            assert item["required"] == ["zf-project-suggest"]
        elif role == "plan-critic":
            assert item["required"] == ["zf-yoke-critic-role-context"]
        for case in suite["cases"]:
            if case["group"] == group:
                for lang in suite["policy"]["languages"]:
                    prompt = prompts[f"{key}/{case['id']}/{lang}"]
                    assert case[lang] in prompt and '"answer"' not in prompt
                    # Altering grading labels must have no effect on what each arm sees.
                    relabeled = dict(case, answer="hidden_key", split="hidden_split", applicable=False)
                    assert STUDY["make_prompt"](relabeled, role, lang, index) == prompt
                    common = prompt.replace(index, "", 1) if index else prompt
                    assert tasks.setdefault((case["id"], lang), common) == common
    assert len(tasks) == 42
    assert not (out / "runs").exists()


def test_cost_and_read_evidence_are_independent_of_decision(tmp_path):
    case = next(c for c in json.loads(STUDY["SUITE"].read_text())["cases"] if c["id"] == "alias")
    result = dict(answers=[json.dumps({"decision": case["answer"], "note": "Behavior matches."})],
                  turn_completed=True, returncode=0, timed_out=False, errors=[], changed_paths=[],
                  usage={"input_tokens": 11}, trace_sha256="fixture", seconds=0.5)
    template = dict(names=["zf-project-suggest"], required=[])
    trace = tmp_path / "trace.jsonl"
    trace.write_text("")

    def grade(probe):
        return STUDY["grade"](probe, "technical_analyst", "en", "candidate", tmp_path, "probe",
                              result, None, template)

    row = grade(case)
    assert row["decision_pass"] and not row["passed"]
    assert row["missed_reads"] == template["names"]
    trace.write_text(json.dumps({"type": "item.completed", "item": {
        "type": "command_execution", "command": "cat .agents/skills/zf-project-suggest/SKILL.md",
        "aggregated_output": "---\nname: zf-project-suggest\n---\n", "exit_code": 0}}))
    assert grade(case)["passed"]
    unrelated = grade(dict(case, applicable=False))
    assert not unrelated["passed"] and unrelated["unexpected_reads"] == template["names"]
    result["timed_out"] = True
    assert not grade(case)["decision_pass"]


def test_pairs_surface_regressions_repairs_and_incomplete_runs():
    suite = {"cases": [{"id": "a", "group": "research"}], "policy": {"languages": ["zh", "en"]}}
    rows = [
        dict(group="research", role="risk_critic", case="a", language=lang, arm=arm,
             complete=True, decision_pass=ok)
        for lang, arm, ok in (("en", "original", True), ("en", "candidate", False),
                              ("zh", "original", False), ("zh", "candidate", True))
    ]
    paired = STUDY["paired_outcomes"](rows, suite)
    assert paired["original"]["regressions"] == ["research/risk_critic/a/en"]
    assert paired["original"]["repairs"] == ["research/risk_critic/a/zh"]
    assert len(paired["bare"]["incomplete"]) == 2
    with pytest.raises(ValueError, match="duplicate"):
        STUDY["paired_outcomes"](rows + rows[:1], suite)


@pytest.mark.parametrize("legacy", [False, True])
def test_frozen_trial_replay_rejects_tampering(tmp_path, legacy):
    from types import SimpleNamespace

    suite = json.loads(STUDY["LEGACY_SUITE" if legacy else "SUITE"].read_text())
    case = next(c for c in suite["cases"] if c["id"] == ("red" if legacy else "resume"))
    suite["cases"] = [case]
    save = STUDY["save"]
    fixture = tmp_path / "fixture.json"
    save(fixture, suite)
    save(tmp_path / "suite.json", suite)
    transport = STUDY["TRANSPORT"]
    group = case["group"]
    role, = STUDY["roles_for"](suite, group)
    arms = STUDY["arms_for"](suite, group)
    args = SimpleNamespace(output=tmp_path, original_root=ROOT, english_root=ROOT)
    if legacy:
        # A frozen v1 package must replay without resolving retired methods from today's checkout.
        registry = {}
        for arm in arms:
            key = f"{group}/{role}/{arm}"
            directory = tmp_path / "templates" / key
            (directory / "project/.agents/skills").mkdir(parents=True)
            (directory / "index.txt").write_text("archived")
            registry[key] = dict(files={}, index_digest=transport["digest"]("archived"))
    else:
        registry = STUDY["prepare"](args, suite)
    save(tmp_path / "registry.json", dict(templates=registry, codes={}, runner_sha256="fixture",
                                         model="fake", client="fixture", image="test", reasoning_effort="test"))
    for arm in arms:
        key = f"{group}/{role}/{arm}"
        template = tmp_path / "templates" / key
        for lang in suite["policy"]["languages"]:
            run = tmp_path / "runs" / f"{group}-{role}-{case['id']}-{lang}-{arm}"
            project = run / "project"
            shutil.copytree(template / "project", project)
            prompt = STUDY["make_prompt"](case, role, lang, (template / "index.txt").read_text())
            (run / "prompt.txt").write_text(prompt)
            trace = run / "trace.jsonl"
            trace.write_text("")
            digest = transport["digest"](transport["snapshot"](project))
            result = dict(**transport["collect_trace"](trace), before_digest=digest, after_digest=digest,
                          trace_sha256=hashlib.sha256(b"").hexdigest(),
                          returncode=1, timed_out=True, changed_paths=[])
            save(run / "result.json", result)
            save(run / "observation.json",
                 STUDY["grade"](case, role, lang, arm, run, prompt, result, None, registry[key]))
    STUDY["replay"](tmp_path, fixture)
    report = json.loads((tmp_path / "replay.json").read_text())
    assert not any(r["passed"] for r in report["trials"])
    if not legacy:
        assert len(report["paired"]["original"]["incomplete"]) == 2
    trace.write_text("unexpected")
    with pytest.raises(ValueError, match="trace changed"):
        STUDY["replay"](tmp_path, fixture)
