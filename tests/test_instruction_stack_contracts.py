"""Cross-provider instruction-stack drift guards."""

import os
import re
import subprocess
from pathlib import Path

from zf.core.agents_md import extract_managed_block, render_canonical_block
from zf.core.skills import read_skill_metadata

ROOT = Path(__file__).resolve().parents[1]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def test_root_agents_routes_authority_and_scopes_worker_protocol() -> None:
    text = _read("AGENTS.md")

    assert "142-layered-runtime-authority-and-orchestration-modes.md" in text
    assert "src/zf/runtime/orchestrator.py" in text
    assert "Without that marker, do not" in text
    assert "Kernel `Orchestrator`" in text
    assert "configured `orchestrator` role agent" in text
    guidance = text.partition("<!-- ZF:START -->")[0]
    assert "skip all optional skills" in guidance
    assert "required and explicitly requested skills" in guidance
    assert extract_managed_block(text) == render_canonical_block().strip()
    assert "Skills, workdirs, lockfiles" not in text
    assert "Web, Kanban, Feishu" not in text
    assert "kernel truth" not in text
    assert "truth files" not in text


def test_instruction_routes_resolve_in_a_fresh_checkout() -> None:
    entrypoints = ("AGENTS.md", "CLAUDE.md")
    rules = (".claude/rules/code.md", ".claude/rules/backlogs.md", ".claude/rules/docs.md")
    for entrypoint in entrypoints:
        for rule in rules:
            assert f"]({rule})" in _read(entrypoint)
    for source in (*entrypoints, *rules, ".claude/commands/audit-backlogs.md"):
        for path in re.findall(r"\]\((?!https?://)([^)#]+)\)", _read(source)):
            assert (ROOT / source).parent.joinpath(path).is_file(), (source, path)


def test_claude_imports_the_same_verification_policy_as_codex() -> None:
    claude = _read("CLAUDE.md")
    code = _read(".claude/rules/code.md")
    assert claude.startswith("@AGENTS.md")
    assert ".claude/rules/code.md" in claude
    assert "uv sync --extra dev --extra web" in code
    for command in ("plan", "run"):
        assert f"scripts/dev-verify.py {command} --base <ref>" in code
    assert "--base HEAD" in code
    assert "uv run pytest -q --no-cov" in code
    for text in (_read("AGENTS.md"), claude, code):
        assert "--base dev" not in text
        assert "pytest -n" not in text
        assert "runtime state: `.zf/`" not in text


def test_path_rules_do_not_restore_retired_operations() -> None:
    code = _read(".claude/rules/code.md")
    backlogs = _read(".claude/rules/backlogs.md")
    docs = _read(".claude/rules/docs.md")

    assert "caller-level test" in code
    assert "git mv backlogs/" not in backlogs
    assert "mv backlogs/" in backlogs
    assert "git add -- tasks/active/" in backlogs
    assert "YYYY-MM-DD-HHMM-approved-<slug>.md" in backlogs
    assert "tasks/done/" in backlogs
    audit = _read(".claude/commands/audit-backlogs.md")
    assert "git merge-base --is-ancestor" in audit
    for text in (backlogs, audit):
        assert "done UNCOMMITTED" not in text
        assert "> 实现 commit: <short-sha> <subject>" in text
    assert "一旦立项,整个文件 `git mv`" not in backlogs
    assert "docs/spec/approved/" in docs
    assert "00..99" not in docs
    assert "2 位数字前缀" not in docs
    assert "docs/design/NN-" not in docs
    assert "canonical-current" in docs


def test_git_only_exposes_approved_planning_files(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, env=env, text=True)

    git("init", "--quiet")
    (tmp_path / ".gitignore").write_text(_read(".gitignore"), encoding="utf-8")
    public = (
        "tasks/active/2026-12-12-0015-approved-fix.md",
        "tasks/done/2026-12-12-0015-approved-fix.md",
        "docs/spec/approved/fix.md",
    )
    private = (
        "backlogs/2026-12-12-0015-fix.md",
        "tasks/2026-12-12-0015-fix.md",
        "tasks/active/2026-12-12-0015-fix.md",
        "tasks/done/2026-12-12-0015-fix.md",
        "tasks/active/approved-fix.md",
        "tasks/active/abcd-xx-xx-xxxx-approved-fix.md",
        "docs/spec/fix.md",
        "docs/spec/approved/notes.txt",
        "docs/spec/approved/local/draft.md",
    )
    for name in (*public, *private):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    assert set(git("check-ignore", "--", *public, *private).splitlines()) == set(private)
    git("add", "--dry-run", "--", *public)
    assert not git("ls-files")


