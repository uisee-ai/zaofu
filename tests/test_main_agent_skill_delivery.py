"""Exercise the actual Main Agent dispatch boundary with a recording provider."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from zf.web.headless_agent import HeadlessTurnResult, KanbanHeadlessAgent

ROOT = Path(__file__).resolve().parents[1]
BODY = "Start with a question the viewer can answer"


def dispatch(root, message, inspect, backend="codex-headless", **overrides):
    def run(**kw):
        inspect(kw["prompt"], getattr(kw.get("on_permission_request"), "project_tools", None))
        kw["on_session_id"]("native")
        return HeadlessTurnResult(True, "completed", backend, kw["thread_id"], "native", "ok", [], {})

    agent = KanbanHeadlessAgent(state_dir=root / "runtime", project_root=root,
                                backends={backend: SimpleNamespace(available=lambda: True, run_turn=run)})
    context = dict(main_agent=True, operation_kind="kanban_turn", requested_action="chat-orchestrator",
                   turn_id="turn", process_run_id="attempt")
    result = agent.run_turn(backend=backend, thread_key="test", permission_profile="read_only",
                            message=message, context={**context, **overrides})
    assert result.ok, result.reply
    return result.telemetry


@pytest.mark.parametrize("message", ["$living-scenarios 制作无人驾驶仿真", "Build a shot $living-scenarios."])
def test_explicit_delivery_to_external_project(tmp_path, message):
    def inspect(prompt, tools):
        assert prompt.count(BODY) == 1
        assert str(ROOT / "yoke/living-scenarios") not in prompt
        assert {"list_skills", "read_skill"} <= {s["name"] for s in tools.specs()}

    evidence = dispatch(tmp_path, message, inspect)["main_agent_skills"]
    assert [(r["name"], r["mode"]) for r in evidence["reads"]] == [("living-scenarios", "inline")]


@pytest.mark.parametrize("backend", ["codex-headless", "claude-headless"])
@pytest.mark.parametrize("guide", ["driving", "grounding", "scenario-edits", "vehicle-fidelity"])
@pytest.mark.parametrize("message", ["帮我制作一个电影级无人驾驶仿真场景", "Design a cinematic driving simulation"])
def test_only_descriptions_until_a_real_tool_call(tmp_path, backend, message, guide):
    from tests.test_main_agent_project_isolation import invoke

    def inspect(prompt, tools):
        assert "cinematic 3D driving" in prompt and BODY not in prompt
        assert "zf-committee" not in prompt
        call = invoke(tools, backend)
        ok, data = call("list_skills", {})
        assert ok and [row["name"] for row in json.loads(data)] == ["living-scenarios"]
        assert BODY not in data
        args = {"name": "living-scenarios"}
        ref = dict(args, path=f"references/{guide}.md")
        assert not call("read_skill", ref)[0]
        ok, text = call("read_skill", args)
        assert ok and BODY in text and ref["path"] in text
        ok, text = call("read_skill", ref)
        assert ok and json.loads(text)["content"] == (ROOT / "yoke/living-scenarios" / ref["path"]).read_text()

    stats = dispatch(tmp_path, message, inspect, backend)["main_agent_skills"]
    assert stats["indexed"] == stats["listed"] == ["living-scenarios"]
    assert [r["kind"] for r in stats["reads"]] == ["method", "reference"]
    assert stats["denied"] == 1 and stats["list_calls"] == 1
    assert stats["estimated_tokens"] == (stats["prompt_bytes"] + stats["tool_bytes"] + 3) // 4
    for private in (str(tmp_path), BODY, "driving.md", message):
        assert private not in json.dumps(stats, ensure_ascii=False)


@pytest.mark.parametrize("message", ["17 × 6", "How does $living-scenarios work?", "说明 \u0060$living-scenarios\u0060", "$HOME"])
def test_negative_and_quoted_cases_never_inline(tmp_path, message):
    def inspect(prompt, tools):
        assert BODY not in prompt and "Requested method" not in prompt

    stats = dispatch(tmp_path, message, inspect,
                     requirement_source_messages=[{"text": "$living-scenarios"}])["main_agent_skills"]
    assert stats["reads"] == [] and stats["tool_bytes"] == 0


def methods(root, *requested, backend="codex-headless"):
    from zf.web.main_agent_skills import MainAgentSkills

    return MainAgentSkills(root, root / "runtime", backend, list(requested), tools=True)


def write_method(root, name="local", extra="", directory="skills", body="Local method body"):
    folder = root / directory / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Local summary\n{extra}---\n{body}")
    return folder


def test_optional_groups_and_role_packages_stay_separate(tmp_path):
    dev = methods(ROOT)
    assert dev.methods["zf-cr"].scope == "development"
    assert dev.methods["living-scenarios"].scope == "delivery"
    for name in ("zf-committee", "zf-yoke-critic-role-context", "tdd-evidence"):
        assert name not in dev.methods
        assert not dev.execute("read_skill", {"name": name})[0]
    assert methods(ROOT, "zf-committee").reads[0]["mode"] == "inline"
    write_method(tmp_path, "zf-yoke-critic-role-context", directory="yoke")
    write_method(tmp_path, "codex-only", directory=".agents/skills")
    write_method(tmp_path, "local", "disable-model-invocation: true\n")
    hidden = write_method(tmp_path, "hidden")
    (hidden / "agents").mkdir()
    (hidden / "agents/openai.yaml").write_text("policy:\n  allow_implicit_invocation: false\n")
    assert set(methods(tmp_path).methods) == {"living-scenarios", "codex-only"}
    assert set(methods(tmp_path, backend="claude-headless").methods) == {"living-scenarios"}
    assert len(methods(tmp_path, "local", "hidden").reads) == 2


def test_project_override_and_multiple_selectors_are_bounded_to_one_turn(tmp_path):
    write_method(tmp_path, "living-scenarios")
    write_method(tmp_path, "other")

    def inspect(prompt, tools):
        assert BODY not in prompt and prompt.count("Local method body") == 2

    stats = dispatch(tmp_path, "$living-scenarios $other demo $living-scenarios", inspect)["main_agent_skills"]
    assert [r["scope"] for r in stats["reads"]] == ["project", "project"]
    assert "other" not in methods(tmp_path / "second").methods
    assert methods(tmp_path / "second").methods["living-scenarios"].scope == "delivery"


def test_read_limits_missing_and_unsafe_paths_fail_closed(tmp_path):
    folder = write_method(tmp_path)
    (folder / "references").mkdir()
    secret = tmp_path / "secret.md"
    secret.write_text("do not export")
    (folder / "references/linked.md").symlink_to(secret)
    (folder / "references/hard.md").hardlink_to(secret)
    (folder / "references/large.md").write_bytes(b"x" * 65537)
    (folder / "references/bad.md").write_bytes(b"\xff")
    (folder / "references/ok.md").write_bytes(b"x" * 55000)
    (folder.parent / "living-scenarios").symlink_to(folder)
    skills = methods(tmp_path, "local", "living-scenarios", "missing")
    assert skills.denied == 2 and "unavailable" in skills.guidance and BODY not in skills.guidance
    for path in ("../secret.md", str(secret), "references/../../secret.md", "references/linked.md",
                 "references/hard.md", "references/bad.md", "references/large.md", "scripts/run.py"):
        ok, result = skills.execute("read_skill", {"name": "local", "path": path})
        assert not ok and "do not export" not in result and str(tmp_path) not in result
    args = {"name": "local", "path": "references/ok.md"}
    assert skills.execute("read_skill", args)[0] and not skills.execute("read_skill", args)[0]
    (folder / "SKILL.md").unlink()
    (folder / "SKILL.md").symlink_to(secret)
    assert not skills.execute("read_skill", {"name": "local"})[0]


def test_bad_publication_and_metadata_fail_closed(tmp_path):
    write_method(tmp_path)
    path = tmp_path / "skills/publication.json"
    path.write_text(json.dumps(dict(schema_version="zf-skill-publication.v1", developer_mirrors=["local"],
                                    role_or_on_demand=[], main_agent_delivery=["local"])))
    assert methods(tmp_path, "local").catalog_error
    path.unlink()
    (tmp_path / "skills/local/SKILL.md").write_text("---\nname: wrong\ndescription: Bad\n---\nWrong name")
    assert "Wrong name" not in methods(tmp_path, "local").guidance


def test_explicit_works_without_tool_capability_and_other_modes_stay_unchanged(tmp_path):
    from zf.web.main_agent_skills import for_turn

    def lookup(context, **options):
        return for_turn(tmp_path, tmp_path / "runtime", "antigravity-headless", context, "$living-scenarios",
                        scope="project", task_id=options.get("task", ""), isolated=False,
                        reviewed=options.get("reviewed", False))

    context = {"main_agent": True}
    assert BODY in lookup(context).guidance and "read_skill" not in lookup(context).guidance
    assert lookup(context, task="task-a") is None and lookup(context, reviewed=True) is None
    for change in ({"team_member": True}, {"worker_report_id": "report"}, {"operation_kind": "channel_turn"},
                   {"main_agent": False}, {"project_advice": True}):
        assert lookup({**context, **change}) is None


def test_bound_document_and_generic_method_share_evidence(tmp_path):
    def inspect(prompt, tools):
        assert prompt.count(BODY) == 1
        assert prompt.count("When authoring or reviewing a PRD/Plan") == 1
        assert tools.execute("read_guide", {"name": "zf-document-reading"})[0]
    stats = dispatch(tmp_path, "$living-scenarios $zf-document-reading plan", inspect)["main_agent_skills"]
    assert [(r["name"], r["mode"]) for r in stats["reads"]] == [
        ("living-scenarios", "inline"), ("zf-document-reading", "inline"), ("zf-document-reading", "tool")]


def test_evaluator_does_not_infer_behavior_from_visibility(tmp_path):
    import runpy

    score = runpy.run_path(str(ROOT / "scripts/eval-main-agent-skills.py"))["score"]
    method = methods(tmp_path)
    idle = method.evidence()
    method.execute("read_skill", {"name": "living-scenarios"})
    method.execute("read_skill", {"name": "living-scenarios", "path": "references/driving.md"})
    loaded = method.evidence()

    def event(key, evidence, status="completed"):
        return {"type": "kanban.agent.reply", "actor": "web",
                "payload": {"turn_id": key, "status": status, "telemetry": {"main_agent_skills": evidence},
                            "usage": {"codex_turn_usage": {"input_tokens": 30}}}}

    rows = [event("hit", loaded), event("false", loaded), event("missing", idle),
            event("unlabeled", loaded), event("fail", idle, "failed"),
            event("forced", methods(tmp_path, "living-scenarios").evidence()), event("negative", idle)]
    labels = {"hit": {"expected": ["living-scenarios"], "helpful": {"living-scenarios": True}},
              "false": {"expected": []}, "negative": {"expected": []},
              "forced": {"expected": ["living-scenarios"]}, "missing": {"expected": ["living-scenarios"]}}
    result = score(rows, labels)
    assert result["hits"] == 2 and result["misses"] == 1
    assert result["auto_precision"] == result["false_positive_rate"] == 0.5
    assert result["helpful_rate"] == 1 and result["reference_reads"] == 3
    assert result["failed"] == result["unlabeled"] == result["inline"] == 1
    assert result["turn_input_tokens"] == 180
    assert score(rows, {})["helpful_rate"] is None
    with pytest.raises(ValueError):
        score(rows + rows, labels)


def test_old_codex_thread_rotates_once_for_new_dynamic_tools(tmp_path):
    observed = []

    def run(**kw):
        tools = kw["on_permission_request"].project_tools
        observed.append((kw["provider_session_id"], "read_skill" in {s["name"] for s in tools.specs()}))
        native = kw["provider_session_id"] or f"native-{len(observed)}"
        kw["on_session_id"](native)
        return HeadlessTurnResult(True, "completed", "codex-headless", kw["thread_id"], native, "ok", [], {})

    agent = KanbanHeadlessAgent(state_dir=tmp_path / "runtime", project_root=tmp_path,
                                backends={"codex-headless": SimpleNamespace(available=lambda: True, run_turn=run)})
    for i, main in enumerate((False, True, True)):
        result = agent.run_turn(backend="codex-headless", message="Hello", permission_profile="read_only",
                                thread_key="same", context={"turn_id": str(i), "process_run_id": str(i),
                                                            "operation_kind": "kanban_turn", "main_agent": main})
        assert result.ok
    assert observed == [("", False), ("", True), ("native-2", True)]


def test_index_budget_and_bad_overrides(tmp_path):
    for i in range(60):
        write_method(tmp_path, f"case-{i}", directory="yoke")
    (tmp_path / "skills/case-0/scripts").mkdir(parents=True)
    skills = methods(tmp_path)
    assert skills.methods["case-0"].folder.parent == tmp_path / "yoke"
    assert len(skills.guidance.encode()) < 3600
    assert len(skills.indexed) < len(skills.rows)
    assert len(json.loads(skills.execute("list_skills", {})[1])) == 61
    write_method(tmp_path, "living-scenarios", body="x" * 65536)
    stats = methods(tmp_path, "living-scenarios")
    assert stats.denied == 1 and stats.reads == []
    assert "unavailable" in stats.guidance and BODY not in stats.guidance
