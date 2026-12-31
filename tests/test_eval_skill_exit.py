"""The offline trial must distinguish role bindings, adapter advice and pinned replay."""
import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="The offline trial requires a frozen Git revision")
def test_isolated_skill_removal_compares_real_bindings_and_restores_replay(tmp_path):
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    report = json.loads(subprocess.check_output(
        [sys.executable, str(ROOT / "scripts/eval-skill-exit.py"), "--base", base],
        cwd=tmp_path, text=True, timeout=120,
    ))
    assert report["revision"] == base
    before = report["baseline"]
    rows = report["removals"]
    assert set(rows) == set(json.loads((ROOT / "tests/fixtures/skill-loading/margins-supporting.json").read_text()))
    assert all(row["pinned_replay_blocked"] and row["package_sha256"] for row in rows.values())
    handoff = rows["zf-harness-design-handoff"]["changed"]
    assert not handoff["configs"] and not handoff["scope"] and not handoff["adapters"]
    assert set(handoff["bindings"]) == {
        f"tests/fixtures/legacy/tmp/zf-full-{client}.yaml:{role}:zf-harness-design-handoff"
        for client in ("codex", "claude") for role in ("arch", "critic")
    }
    assert all(b["status"] == "missing" for b in handoff["bindings"].values())
    assert rows["zf-harness-design-handoff"]["defaults"]["load_on_demand"]
    generic = rows["zf-evidence-synthesis"]["changed"]["bindings"]
    assert generic and all(k.startswith("controllers/general-workflow-") for k in generic)
    assert all(before["bindings"][k]["required"] and generic[k]["status"] == "missing" for k in generic)
    method = "zf-dynamic-artifact-gate"
    assert before["adapters"]["prd"]["status"] == "PASS"
    prd = rows[method]["changed"]["adapters"]["prd"]
    assert prd["status"] == "WARN" and not prd["required_missing"] and method in prd["recommended_missing"]
