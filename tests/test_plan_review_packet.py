"""Review projections use bound source identifiers, independent of project naming."""

import hashlib
import json
import pytest

from zf.runtime.plan_review_packet import build_review_packet, render_human_review_dossier


def _packet(tmp_path, source_ids, covered_ids):
    bodies = {
        "source_index": {"traceability": [{"trace_id": key} for key in source_ids]},
        "coverage_ledger": {"entries": [{"trace_id": key} for key in covered_ids]},
        "product_acceptance_spec": {"user_journeys": [{"journey_id": "stock-adjustment"}]},
        "acceptance_matrix": {"acceptance": [{"id": "stock-delta"}]},
        "test_matrix": {"commands": [{"id": "stock-test"}]},
    }
    artifacts = []
    for name, body in bodies.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(body))
        artifacts.append({"name": name, "ref": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    kwargs = dict(
        project_root=tmp_path, payload={"workflow_run_id": "inventory-run"},
        artifacts=artifacts, authority_refs=["requirements.md"],
        task_map_summary={"ok": True, "task_count": 1, "tasks": []},
        decision_items=[{"decision_id": "stock-owner", "question": "Who owns stock?"}],
    )
    packet = build_review_packet(
        tmp_path, **kwargs, markdown="# Inventory plan",
        preview_bundle={"workflow_run_id": "inventory-run"},
    )
    return packet, kwargs


def test_review_accepts_project_defined_ids_without_unrelated_categories(tmp_path):
    packet, _ = _packet(tmp_path, ["库存/调整", "REQ-stock"], ["库存/调整", "REQ-stock"])
    assert packet["status"] == "ready"
    assert packet["missing_sections"] == []
    assert packet["source_ids"]["requirements"] == ["REQ-stock", "库存/调整"]


def test_review_retains_missing_source_mappings(tmp_path):
    packet, _ = _packet(tmp_path, ["REQ-stock", "REQ-refund"], ["REQ-stock"])
    section = next(row for row in packet["sections"] if row["id"] == "source_coverage")
    assert packet["status"] == "incomplete"
    assert section["counts"] == {"source": 2, "covered": 1, "missing": 1}
    assert "REQ-refund" in " ".join(section["notes"])


def test_grouped_source_count_is_separate_from_acceptance_count(tmp_path):
    _, kwargs = _packet(tmp_path, [], [])
    data = {"sources": [
        {"source_key": key, "task_ids": [key], "acceptance_ids": ["stock-delta"]}
        for key in ("stock", "audit")
    ]}
    path = tmp_path / "source_index.json"
    path.write_text(json.dumps(data))
    source = next(x for x in kwargs["artifacts"] if x["name"] == "source_index")
    source["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    assert packet["source_ids"]["requirements"] == ["audit", "stock"]
    assert "source_coverage" in packet["missing_sections"]
    dossier = render_human_review_dossier(tmp_path, **kwargs, status="pending", review_packet=packet)
    assert "验收追踪：`1`" in dossier and "PASS=0" in dossier


def test_dossier_leaves_absent_product_objective_explicit(tmp_path):
    packet, kwargs = _packet(tmp_path, [], [])
    assert "source_coverage" in packet["missing_sections"]
    dossier = render_human_review_dossier(tmp_path, **kwargs, status="pending", review_packet=packet)
    assert "绑定需求未提供结构化目标" in dossier
    assert "阶段：`未声明`" in dossier
    assert "v1.4" not in dossier
    assert "T10" not in dossier


def test_explicit_row_ports_preserve_uncovered_and_pending_sources(tmp_path):
    _, kwargs = _packet(tmp_path, [], [])
    bodies = {
        "source_index": {"rows": [{"source_id": key} for key in ["REQ-A", "REQ-B", "REQ-C"]]},
        "coverage_ledger": {"rows": [
            {"source_id": "REQ-A", "disposition": "covered"},
            {"source_id": "REQ-B", "disposition": "pending_decision"},
        ]},
    }
    for name, body in bodies.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(body))
        item = next(x for x in kwargs["artifacts"] if x["name"] == name)
        item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    sections = {row["id"]: row for row in packet["sections"]}
    assert sections["source_coverage"]["counts"] == {"source": 3, "covered": 2, "missing": 1}
    assert sections["traceability"]["counts"]["pending_decision"] == 1
    assert packet["status"] == "incomplete"
    assert "REQ-C" in " ".join(sections["source_coverage"]["notes"])


def test_task_excerpts_and_coverage_do_not_invent_source_universe(tmp_path):
    _, kwargs = _packet(tmp_path, [], ["REQ-A"])
    path = tmp_path / "source_index.json"
    path.write_text(json.dumps({"tasks": [{"task_id": "T-A", "source_excerpt": "A"}]}))
    kwargs["artifacts"][0]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    assert packet["source_ids"]["requirements"] == []
    assert packet["status"] == "incomplete"
    section = next(row for row in packet["sections"] if row["id"] == "traceability")
    assert section["counts"]["task_source_rows"] == 1


def test_review_digest_mismatch_is_an_explicit_error(tmp_path):
    _, kwargs = _packet(tmp_path, ["REQ-A"], ["REQ-A"])
    (tmp_path / "coverage_ledger.json").write_text('{}')
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    assert packet["status"] == "blocked"
    assert any(row["code"] == "review_artifact_unreadable" for row in packet["diagnostics"])


@pytest.mark.parametrize("case", ["empty", "closed", "pending", "missing", "malformed", "tampered", "markdown_empty"])
def test_empty_register_is_complete_but_missing_or_invalid_register_is_not(tmp_path, case):
    _, kwargs = _packet(tmp_path, ["R1"], ["R1"])
    kwargs["decision_items"] = []
    rows = [] if case != "pending" else [{"decision_id": "D1", "blocking": True}]
    if case == "closed": rows = [{"decision_id": "D1", "status": "resolved"}]
    body = json.dumps({"decisions": rows})
    if case == "malformed": body = '{"decisions":"unknown"}'
    if case == "markdown_empty": body = "# Owner decision register\n\n| ID | Question | Status |\n|---|---|---|\n"
    path = tmp_path / "decisions.json"
    path.write_text(body)
    if case != "missing":
        kwargs["artifacts"].append({"name": "decision_register", "ref": str(path),
                                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    if case == "tampered": path.write_text("{}")
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    decision = next(row for row in packet["sections"] if row["id"] == "decisions")
    assert decision["status"] == ("partial" if case in {"missing", "malformed", "tampered"} else "ready")
    assert decision["counts"] == {"pending": int(case == "pending"), "blocking": int(case == "pending")}
    if case == "pending": assert packet["status"] == "ready"  # material, not approval


def test_bound_task_map_decisions_take_precedence_over_display_table(tmp_path):
    _, kwargs = _packet(tmp_path, ["R1"], ["R1"])
    kwargs["decision_items"] = []
    path = tmp_path / "task_map.json"
    path.write_text(json.dumps({"owner_decision_items": [
        {"decision_id": "D-R04", "status": "resolved", "blocking": False}]}))
    kwargs["artifacts"].append({"name": "task_map", "ref": str(path),
                               "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    markdown = ("# Decision Register 与 Owner 决定\n\n"
                "| decision_id | 状态 / 负责人 |\n| --- | --- |\n"
                "| D-R04 | resolved / Owner |\n")
    packet = build_review_packet(tmp_path, **kwargs, markdown=markdown, preview_bundle={})
    decision = next(row for row in packet["sections"] if row["id"] == "decisions")
    assert decision["status"] == "ready"
    assert decision["counts"] == {"pending": 0, "blocking": 0}


@pytest.mark.parametrize("kind,required,expected", [
    ("dom", True, True), ("interaction", True, True), ("visual", True, True),
    ("api", True, False), ("cli", True, False), ("dom", False, False),
])
def test_review_surfaces_only_mandatory_ui_observations(tmp_path, kind, required, expected):
    _, kwargs = _packet(tmp_path, ["R1"], ["R1"])
    path = tmp_path / "product_acceptance_spec.json"
    check = {"observation_kind": kind, "mandatory": required}
    path.write_text(json.dumps({"user_journeys": [
        {"assertions": [check]}, {"mandatory": False, "assertions": [{"observation_kind": "visual"}]},
    ]}))
    item = next(row for row in kwargs["artifacts"] if row["name"] == "product_acceptance_spec")
    item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    dossier = render_human_review_dossier(tmp_path, **kwargs, status="pending", review_packet=packet)
    assert ("审批前核对界面取证" in dossier) == expected
    if expected:
        assert "有 1 项必验界面断言" in dossier
        assert "同版端到端命令" in dossier


@pytest.mark.parametrize("kind", ["prd", "issue", "refactor"])
def test_plan_guidance_scopes_browser_host_evidence_to_delivery_flows(kind):
    from zf.runtime.plan_port_briefing import plan_port_contract_lines

    guidance = " ".join(plan_port_contract_lines(flow_kind=kind))
    delivery = kind in {"prd", "issue"}
    assert ("For mandatory browser journeys" in guidance) == delivery
    assert ("split the evidence by stage" in guidance) == delivery
    assert ("target via ship.completed" in guidance) == delivery
    assert ("push counts require separate Git evidence" in guidance) == delivery


@pytest.mark.parametrize("override,expected", [({}, 1), ({"traceability": []}, 0), ({"rows": []}, 0)])
def test_requirement_index_preserves_evidence_without_inventing_ledger(tmp_path, override, expected):
    _, kwargs = _packet(tmp_path, [], [])
    bodies = {
        "source_index": {"schema_version": "source-index.v1", **override, "requirements": [
            {"id": "R", "source_ref": "prd.md", "task_ids": ["T"], "evidence_status": "NOT_RUN"},
        ]},
        "test_matrix": {"commands": [{"id": "inspect", "stage": "post_delivery",
            "owner": "human", "command": "git rev-parse dev", "expected": "Compare the two commits."}]},
    }
    kwargs["artifacts"] = [a for a in kwargs["artifacts"] if a["name"] != "coverage_ledger"]
    for name, body in bodies.items():
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(body))
        item = next(x for x in kwargs["artifacts"] if x["name"] == name)
        item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    packet = build_review_packet(tmp_path, **kwargs, markdown="# Plan", preview_bundle={})
    assert len(packet["source_ids"]["requirements"]) == expected
    assert packet["plan_ids"]["requirements"] == []
    assert "source_coverage" in packet["missing_sections"]
    dossier = render_human_review_dossier(tmp_path, **kwargs, status="pending", review_packet=packet)
    assert f"NOT_RUN={expected}" in dossier and "PASS=0" in dossier
    assert "Compare the two commits." in dossier and "post_delivery" in dossier
