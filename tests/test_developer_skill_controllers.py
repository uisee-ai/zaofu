"""Current developer probes use real clients' views and the configured controller's lanes."""
import json
from pathlib import Path
import runpy
import sys

import pytest

from zf.core.config.loader import load_config

ROOT = Path(__file__).resolve().parents[1]
STAGES = runpy.run_path(str(ROOT / "scripts/eval-skill-stages.py"))
OA = runpy.run_path(str(ROOT / "scripts/eval-oa-skill-loading.py"))
CONTENT = runpy.run_path(str(ROOT / "scripts/eval-skill-content.py"))
CASES = [
    ("zf-prd-v5.2.yaml", "dev-lane-0", "orchestrator"),
    ("zf-prd-light-v5.2.yaml", "dev-lane-0", None),
    ("zf-issue-v5.2.yaml", "fix-lane-0", None),
    ("zf-prd-v5.yaml", "dev-lane-0", "planner"),
]


@pytest.mark.parametrize("name,writer,planner", CASES)
def test_active_lanes_and_content_match_controller(name, writer, planner, tmp_path, monkeypatch):
    monkeypatch.setenv("ZF_CLI_CMD", "zf")
    cfg = load_config(ROOT / name)
    rows = list(STAGES["workflow"](cfg, tmp_path / "stage"))
    assert [(r["stage"], r["role"]) for r in rows] == [("impl", writer), ("verify", "verify-lane-0")] * 2
    assert not any(r["missing"] or r["extra"] or r["unbound"] for r in rows)
    output = tmp_path / "study"
    flags = [] if name == "zf-prd-v5.2.yaml" else ["--controller", name]
    monkeypatch.setattr(sys, "argv", ["study", "--original-root", str(ROOT), "--candidate-root",
                                      str(ROOT), *flags, "--output", str(output), "--prepare-only"])
    CONTENT["main"]()
    packages = json.loads((output / "templates.json").read_text())
    assert f"build/{writer}/candidate" in packages
    assert "verify/verify-lane-0/original" in packages
    assert {k for k in packages if k.startswith("planner/") and k.endswith("/candidate")} == (
        {f"planner/{planner}/candidate"} if planner else set())
    assert any("/plan-critic/" in k for k in packages) == (planner == "planner")
    if name.endswith("5.2.yaml"):
        suite = json.loads((output / "suite.json").read_text())
        assert suite["controller"] == name
        assert len(suite["cases"]) + len(suite["omitted"]) == 21
        assert len(json.loads((output / "prompts.json").read_text())) == (120 if planner else 54)
        assert all("/planner/" not in k and "/product-scan/" not in k for k in packages)
        if not planner:
            assert {k.split("/")[0] for k in packages} == {"build", "verify"}
    out = tmp_path / "oa"
    monkeypatch.setattr(sys, "argv", ["oa", "--config", str(ROOT / name), "--output", str(out), "--prepare-only"])
    OA["main"]()
    report = json.loads((out / "report.json").read_text())
    candidate = report["registry"]["orchestrator/candidate"]
    assert candidate["version"] == cfg.version
    assert candidate["plans"] == (planner == "orchestrator")
    assert report["provider_calls"] == 0
    assert "zf-yoke-orchestrator-role-context" in candidate["skills"]


def test_cli_catalog_defaults_to_paths_and_preserves_blind_questions(monkeypatch, capsys):
    mod = runpy.run_path(str(ROOT / "scripts/eval-developer-skills.py"))
    for flags in ([], ["--catalog", "descriptions"], ["--minimal"]):
        monkeypatch.setattr(sys, "argv", ["eval", "selection", *flags])
        assert mod["main"]() == 0
        trial = json.loads(capsys.readouterr().out)
        assert trial["questions"] == mod["cases"]("selection")[0]
        assert len(trial["methods"]) == 12
        if not flags:
            assert all(s == f".codex/skills/{n}/SKILL.md" for n, s in trial["methods"].items())
        elif flags == ["--minimal"]:
            assert not any(trial["methods"].values())
        else:
            assert trial == mod["probe"](ROOT, "selection")
