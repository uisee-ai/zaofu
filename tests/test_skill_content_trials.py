"""Protect evidence collection and verify that the layout treatment keeps the contract."""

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
