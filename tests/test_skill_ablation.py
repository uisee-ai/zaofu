"""Offline checks for the paired Skill experiments, without credentials or git history."""
import copy
import json
from pathlib import Path
import runpy
import sys

import pytest

E = runpy.run_path(str(Path(__file__).parents[1] / "scripts/eval-skill-ablation.py"))


def test_frozen_tasks_hide_answers_and_keep_controls():
    import random
    tasks, channel = E["questions"]()
    assert len(tasks["catalog"]) == 66
    assert len(channel["labels"]) == 11
    assert {r["split"] for r in tasks["catalog"]} == {"new", "public"}
    assert {group[9:] for group in tasks if group.startswith("workflow-")} == set(E["ROLES"])
    for topic in ("agents-memory", "verify-memory", "route-memory"):
        prompt, key = E["scenario"](topic, tasks[topic], channel, "SHARED-PROTOCOL", random.Random(42))
        assert len(key) == 6
        assert ("SHARED-PROTOCOL" in prompt) == topic.startswith("agents")
        assert all(row["target"] not in prompt for row in key.values())
    for lane in (*E["LENSES"], "open", "synthesis"):
        topic = "channel-" + lane
        prompt, _ = E["scenario"](topic, tasks[topic], channel, "", random.Random(42))
        assert (channel["sources"] in prompt) == (lane not in E["LENSES"])


@pytest.fixture
def plan(tmp_path):
    jobs = {}
    methods = {}
    for topic in ("catalog", "channel-open"):
        methods[topic] = {}
        for arm in E["ARMS"]:
            methods[topic][arm] = arm
            key = {"1": dict(target="none", skill="none", key="test", split="new")} if topic == "catalog" else {}
            jobs[f"{len(jobs):016x}"] = dict(
                topic=topic, arm=arm, repeat=0, task="decide", key=key,
                prompt_sha=E["digest"](E["render"]("decide", arm)),
            )
    spec = dict(version=1, model="test", effort="low", repeats=1, order=list(jobs),
                jobs=jobs, methods=methods, rubric=["control"])
    E["save"](tmp_path / "plan.json", spec)
    (tmp_path / "calls").mkdir()
    return spec, E["digest"](E["encode"](spec))


def test_incomplete_drifted_unpaired_or_overspent_plan_rejected(tmp_path, plan):
    spec, sha = plan
    assert E["load_plan"](tmp_path, sha) == spec
    with pytest.raises(ValueError, match="digest"):
        E["load_plan"](tmp_path, "stale")
    with pytest.raises(ValueError, match="budget"):
        E["run_trials"](tmp_path, spec, sha, 7, 1, 10)
    with pytest.raises(ValueError, match="missing"):
        E["review_packet"](tmp_path, spec)
    for change in ({"arm": "current"}, {"key": {}}, {"prompt_sha": "fake"}):
        bad = copy.deepcopy(spec)
        bad["jobs"][spec["order"][0]].update(change)
        with pytest.raises(ValueError):
            E["validate_plan"](bad)
    del spec["jobs"][spec["order"].pop()]
    with pytest.raises(ValueError, match="incomplete"):
        E["validate_plan"](spec)


def test_blind_labels_and_paired_failures_cannot_be_rebound(tmp_path, plan, monkeypatch):
    spec, sha = plan
    answers = iter(['{"1":"other"}', '{}', '{"1":"none"}', '{"1":"none"}'] + ['{"A":"x","B":"y"}'] * 4)

    def observe(command, prompt, timeout):
        assert "project_doc_max_bytes=0" in command and "read-only" in command
        return dict(status="complete", tools=0, rc=0, elapsed=1, usage={"input_tokens": 1},
                    answer=next(answers), trace_sha=E["digest"](prompt + str(next(seq))))

    seq = iter(range(8))
    monkeypatch.setitem(E["run_trials"].__globals__, "observe", observe)
    E["run_trials"](tmp_path, spec, sha, 8, 1, 10)
    E["run_trials"](tmp_path, spec, sha, 0, 1, 10)
    packet = E["review_packet"](tmp_path, spec)
    assert len(packet["items"]) == 4
    for item in packet["items"].values():
        assert set(item) == {"digest", "answer", "points"}
        item["points"] = [1]
    result = E["score"](tmp_path, spec, packet)
    assert result["totals"]["catalog"]["bare"]["false_activation"] == 1
    assert result["totals"]["catalog"]["historical"]["invalid"] == 1
    assert result["paired"][0]["win"] == 1
    assert all(p["union"] == [1] for p in result["panels"])
    for change in ({"points": [1, 1]}, {"points": [0]}, {"digest": "another"}, {"answer": {}}):
        invalid = copy.deepcopy(packet)
        next(iter(invalid["items"].values())).update(change)
        with pytest.raises(ValueError, match="unbound"):
            E["score"](tmp_path, spec, invalid)
    a, b = (tmp_path / "calls" / (code + ".json") for code in spec["order"][:2])
    a.write_bytes(b.read_bytes())
    with pytest.raises(ValueError, match="identity"):
        E["score"](tmp_path, spec, packet)


@pytest.mark.parametrize("payload", ['{"1":"a","1":"b"}', '["a"]', '{}', '{"1":false}', '{"1":"a"},{}'])
def test_bad_replies_never_get_partial_credit(payload):
    assert E["response"](dict(status="complete", rc=0, tools=0, usage={"t": 2}, answer=payload), {"1"}) == {}
    assert E["response"](dict(status="timeout"), {"1"}) == {}


def test_cli_tool_attempt_disqualifies_reply():
    events = [dict(type="item.started", item={"type": "command_execution"}),
              dict(type="item.completed", item=dict(type="agent_message", text='{"1":"a"}')),
              dict(type="turn.completed", usage={"input_tokens": 23})]
    program = "print(" + repr("\n".join(map(json.dumps, events))) + ")"
    row = E["observe"]([sys.executable, "-c", program], "test", 10)
    assert row["tools"] == 1 and E["response"](row, {"1"}) == {}
    assert E["outcome"]("workflow-judge", "rejected", "passed") == "false_pass"
    assert E["outcome"]("workflow-judge", "passed", "blocked") == "false_block"


def test_reused_trace_and_incomplete_review_rejected(tmp_path, plan):
    spec, sha = plan
    for code, job in spec["jobs"].items():
        row = dict(code=code, plan=sha, prompt_sha=job["prompt_sha"], model=spec["model"],
                   effort=spec["effort"], status="complete", rc=0, usage={"input_tokens": 9},
                   tools=0, answer='{"1":"none"}', trace_sha="same")
        E["save"](tmp_path / "calls" / (code + ".json"), dict(record=row, sha256=E["digest"](E["encode"](row))))
    with pytest.raises(ValueError, match="reused"):
        E["review_packet"](tmp_path, spec)
    with pytest.raises(ValueError, match="incomplete"):
        E["reviewed_points"]({"items": {"id": {}}, "rubric": []}, {"items": {}, "rubric": []})
