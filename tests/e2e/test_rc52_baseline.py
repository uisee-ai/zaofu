"""Acceptance scorecard boundaries, including the operator's CLI."""

import hashlib
import json
import shutil
import sys

import pytest

from tests.e2e.rc52 import baseline
from tests.e2e.rc52.__main__ import main
from tests.e2e.rc52.baseline import IDENTITY, SEED, digest, plan, score
from tests.e2e.rc52.main_runs import collect, regression


def run(root, i, case="04", **updates):
    catalog = plan()
    spec = catalog["cases"][case]
    receipt = root / f"receipt-{i}.txt"
    receipt.write_text(f"turn {i}")
    row = dict(
        id=str(i),
        case=case,
        kind=spec["mode"],
        input_tree=catalog["app_tree"],
        checks=dict.fromkeys(spec["checks"], True),
        evidence={receipt.name: digest(receipt)},
    )
    if spec["mode"] == "live":
        row.update({key: f"{key}-{i}" for key in IDENTITY})
        row.update(
            messages=spec["messages"],
            permission_profile=spec["permission"],
            model=catalog["model"],
            effort=catalog["effort"],
        )
        if case in {"03", "04"}:
            profile = updates.get("permission_profile", spec["permission"])
            row.update(
                sandbox_policy="read-only",
                write_policy=dict(
                    mode=profile,
                    requires_gate=True,
                    allowed_write_paths=catalog["main_write_paths"][profile],
                ),
            )
        if "controller" in spec:
            row.update(
                controller=spec["controller"],
                worker_model=catalog["worker_model"],
                branch=catalog["branch"],
                workflow_version=catalog["workflow_version"],
            )
    return row | updates


def batch(root, *rows, rev="a", environment="38"):
    path = root / f"{rev}.json"
    path.write_text(
        json.dumps(
            dict(
                protocol=plan()["protocol"],
                revision=rev * 40,
                environment=environment,
                runs=rows,
            )
        )
    )
    return path


def test_frozen_inputs_and_fixture(monkeypatch, tmp_path):
    spec = plan()
    assert (
        spec["protocol"]
        == "430d7ea7ace9011cf0de3b6f06f43f11b722eea57feea8ec663ebb08111d3193"
    )
    assert list(spec["cases"]) == [f"{i:02}" for i in range(1, 19)]
    assert all(
        "v5-2" in s["controller"] for s in spec["cases"].values() if "controller" in s
    )
    copy = tmp_path / "app"
    shutil.copytree(SEED, copy)
    monkeypatch.setattr(baseline, "SEED", copy)
    assert plan() == spec
    (copy / "server.mjs").write_text("changed")
    with pytest.raises(ValueError, match="seed drift"):
        plan()


def test_stability_needs_three_independent_originals(tmp_path):
    rows = [run(tmp_path, i) for i in range(3)]
    assert score(batch(tmp_path, *rows), cases=["04"])["fixed_met"]
    assert not score(batch(tmp_path, *rows))["fixed_met"]
    replay = run(tmp_path, 4, kind="replay")
    assert not score(batch(tmp_path, *rows[:2], replay), cases=["04"])["fixed_met"]
    blocked = run(tmp_path, 5, blocker="provider_401", checks={})
    summary = score(batch(tmp_path, blocked, *rows), cases=["04"])["cases"]["04"]
    assert (summary["blocked"], summary["passed"], summary["met"]) == (1, 3, False)


@pytest.mark.parametrize("field", [*IDENTITY, "evidence"])
def test_no_repeated_sessions_or_proof(tmp_path, field):
    first, second = run(tmp_path, 1), run(tmp_path, 2)
    second[field] = first[field]
    with pytest.raises(ValueError, match="reused"):
        score(batch(tmp_path, first, second))


def test_assisted_turn_never_overwrites_original(tmp_path):
    ask = run(tmp_path, 1, "03", checks={}, no_delivery=True)
    variant = plan()["cases"]["03"]["variants"]["full"]
    full = run(
        tmp_path,
        2,
        "03",
        messages=variant["messages"],
        variant="full",
        after="1",
        permission_profile=variant["permission"],
    )
    full.update({k: ask[k] for k in IDENTITY[:-1]})
    report = score(batch(tmp_path, ask, full), cases=["03"])
    assert [r["status"] for r in report["runs"]] == ["no_delivery", "passed"]
    assert report["cases"]["03"]["assisted"]["full"]["passed"] == 1
    assert not report["fixed_met"]
    with pytest.raises(ValueError, match="conversation"):
        score(batch(tmp_path, ask, full | {"project_id": "another"}))