def test_zf_cr_canonical_and_provider_copies_match() -> None:
    canonical = (ROOT / "skills/zf-cr/SKILL.md").read_bytes()
    codex = (ROOT / ".codex/skills/zf-cr/SKILL.md").read_bytes()
    claude = (ROOT / ".claude/skills/zf-cr/SKILL.md").read_bytes()

    assert canonical == codex == claude
    text = canonical.decode("utf-8")
    assert "142-layered-runtime-authority-and-orchestration-modes.md" in text
    assert "doc 44 is only a historical scoring snapshot" in text
    assert "skills, workdirs, lockfiles" not in text


def test_closeout_skill_provider_copies_match_canonical() -> None:
    for skill in (
        "zf-backlog-batch-closeout",
        "zf-harness-commit-push",
    ):
        canonical = (ROOT / "skills" / skill / "SKILL.md").read_bytes()
        claude = (
            ROOT / ".claude" / "skills" / skill / "SKILL.md"
        ).read_bytes()
        codex = (ROOT / ".codex" / "skills" / skill / "SKILL.md").read_bytes()

        assert canonical == claude == codex, skill


def test_plan_task_map_skill_requires_first_pass_mechanical_closure() -> None:
    text = _read("skills/zf-yoke-planner-role-context/SKILL.md")

    assert "Mechanical Closure Before Output" in text
    assert "`verification_command_ids` must exactly equal" in text
    assert "same canonical command registry" in text
    assert "compare both directions" in text
    assert "briefing provides a local validator" in text
    assert "the final files" in text
    assert "Do not invent a" in text
    assert "validator command" in text
    assert "Default to exactly one Task Map producer" in text
    assert "do not add a descriptor" in text.lower()
    assert "A `reference_only` row" in text
    assert "`acceptance_ids: []`" in text
    assert "`verification_read_paths` at the **task object level**" in text
    assert "Do not place" in text
    assert "`verification_read_paths` inside `validation`" in text
    assert "rewrite an" in text
    assert "owner-provided verification command" in text


def test_plan_critic_skill_defers_mechanical_port_closure_to_kernel() -> None:
    text = _read("skills/zf-yoke-critic-role-context/SKILL.md")

    assert "pre-submit validator" in text
    assert "Kernel-derived" in text
    assert "goal_claim_set" in text
    assert "planning_result" in text
    assert "Issue Flow adapts `requirement_spec` to" in text
    assert "`issue_spec`" in text
    assert "Never ask the plan author to duplicate those ports in `plan_ports`" in text
    assert "Planner" not in text
    assert "readiness vs execution" in text
    assert "zf-browser-e2e-contract" in text
    assert "Keep command registry owners, writer" in text
    assert "path owners, and verification tiers distinct" in text
    assert "candidate_verify" in text
    assert "never block upstream `task_verify`" in text
    assert "definition wave is not its execution time" in text
    assert "verification_read_paths" in text
    assert "Reject" in text
    assert "only for unowned paths, overlapping writable scopes, or broken dependency order" in text


def test_browser_planning_contract_keeps_future_evidence_out_of_blockers() -> None:
    browser = _read("skills/zf-browser-e2e-contract/SKILL.md")
    planner = _read("skills/zf-yoke-planner-role-context/SKILL.md")
    synthesizer = _read("skills/zf-channel-discussion-synthesizer/SKILL.md")

    assert "Planning readiness is not execution success" in browser
    assert "future evidence has not been generated" in planner
    assert "Plan readiness vs execution evidence" in planner
    assert "实施前截图/trace 尚不存在不构成 readiness blocker" in synthesizer
    assert "canonical `acceptance_ids`" in synthesizer
    assert "瞬时状态只写入 `readiness`" in synthesizer
    assert (
        read_skill_metadata(
            ROOT / "skills/zf-yoke-planner-role-context/SKILL.md",
            expected_name="zf-yoke-planner-role-context",
        ).dependencies
        == ()
    )
    assert "zf-browser-e2e-contract" in read_skill_metadata(
        ROOT / "skills/zf-channel-discussion-synthesizer/SKILL.md",
        expected_name="zf-channel-discussion-synthesizer",
    ).dependencies
    assert "owner-facing origin" in browser
    assert "window.isSecureContext" in browser
    assert "crypto.subtle" in browser
    assert "`skills_required` is the Planner-owned" in planner
    assert "`stage_skills_required`" in planner and "acceptance_review" in planner
    assert "yoke/" in _read("AGENTS.md") and "yoke/" in _read(".claude/rules/code.md")
