from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from zf.runtime.task_map import (
    load_source_index,
    load_task_map,
    validate_coverage_report_payload,
    validate_source_index_payload,
    validate_task_map_payload,
)


REPO_ROOT = Path(__file__).parents[1]
FIXTURE_ROOT = REPO_ROOT / "tests" / "fixtures" / "canonical_delivery_bundle"


@pytest.fixture
def bundle_dirs(tmp_path: Path) -> list[Path]:
    """Build the four example bundles from their published Markdown plans."""
    plans = (
        ("F-CANON", "v1", "agent_skills_default/tasks/plan.md", (
            ("TASK-CANON-1", "Task 1: Parse checklist rows", "dev"),
            ("TASK-CANON-2", "Task 2: Summarize checklist progress", "dev"),
        )),
        ("F-FREEFORM", "v1", "single_freeform_plan/freeform-plan.md", (
            ("TASK-FREE-A", "Task A: Count valid JSON lines", "dev"),
            ("TASK-FREE-B", "Task B: Return compact report", "dev"),
        )),
        ("F-REPLAN", "v1", "replan_v2/plan-v1.md", (
            ("TASK-REPLAN-OLD", "Task 1", "dev"),
        )),
        ("F-REPLAN", "v2", "replan_v2/plan-v2.md", (
            ("TASK-REPLAN-A", "Task 1", "dev"),
            ("TASK-REPLAN-B", "Task 2", "test"),
            ("TASK-REPLAN-ASSEMBLY", "Assembly", "assembly"),
        )),
    )
    bundles = []
    for feature, version, name, assignments in plans:
        plan = FIXTURE_ROOT / name
        plan_ref = plan.relative_to(REPO_ROOT).as_posix()
        parts = re.split(r"(?m)^#{2,3} (.+)$", plan.read_text(encoding="utf-8"))
        sections = dict(zip(parts[1::2], parts[2::2], strict=True))
        directory = tmp_path / "artifacts" / feature / version
        directory.mkdir(parents=True)
        tasks, sources, coverage = [], [], {}
        for wave, (task_id, heading, owner) in enumerate(assignments, start=1):
            excerpt = sections[heading].strip()
            anchor = heading.lower().replace(":", "").replace(" ", "-")
            ref = f"{plan_ref}#{anchor}"
            previous = [task["task_id"] for task in tasks]
            task = {"task_id": task_id, "title": heading, "owner_role": owner,
                    "wave": wave, "blocked_by": previous[-1:], "acceptance": [excerpt],
                    "verification": "pytest", "verification_tiers": ["runtime"]}
            if owner == "assembly":
                task.update(root_owner_class="assembly", blocked_by=previous)
            tasks.append(task)
            sources.append({"task_id": task_id, "source_ref": ref, "source_key": ref,
                            "source_excerpt": excerpt, "source_mode": "canonical"})
            coverage[task_id] = {"source_status": "covered"}
        refs = {"plan_ref": plan_ref, "source_index_ref": str(directory / "source_index.json"),
                "coverage_report_ref": str(directory / "coverage_report.json")}
        if version == "v2":
            prior = directory.parent / "v1" / "task_map.json"
            assert prior.is_file()
            refs["supersedes_task_map_ref"] = str(prior)
        entries = [{"task_id": key, **value} for key, value in coverage.items()]
        documents = {
            "task_map.json": {"schema_version": "task-map.v1", "source_refs": refs, "tasks": tasks},
            "source_index.json": {"schema_version": "source-index.v1", "tasks": sources},
            "coverage_report.json": {"schema_version": "coverage-report.v1",
                                     "tasks": coverage if feature == "F-FREEFORM" else entries,
                                     "unresolved_unknowns": []},
        }
        for filename, body in documents.items():
            (directory / filename).write_text(json.dumps({"feature_id": feature, **body}), encoding="utf-8")
        bundles.append(directory)
    return bundles


def test_canonical_delivery_bundle_fixtures_validate(bundle_dirs: list[Path]) -> None:
    for bundle_dir in bundle_dirs:
        task_map = load_task_map(bundle_dir / "task_map.json")
        source_index = load_source_index(bundle_dir / "source_index.json")
        coverage_report = json.loads(
            (bundle_dir / "coverage_report.json").read_text(encoding="utf-8")
        )

        task_map_result = validate_task_map_payload(
            task_map,
            require_task_verification=True,
        )
        assert task_map_result.passed, (bundle_dir, task_map_result.errors)

        source_result = validate_source_index_payload(
            source_index,
            task_map=task_map,
            require_canonical=True,
        )
        assert source_result.passed, (bundle_dir, source_result.errors)

        coverage_result = validate_coverage_report_payload(
            coverage_report,
            task_map=task_map,
        )
        assert coverage_result.passed, (bundle_dir, coverage_result.errors)
        assert not coverage_report.get("unresolved_unknowns")


def test_coverage_report_rejects_noncanonical_empty_task_coverage() -> None:
    task_map = {
        "schema_version": "task-map.v1",
        "tasks": [{"task_id": "TASK-A"}],
    }
    coverage_report = {
        "schema_version": "coverage-report.v1",
        "coverage": "complete",
        "requirements_covered": ["TASK-A"],
        "unresolved_unknowns": [],
    }

    result = validate_coverage_report_payload(
        coverage_report,
        task_map=task_map,
    )

    assert result.passed is False
    assert "tasks must be a non-empty list or object" in result.errors
    assert result.summary["coverage_task_count"] == 0


def test_coverage_report_must_cover_task_map_task_ids() -> None:
    task_map = {
        "schema_version": "task-map.v1",
        "tasks": [{"task_id": "TASK-A"}, {"task_id": "TASK-B"}],
    }
    coverage_report = {
        "schema_version": "coverage-report.v1",
        "tasks": [{"task_id": "TASK-A", "source_status": "covered"}],
        "unresolved_unknowns": [],
    }

    result = validate_coverage_report_payload(
        coverage_report,
        task_map=task_map,
    )

    assert result.passed is False
    assert "coverage_report missing task_id 'TASK-B'" in result.errors
    assert result.summary["missing_task_ids"] == ["TASK-B"]


def test_canonical_delivery_bundle_source_refs_point_to_fixture_files(bundle_dirs: list[Path]) -> None:
    for bundle_dir in bundle_dirs:
        source_index = load_source_index(bundle_dir / "source_index.json")
        entries = source_index["tasks"].values() if isinstance(source_index["tasks"], dict) else source_index["tasks"]
        for entry in entries:
            source_ref = str(entry["source_ref"])
            source_path = source_ref.split("#", 1)[0]
            assert entry["source_excerpt"] in (REPO_ROOT / source_path).read_text(encoding="utf-8"), source_ref