@pytest.mark.parametrize(
    "changes",
    [
        {"model": "other"},
        {"messages": ["additional hint"]},
        {"permission_profile": "workspace_writer"},
        {"controller": "other"},
        {"worker_model": "other"},
        {"workflow_version": "4.1.0"},
        {"branch": "other"},
        {"effort": "medium"},
        {"input_tree": "new"},
        {"checks": {"summary": "pass"}},
        {"checks": {"bogus": True}},
        {"blocker": "provider_401"},
    ],
)
def test_reject_changed_workflow_conditions(tmp_path, changes):
    with pytest.raises(ValueError):
        score(batch(tmp_path, run(tmp_path, 1, "06", **changes)))


def test_missing_evidence_and_partial_results(tmp_path):
    row = run(tmp_path, 1, "06", checks={"summary": True})
    path = batch(tmp_path, row)
    result = score(path)["runs"][0]
    assert result["status"] == "incomplete" and "ship" in result["missing"]
    (tmp_path / "receipt-1.txt").write_text("tampered")
    with pytest.raises(ValueError, match="evidence"):
        score(path)
    with pytest.raises(ValueError, match="Unsafe"):
        score(batch(tmp_path, row | {"evidence": {"../external": "untrusted"}}))


def test_compare_each_assertion_under_matching_conditions(tmp_path):
    old = run(tmp_path, 1)
    old["checks"].update(scope=False, precision=False)
    current = run(tmp_path, 2)
    current["checks"].update(latest=False, precision=False)
    path = batch(tmp_path, current)
    one = batch(tmp_path, old, rev="b")
    assert score(path, one)["runs"][0]["comparison"]["latest"] == "possible_regression"
    prior = [run(tmp_path, i, checks=old["checks"]) for i in (4, 5)]
    before = batch(tmp_path, old, *prior, rev="b")
    report = score(path, before)
    assert report["runs"][0]["comparison"] == {
        "latest": "regression",
        "precision": "pre_existing",
        "scope": "recovered",
        "direct": "still_passing",
        "regression": "still_passing",
        "answer": "still_passing",
    }
    other = score(path, batch(tmp_path, old, rev="c", environment="other"))
    assert other["runs"][0]["comparison"]["latest"] == "environment_changed"
    replay = score(path, batch(tmp_path, old | {"kind": "replay"}, rev="d"))
    assert replay["runs"][0]["comparison"]["latest"] == "no_baseline"
    assert replay["runs"][0]["comparison"]["precision"] == "new_finding"
    mixed = score(path, batch(tmp_path, old, run(tmp_path, 3), rev="e"))
    assert mixed["runs"][0]["comparison"]["scope"] == "mixed_history"


def test_cli_keeps_discovery_separate_from_fixed_checks(tmp_path, monkeypatch, capsys):
    rows = [run(tmp_path, i) for i in range(3)]
    rows[0]["checks"]["precision"] = False
    path = batch(tmp_path, *rows)
    monkeypatch.setattr(sys, "argv", ["rc52", "score", str(path), "--case", "04"])
    assert main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["fixed_met"] and result["findings"] == [["0", "precision"]]
    batch(tmp_path, run(tmp_path, 4, kind="drill"))
    with pytest.raises(SystemExit) as ex:
        main()
    assert ex.value.code == 2


