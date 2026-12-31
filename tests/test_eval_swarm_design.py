"""Blind grading and failure-inclusive metrics for the browser design comparison."""

import json
import sys

import pytest

from scripts.eval_swarm_design import WEIGHTS, blind, main, score


def _data():
    spec = {"arms": ["base", "review"], "cases": ["A"], "repeats": 2}
    trials = [
        dict(arm=arm, case="A", repeat=i, seconds=5*i, answer=f"Candidate {n}", private="ignore")
        for n, (arm, i) in enumerate((("base", 1), ("base", 2), ("review", 1), ("review", 2)))
    ]
    trials[-1].update(failure="blocked", answer="")
    return spec, trials


def _grades(packet):
    return [
        dict(id=r["id"], digest=r["digest"], reason="Atomic operation", scores=dict.fromkeys(WEIGHTS, 5),
             checks="1"*19+"0", probes="101", critical="two charges" if r["answer"] == "Candidate 0" else "")
        for r in packet
    ]


def test_blinded_ledger_and_veto_include_missing_answers(tmp_path, monkeypatch):
    spec, rows = _data()
    manifest, key, packet, grades, report = [tmp_path / f for f in ("manifest", "key", "packet", "grades", "report")]
    manifest.write_text(json.dumps(dict(spec=spec, trials=rows)))
    monkeypatch.setattr(sys, "argv", ["eval", "blind", str(manifest), str(key), str(packet)])
    main()
    items = json.loads(packet.read_text())
    assert len(items) == 3 and all(set(r) == {"id", "digest", "case", "answer"} for r in items)
    assert len({r["id"] for r in items}) == 3 and "blocked" not in packet.read_text()
    grades.write_text(json.dumps(_grades(items)))
    monkeypatch.setattr(sys, "argv", ["eval", "score", str(grades), str(key), str(report)])
    main()
    groups = json.loads(report.read_text())["groups"]
    assert groups["base"]["vetoes"] == 1 and groups["base"]["effective"] == 50
    assert groups["base"]["weighted"] == 100 and groups["base"]["completion"] == 1
    assert groups["review"]["coverage"] == .95 and groups["review"]["probes"] == 2/3
    assert groups["review"]["completion"] == .5 and groups["review"]["effective"] == 50
    assert groups["review"]["seconds"] == 7.5 and groups["review"]["completed_seconds"] == 5


def test_missing_duplicate_stale_or_invalid_observations_fail_closed():
    spec, rows = _data()
    for invalid in [rows[:-1], rows[:-1]+[rows[0]], [*rows[:-1], dict(rows[-1], answer="draft")],
                    [*rows[:-1], dict(rows[-1], seconds=float("nan"))]]:
        with pytest.raises(ValueError):
            blind(spec, invalid)
    packet, key = blind(spec, rows)
    grades = _grades(packet)
    for changes in (dict(digest="wrong"), dict(id="unknown"), dict(checks="1"), dict(probes="1a0"),
                    dict(scores={}), dict(critical=None), dict(scores=dict.fromkeys(WEIGHTS, 6))):
        with pytest.raises(ValueError):
            score(key, [dict(grades[0], **changes)] + grades[1:])
    for invalid in [grades[1:], grades+[grades[0]]]:
        with pytest.raises(ValueError):
            score(key, invalid)
    for grade in grades:
        grade["scores"]["architecture"] = 1
    assert score(key, grades)["groups"]["base"]["weighted"] == 84


def test_targets_use_reference_cases_but_count_every_failure_and_veto():
    spec, rows = _data()
    spec.update(cases=["A", "new"], held_out=["new"])
    packet, key = blind(spec, rows + [dict(r, case="new") for r in rows])
    grades = _grades(packet)
    for g in grades:
        if key["trials"][g["id"]]["case"] == "new":
            g.update(checks="0"*20, probes="000")
    results = score(key, grades)
    assert results["baseline"] == "base"
    ref = results["groups"]["base"]
    assert ref["targets"]["coverage"] and ref["targets"]["probes"]
    assert not ref["targets"]["no_vetoes"] and ref["targets"]["completion"]
    assert ref["held_out"]["coverage"] == 0 and ref["coverage"] == .475
    assert not results["groups"]["review"]["targets"]["completion"]
    with pytest.raises(ValueError, match="reference"):
        blind(dict(spec, held_out=["A", "new"]), rows)
