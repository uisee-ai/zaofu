"""Prod flow catalog includes controller examples."""

from __future__ import annotations

from zf.core.profile.flows import flow_id_for_intent, list_flows_detailed


def test_controller_examples_are_catalog_entries():
    entries = {entry["id"]: entry for entry in list_flows_detailed()}
    ids = set(entries)
    assert "zaofu-issue-v5-production-codex" in ids
    assert "zaofu-prd-v5-production-codex" in ids
    assert "refactor-lane-v3-codex" in ids
    assert "general-workflow-v3-codex" in ids
    expected_roles = {
        "zaofu-issue-v5-production-codex": 13,
        "zaofu-issue-v5-production-claude": 13,
        "zaofu-prd-v5-production-codex": 29,
        "zaofu-prd-v5-production-claude": 29,
        "refactor-lane-v3-codex": 13,
        "refactor-lane-v3-claude": 13,
        "general-workflow-v3-codex": 6,
        "general-workflow-v3-claude": 6,
    }
    for flow_id, role_count in expected_roles.items():
        assert entries[flow_id]["roles"] == role_count


def test_prod_new_lkg_examples_are_not_catalog_entries():
    ids = {entry["id"] for entry in list_flows_detailed()}
    assert "issue-fanout-v2" not in ids
    assert "prd-fanout-v2" not in ids
    assert "refactor-lane-v2" not in ids


def test_codex_prefers_versioned_flows():
    assert flow_id_for_intent("build", "codex") == "zaofu-prd-v5-production-codex"
    assert flow_id_for_intent("refactor", "codex") == "refactor-lane-v3-codex"
    assert flow_id_for_intent("maintain", "codex") == "zaofu-issue-v5-production-codex"
    assert flow_id_for_intent("review", "codex") == "zaofu-issue-v5-production-codex"
    # claude now has symmetric controller v3 variants (was flat-flow fallback).
    assert flow_id_for_intent("build", "claude") == "zaofu-prd-v5-production-claude"
    assert flow_id_for_intent("refactor", "claude") == "refactor-lane-v3-claude"
    assert flow_id_for_intent("maintain", "claude") == "zaofu-issue-v5-production-claude"
    assert flow_id_for_intent("review", "claude") == "zaofu-issue-v5-production-claude"
    assert flow_id_for_intent("research", "codex") == "general-workflow-v3-codex"
    assert flow_id_for_intent("general", "codex") == "general-workflow-v3-codex"
    assert flow_id_for_intent("research", "claude") == "general-workflow-v3-claude"
    assert flow_id_for_intent("general", "claude") == "general-workflow-v3-claude"