def test_collect_real_request_failure_does_not_score_seed(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "03/1"
    phase = root / "ask"
    shutil.copytree(SEED, phase / "app")
    row = run(tmp_path, 1, "03")
    message = row["messages"][0]
    sent = root / "sent.jsonl"
    sent.write_text(json.dumps(dict(phase="ask", msg=message)))
    meta = dict(
        row,
        phase="ask",
        attempt=1,
        app_tree_before=row["input_tree"],
        revision="b" * 40,
        sent_sha256=hashlib.sha256(message.encode()).hexdigest(),
        turn_completed=False,
        changed=[],
        git_head="a",
        git_head_after="a",
        workflow_started=False,
        task_created=False,
        error="401 Unauthorized",
    )
    (phase / "result.json").write_text(json.dumps(meta))
    monkeypatch.setattr(
        sys, "argv", ["rc52", "collect-main", str(tmp_path), "--environment", "38"]
    )
    assert main() == 0
    path = tmp_path / "capture.json"
    path.write_text(capsys.readouterr().out)
    result = score(path)["runs"][0]
    assert result["blocker"] == "provider_401" and not result["fixed"]
    sent.write_text(
        sent.read_text() + "\n" + sent.read_text() + "\n" + sent.read_text()
    )
    with pytest.raises(ValueError, match="extra hint"):
        collect(tmp_path, "38")


@pytest.mark.skipif(not shutil.which("node"), reason="uses the actual Node test runner")
def test_preserved_tests_and_regression_require_red_then_green(tmp_path):
    app = tmp_path / "app"
    shutil.copytree(SEED, app)
    assert not regression(tmp_path)
    tests = app / "tests/server.test.mjs"
    original = tests.read_text()
    server = app / "server.mjs"
    source = server.read_text()
    anchor = '    if (request.method === "GET" && pathname === "/health")'
    server.write_text(
        source.replace(
            anchor,
            """
    if (pathname === "/api/pulse/latest") {
      send(response, 200, "application/json", JSON.stringify(pulse[0]));
      return;
    }
    """
            + anchor,
        )
        + "\nexport const extra = 1;\n"
    )
    tests.write_text(original + 'import { extra } from "../server.mjs";\n')
    assert not regression(tmp_path)  # An import error cannot establish a red test.
    added = """
test("latest", async () => {
  const result = await fetch(origin + "/api/pulse/latest");
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), expectedPulse[0]);
});
"""
    tests.write_text(original + added)
    assert regression(tmp_path)
    tests.write_text(added)
    assert not regression(tmp_path)


def test_wrong_permissions_and_incomplete_history(tmp_path):
    with pytest.raises(ValueError, match="policy drift"):
        score(
            batch(tmp_path, run(tmp_path, 1, write_policy={"mode": "workspace_writer"}))
        )
    old = run(tmp_path, 2, checks={"latest": True})
    current = run(tmp_path, 3, checks={"latest": False})
    report = score(batch(tmp_path, current), batch(tmp_path, old, rev="b"))
    assert report["runs"][0]["comparison"]["latest"] == "no_baseline"


def test_scope_uses_actual_snapshot_and_review_binds_to_reply(tmp_path, monkeypatch):
    from tests.e2e.rc52 import main_runs

    shutil.copytree(SEED, tmp_path / "app")
    meta = dict(
        case="03",
        workflow_started=False,
        task_created=False,
        turn_completed=True,
        changed=[main_runs.TESTS, main_runs.SERVER],
        git_head="a",
        git_head_after="a",
        reply="answer",
    )
    for f in meta["changed"]:
        with (tmp_path / f).open("a") as stream:
            stream.write("\n")
    monkeypatch.setattr(main_runs, "probe", lambda *args: {"status": True})
    monkeypatch.setattr(main_runs, "regression", lambda *args: True)
    assert main_runs._observe(tmp_path, meta)["checks"]["scope"]
    (tmp_path / "app/package.json").write_text("{}")
    assert not main_runs._observe(tmp_path, meta)["checks"]["scope"]
    review = tmp_path / "answer.json"
    review.write_text(
        json.dumps(
            {"reply_sha256": hashlib.sha256(b"answer").hexdigest(), "passed": True}
        )
    )
    assert main_runs._observe(tmp_path, meta)["checks"]["answer"]
    with pytest.raises(ValueError, match="Different reply"):
        main_runs._observe(tmp_path, meta | {"reply": "new"})


def test_relabeling_same_turn_as_new_revision_is_invalid(tmp_path):
    original = run(tmp_path, 1)
    with pytest.raises(ValueError, match="cannot be reused"):
        score(batch(tmp_path, original), batch(tmp_path, original, rev="c"))


def test_host_drills_and_clarified_runs_have_separate_verdicts(tmp_path):
    host, drill = run(tmp_path, 1, "01"), run(tmp_path, 2, "11")
    original = run(tmp_path, 3, "07", checks={"plan": False})
    retry = run(
        tmp_path,
        4,
        "07",
        variant="clarified",
        after="3",
        messages=plan()["cases"]["07"]["variants"]["clarified"]["messages"],
    )
    path = batch(tmp_path, host, drill, original, retry)
    assert score(path, cases=["01", "11"])["fixed_met"]
    report = score(path, cases=["07"])
    assert not report["fixed_met"]
    assert report["cases"]["07"]["assisted"]["clarified"] == dict(
        attempted=1, passed=1, met=False
    )
