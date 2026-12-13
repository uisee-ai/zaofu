"""Contracts for the worktree-local development verification planner."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev-verify.py"
SPEC = importlib.util.spec_from_file_location("zf_dev_verify", SCRIPT)
assert SPEC and SPEC.loader
dev_verify = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = dev_verify
SPEC.loader.exec_module(dev_verify)


@pytest.fixture
def mini_repo(tmp_path: Path) -> Path:
    (tmp_path / "src" / "zf").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "zf" / "__init__.py").write_text("")
    (tmp_path / "src" / "zf" / "leaf.py").write_text("VALUE = 1\n")
    (tmp_path / "src" / "zf" / "caller.py").write_text(
        "from zf.leaf import VALUE\n",
    )
    (tmp_path / "src" / "zf" / "untested.py").write_text("VALUE = 2\n")
    (tmp_path / "tests" / "test_leaf.py").write_text(
        "from zf.leaf import VALUE\n\ndef test_leaf(): assert VALUE == 1\n",
    )
    (tmp_path / "tests" / "test_caller.py").write_text(
        "from zf.caller import VALUE\n\ndef test_caller(): assert VALUE == 1\n",
    )
    (tmp_path / "tests" / "support.py").write_text("VALUE = 3\n")
    (tmp_path / "tests" / "test_support_user.py").write_text(
        "from tests.support import VALUE\n"
        "\ndef test_support(): assert VALUE == 3\n",
    )
    return tmp_path


def test_leaf_change_selects_direct_test_and_direct_caller_test(
    mini_repo: Path,
) -> None:
    plan = dev_verify.build_plan(mini_repo, ["src/zf/leaf.py"])

    assert plan.errors == []
    assert plan.selected_tests == [
        "tests/test_caller.py",
        "tests/test_leaf.py",
    ]
    assert plan.steps[0].tier == "deterministic"


def test_unmapped_source_change_fails_closed(mini_repo: Path) -> None:
    plan = dev_verify.build_plan(mini_repo, ["src/zf/untested.py"])

    assert any("unmapped Python change" in error for error in plan.errors)


def test_test_support_change_selects_importing_test(mini_repo: Path) -> None:
    plan = dev_verify.build_plan(mini_repo, ["tests/support.py"])

    assert plan.errors == []
    assert plan.selected_tests == ["tests/test_support_user.py"]


def test_explicit_test_is_the_operator_escape_hatch(mini_repo: Path) -> None:
    plan = dev_verify.build_plan(
        mini_repo,
        ["src/zf/untested.py"],
        explicit_tests=["tests/test_leaf.py"],
    )

    assert plan.errors == []
    assert plan.selected_tests == ["tests/test_leaf.py"]


def test_docs_only_plan_uses_instruction_contract_without_backend_full() -> None:
    plan = dev_verify.build_plan(ROOT, ["AGENTS.md"])

    assert plan.errors == []
    assert plan.domains == ["docs"]
    assert plan.selected_tests == ["tests/test_instruction_stack_contracts.py"]
    assert plan.broad_python is False
    assert all("tests" not in step.command for step in plan.steps)


def test_large_impact_closure_does_not_select_unrelated_tests(mini_repo: Path) -> None:
    impacted = []
    for index in range(81):
        name = f"tests/test_impacted_{index}.py"
        (mini_repo / name).write_text("from zf.leaf import VALUE\n")
        impacted.append(name)
    (mini_repo / "tests/test_unrelated.py").write_text("def test_other(): pass\n")

    plan = dev_verify.build_plan(mini_repo, ["src/zf/leaf.py"])

    assert not plan.errors
    command = next(step.command for step in plan.steps if step.id == "python-deterministic")
    assert set(impacted) <= set(command)
    assert "tests/test_leaf.py" in command
    assert "tests/test_caller.py" in command
    assert "tests" not in command
    assert "tests/test_unrelated.py" not in command


def test_web_only_plan_stays_out_of_backend_pytest() -> None:
    plan = dev_verify.build_plan(
        ROOT,
        ["web/src/components/channel/ChannelPage.tsx"],
    )

    assert plan.errors == []
    assert plan.selected_tests == []
    assert [step.id for step in plan.steps] == ["web-typecheck", "web-unit"]


def test_orchestrator_change_adds_contract_and_flow_smoke() -> None:
    plan = dev_verify.build_plan(
        ROOT,
        ["src/zf/runtime/orchestrator_lifecycle.py"],
        explicit_tests=["tests/test_orchestrator_lifecycle_handlers.py"],
        parallel=False,
    )

    ids = {step.id for step in plan.steps}
    assert {"python-deterministic", "premerge-sentinels", "flow-smoke"} <= ids


def test_provider_change_never_auto_runs_real_provider() -> None:
    plan = dev_verify.build_plan(
        ROOT,
        ["src/zf/runtime/backend.py"],
        explicit_tests=["tests/test_backend_adapters.py"],
        parallel=False,
    )

    provider = next(step for step in plan.steps if step.id == "real-provider")
    assert provider.tier == "real_provider"
    assert provider.automatic is False
    assert provider.command == ()


def test_shared_boundary_adds_premerge_sentinel() -> None:
    plan = dev_verify.build_plan(
        ROOT,
        ["src/zf/core/events/known_types.py"],
        explicit_tests=["tests/test_event_contracts.py"],
        parallel=False,
    )

    assert any(step.id == "premerge-sentinels" for step in plan.steps)


def test_missing_explicit_test_is_rejected(mini_repo: Path) -> None:
    plan = dev_verify.build_plan(
        mini_repo,
        ["src/zf/untested.py"],
        explicit_tests=["tests/test_missing.py"],
    )

    assert any("explicit test path does not exist" in error for error in plan.errors)


def test_changed_file_discovery_includes_commit_and_worktree_changes(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / "tracked.py").write_text("old\n")
    subprocess.run(["git", "add", "tracked.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(["git", "branch", "target"], cwd=tmp_path, check=True)
    (tmp_path / "tracked.py").write_text("new\n")
    subprocess.run(["git", "commit", "-qm", "batch", "--", "tracked.py"], cwd=tmp_path, check=True)
    (tmp_path / "new.py").write_text("new\n")

    assert dev_verify.discover_changed_files(tmp_path, base) == [
        "new.py",
        "tracked.py",
    ]
    assert dev_verify.discover_changed_files(tmp_path, "HEAD") == ["new.py"]
    scope = dev_verify.comparison_scope(tmp_path, "target")
    assert scope["target"] == scope["merge_base"] == base != scope["head"]
    assert dev_verify._changed_since(tmp_path, scope) == ["new.py", "tracked.py"]
    # A concurrent commit must not cause the staged change to disappear.
    local = dev_verify.comparison_scope(tmp_path, "HEAD")
    subprocess.run(["git", "add", "--", "new.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "next", "--", "new.py"], cwd=tmp_path, check=True)
    assert dev_verify._changed_since(tmp_path, local) == ["new.py"]
    with pytest.raises(RuntimeError):
        dev_verify.comparison_scope(tmp_path, "missing-branch")


def test_plan_identifies_comparison_source(capsys):
    assert dev_verify.main(["plan", "--paths", "AGENTS.md", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert "--paths" in plan["comparison"]["reason"]
    assert plan["changed_files"] == ["AGENTS.md"]
    with pytest.raises(SystemExit):
        dev_verify.main(["plan", "--paths", "AGENTS.md", "--base", "HEAD"])


def test_changed_file_discovery_keeps_deleted_paths(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / "deleted.py").write_text("old\n")
    subprocess.run(["git", "add", "deleted.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
    (tmp_path / "deleted.py").unlink()

    assert dev_verify.discover_changed_files(tmp_path) == ["deleted.py"]


def test_plan_json_is_versioned() -> None:
    plan = dev_verify.build_plan(ROOT, ["AGENTS.md"])

    payload = plan.to_dict()
    assert payload["schema_version"] == "zf-dev-verification-plan.v1"
    assert payload["steps"][0]["command"]


def test_json_run_captures_step_output(capsys: pytest.CaptureFixture[str]) -> None:
    plan = dev_verify.VerificationPlan(
        root=str(ROOT),
        changed_files=["AGENTS.md"],
        domains=["docs"],
        selected_tests=[],
        steps=[
            dev_verify.VerificationStep(
                id="probe",
                tier="deterministic",
                command=(sys.executable, "-c", "print('receipt-probe')"),
            ),
        ],
    )

    code, receipt = dev_verify.run_plan(plan, capture_output=True)

    assert code == 0
    assert receipt["results"][0]["stdout"] == "receipt-probe\n"
    assert capsys.readouterr().out == ""
    json.dumps(receipt)


def test_skipped_tier_is_recorded_without_execution(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    plan = dev_verify.VerificationPlan(
        root=str(ROOT),
        changed_files=["web/package.json"],
        domains=["web_ui"],
        selected_tests=[],
        steps=[
            dev_verify.VerificationStep(
                id="web-probe",
                tier="web",
                command=(
                    sys.executable,
                    "-c",
                    f"from pathlib import Path; Path({str(marker)!r}).touch()",
                ),
            ),
        ],
    )

    code, receipt = dev_verify.run_plan(
        plan,
        capture_output=True,
        skip_tiers=frozenset({"web"}),
    )

    assert code == 0
    assert marker.exists() is False
    assert receipt["results"] == [
        {
            "id": "web-probe",
            "tier": "web",
            "status": "not_run",
            "reason": "excluded by --skip-tier",
        }
    ]


def test_runner_contracts_are_worktree_relative() -> None:
    premerge = (ROOT / "scripts" / "dev-premerge-gate.sh").read_text()
    smoke = (ROOT / "scripts" / "run-flow-smoke.sh").read_text()

    assert "/path/to/zaofu/.venv" not in premerge
    assert "--no-cov" in smoke


def test_ci_uses_current_controller_and_skips_provider_auth() -> None:
    manifest = ROOT / ".gitlab-ci.yml"
    if not manifest.is_file():
        pytest.skip("Optional GitLab CI manifest is absent from this checkout")
    pipeline = manifest.read_text()

    assert "examples/safe-team.yaml" not in pipeline
    assert "examples/prod/controller/prd-light-v3.yaml" in pipeline
    assert "--skip-provider-auth" in pipeline
    assert "scripts/dev-verify.py run" in pipeline
    assert "--skip-tier web" in pipeline


def test_registered_test_tiers_cover_non_deterministic_modes() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text()

    for marker in ("host:", "mock_e2e:", "real_provider:", "serial:"):
        assert marker in pyproject
    assert "not host and not real_provider" in pyproject


@pytest.mark.parametrize("support", [
    "tests/e2e/intake_live_validation.py",
    "tests/e2e/intake_live_acceptance.py",
    "tests/e2e/fixtures/intake-live/issue/counter.py",
    "tests/e2e/fixtures/intake-live/semantic/auth.py",
    "tests/e2e/fixtures/intake-live/semantic/orders.py",
])
def test_dynamically_loaded_intake_support_selects_behavior_tests(mini_repo, support):
    path = mini_repo / support
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# loaded by file path, not Python import\n")
    test = mini_repo / "tests/test_intake_live_validation.py"
    test.write_text("def test_fixture_contract(): pass\n")
    plan = dev_verify.build_plan(mini_repo, [support])
    assert plan.errors == []
    assert "tests/test_intake_live_validation.py" in plan.selected_tests


def test_missing_dynamic_consumer_does_not_count_as_coverage(mini_repo):
    plan = dev_verify.build_plan(mini_repo, ["tests/e2e/intake_live_acceptance.py"])
    assert any("unmapped Python change" in error for error in plan.errors)


@pytest.mark.parametrize("fixture", [
    "tests/e2e/fixtures/intake-live/issue/test_counter.py",
    "tests/e2e/fixtures/intake-live/semantic/test_behavior.py",
])
def test_seeded_product_tests_select_their_oracle_consumer(mini_repo, fixture):
    path = mini_repo / fixture
    path.parent.mkdir(parents=True)
    path.write_text("def test_seed_is_intentionally_red(): assert False\n")
    consumer = mini_repo / "tests/test_intake_live_validation.py"
    consumer.write_text("def test_fixture_oracle(): pass\n")
    plan = dev_verify.build_plan(mini_repo, [fixture])
    assert plan.errors == []
    assert fixture not in plan.selected_tests
    assert "tests/test_intake_live_validation.py" in plan.selected_tests


def test_unknown_seed_test_is_unmapped_instead_of_executable(mini_repo):
    path = "tests/e2e/fixtures/new-product/test_bug.py"
    fixture = mini_repo / path
    fixture.parent.mkdir(parents=True)
    fixture.write_text("def test_seed_bug(): assert False\n")
    plan = dev_verify.build_plan(mini_repo, [path])
    assert path not in plan.selected_tests
    assert any("unmapped Python change" in error for error in plan.errors)

@pytest.mark.parametrize("available", [False, True])
def test_changed_skill_plans_native_compatibility_check(mini_repo, monkeypatch, available):
    skill = mini_repo / "skills/demo/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\n---\n")
    monkeypatch.setattr(dev_verify.shutil, "which", lambda name: f"/bin/{name}" if available else None)
    plan = dev_verify.build_plan(mini_repo, ["skills/demo/SKILL.md"])
    check = next(s for s in plan.steps if s.id == "skill-harness-compatibility")
    assert check.automatic is available
    assert check.command[-2:] == ("--changed-skill", "demo")


def test_run_cli_isolates_assigned_project_and_host_for_every_automatic_step(tmp_path):
    import hashlib
    import os
    import shutil
    import textwrap

    # Both projects and all endpoints are disposable. No real unit, server, or account is started.
    checkout, assigned = tmp_path / "qa", tmp_path / "assigned"
    for repo, state in ((checkout, "qa-state"), (assigned, "live-state")):
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "zf.yaml").write_text(f'version: "1.0"\nproject:\n  name: fixture\n  state_dir: {state}\n')
        (repo / state).mkdir()
    live = assigned / "live-state" / "events.jsonl"
    live.write_bytes(b"disposable-owner-canary\n")
    before = hashlib.sha256(live.read_bytes()).hexdigest()
    for sub in ("scripts", "examples", "tests"):
        (checkout / sub).mkdir()
    (checkout / "src").symlink_to(ROOT / "src", target_is_directory=True)
    runner = checkout / "scripts/dev-verify.py"
    shutil.copy2(SCRIPT, runner)
    (checkout / "examples/test.yaml").touch()
    (assigned / "bin").mkdir()
    env = {**os.environ, "ZF_PROJECT_ROOT": str(assigned), "ZF_STATE_DIR": str(live.parent),
           "ZF_HOST_SUPERVISOR_UNIT": "zf-disposable.service", "ZF_ROLE_INSTANCE": "worker-fixture",
           "ZF_CLI_CMD": str(assigned / "bin/zf"), "ZF_WORKFLOW_ACTION_TOKEN": "fixture-only",
           "ZF_RESULT_SUBMIT_TOKEN_FILE": str(assigned / "fixture-token"), "TMUX_TMPDIR": str(assigned),
           "TMUX": str(assigned / "socket,1,0"), "TMUX_PANE": "%123",
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={assigned}/bus", "XDG_RUNTIME_DIR": str(assigned),
           "CODEX_HOME": str(assigned / "codex"), "HOME": str(assigned), "PYTHONPATH": str(ROOT / "src"),
           "PATH": str(assigned / "bin") + os.pathsep + os.environ["PATH"]}
    resolve = ("from zf.core.config.project_context import resolve_project_context; "
               "print(resolve_project_context(require_config=True).state_dir)")
    # Reproduce the old default propagating the assigned destination even from the other checkout.
    assert subprocess.check_output([sys.executable, "-c", resolve], cwd=checkout, env=env, text=True).strip() == str(live.parent)
    probe = checkout / "probe.py"
    probe.write_text(textwrap.dedent(f"""
        import json, os, subprocess, sys
        from pathlib import Path
        from zf.core.events import EventLog, ZfEvent
        from zf.runtime.tmux import tmux_env
        root = Path(__file__).resolve().parent
        assigned = Path({str(assigned)!r})
        state = Path(subprocess.check_output([sys.executable, "-c", {resolve!r}], cwd=root, text=True).strip())
        assert state == root / "qa-state"
        assert not any(key.startswith("ZF_") for key in os.environ if key != "ZF_WORKSPACE_HOME")
        assert not any(key in os.environ for key in ("TMUX", "TMUX_PANE", "CODEX_HOME"))
        assert str(assigned / "bin") not in os.get_exec_path()
        private = Path(tmux_env()["TMUX_TMPDIR"])
        assert private.is_dir() and private != assigned and private == Path(os.environ["XDG_RUNTIME_DIR"])
        assert os.environ["DBUS_SESSION_BUS_ADDRESS"] == f"unix:path={{private}}/bus"
        assert not (private / "bus").exists() and Path.home() != assigned
        tier = sys.argv[1]
        EventLog(state / "events.jsonl").append(ZfEvent(type="probe.received", actor="fixture", payload={{"tier": tier}}))
        (root / (tier + ".json")).write_text(json.dumps({{"state": str(state), "socket_dir": str(private)}}))
    """))
    (checkout / "tests/test_probe.py").write_text(
        "import subprocess, sys\ndef test_probe():\n    subprocess.run([sys.executable, 'probe.py', 'pytest'], check=True)\n"
    )
    for script, tier in (("dev-premerge-gate.sh", "contract"), ("run-flow-smoke.sh", "mock")):
        (checkout / "scripts" / script).write_text(f"exec '{sys.executable}' probe.py {tier}\n")
    # Load the repo's real pytest entry guard under the disposable checkout.
    # A later tier can collect tests after the first tier wrote its fixture ledger.
    shutil.copy2(ROOT / "tests/conftest.py", checkout / "tests/fixture_guard.py")
    (checkout / "tests/conftest.py").write_text("from fixture_guard import pytest_configure\n")
    (checkout / "tests/test_later.py").write_text(
        "from pathlib import Path\ndef test_later():\n    assert Path('qa-state/events.jsonl').is_file()\n"
    )
    gate = checkout / "scripts/dev-premerge-gate.sh"
    gate.write_text(f"'{sys.executable}' -m pytest tests/test_later.py -q --no-cov || exit $?\n" + gate.read_text())
    args = [sys.executable, str(runner), "run", "--no-parallel", "--json", "--paths", "examples/test.yaml",
            "--tests", "tests/test_probe.py"]
    result = subprocess.run(args, cwd=assigned, env=env, text=True, capture_output=True)
    assert result.returncode == 0, (result.stdout, result.stderr)
    receipt = json.loads(result.stdout)
    assert [r["id"] for r in receipt["results"]] == ["python-deterministic", "premerge-sentinels", "flow-smoke"]
    for tier in ("pytest", "contract", "mock"):
        actual = json.loads((checkout / f"{tier}.json").read_text())
        assert actual["state"] == str(checkout / "qa-state") and not Path(actual["socket_dir"]).exists()
    assert hashlib.sha256(live.read_bytes()).hexdigest() == before
    assert len((checkout / "qa-state/events.jsonl").read_text().splitlines()) == 3

    # A checkout with its own explicitly assigned ledger cannot safely serve as the QA cwd.
    clean = {k: v for k, v in env.items() if k not in {"ZF_PROJECT_ROOT", "ZF_STATE_DIR"}}
    for authority in ({"ZF_PROJECT_ROOT": str(checkout), "ZF_STATE_DIR": "qa-state"},
                      {"ZF_PROJECT_ROOT": str(checkout)}, {}):
        refused = subprocess.run(args, cwd=assigned, env={**clean, **authority}, text=True, capture_output=True)
        assert refused.returncode == 2 and json.loads(refused.stdout)["status"] == "isolation_failed"
    alias = checkout / "remote-state"
    alias.symlink_to(live.parent, target_is_directory=True)
    config = checkout / "zf.yaml"
    config.write_text(config.read_text().replace("qa-state", "remote-state"))
    refused = subprocess.run(args, cwd=assigned, env=env, text=True, capture_output=True)
    assert refused.returncode == 2 and json.loads(refused.stdout)["status"] == "isolation_failed"
    # Under the caller's environment the local config selects an empty directory.
    # The automatic process strips that variable and would follow the alias to the owner's ledger.
    config.write_text(config.read_text().replace("remote-state", "${QA_PATH_CANARY:-remote-state}"))
    redirected = {**clean, "QA_PATH_CANARY": str(checkout / "unused")}
    refused = subprocess.run(args, cwd=checkout, env=redirected, text=True, capture_output=True)
    assert refused.returncode == 2 and json.loads(refused.stdout)["status"] == "isolation_failed"
    assert hashlib.sha256(live.read_bytes()).hexdigest() == before
    assert len((checkout / "qa-state/events.jsonl").read_text().splitlines()) == 3


@pytest.mark.parametrize("authority", ["absolute", "relative", "root_only", "local", "state_only", "archive"])
def test_direct_pytest_rejects_reachable_runtime_before_collection(tmp_path, authority):
    state = tmp_path / "runtime/state"
    state.mkdir(parents=True)
    (tmp_path / "zf.yaml").write_text('version: "1.0"\nproject: {name: guard, state_dir: runtime/state}\n')
    ledger = state / "events.jsonl"
    if authority == "archive":
        ledger = state / "events/2026-11-26.jsonl"
        ledger.parent.mkdir()
    ledger.write_text("fixture ledger sentinel\n")
    env = {k: v for k, v in os.environ.items() if k not in {"ZF_PROJECT_ROOT", "ZF_STATE_DIR"}}
    cwd = ROOT
    if authority in {"absolute", "relative", "root_only"}:
        env["ZF_PROJECT_ROOT"] = str(tmp_path)
        if authority != "root_only":
            env["ZF_STATE_DIR"] = str(state) if authority == "absolute" else "runtime/state"
    else:
        cwd = tmp_path
        if authority == "state_only":
            env["ZF_STATE_DIR"] = str(tmp_path / "unused")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "--no-cov", "-q", str(ROOT / "tests/test_dev_verify.py")],
        cwd=cwd, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 4, result
    assert "assigned runtime" in result.stderr
    assert ledger.read_text() == "fixture ledger sentinel\n"


def test_plan_works_without_installed_zf_or_site_packages():
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), "plan", "--paths", "tests/test_dev_verify.py",
         "--no-parallel", "--json"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "tests/test_dev_verify.py" in json.loads(result.stdout)["selected_tests"]


def test_clean_checkout_receipt_does_not_grant_another_checkout_or_survive_the_invocation(tmp_path, monkeypatch):
    import tempfile
    from zf.core.config.qa_state import certified_checkout_state

    checkout, state = tmp_path / "checkout", tmp_path / "scratch/state"
    with tempfile.TemporaryDirectory(prefix="zf-qa-", dir="/tmp") as directory:
        home, runtime = Path(directory) / "home", Path(directory) / "run"
        runtime.mkdir()
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        (runtime / "clean-checkout.json").write_text(json.dumps({"checkout": str(checkout), "state_dir": str(state)}))
        assert certified_checkout_state(checkout) == state
        assert certified_checkout_state(tmp_path / "second") is None
    assert certified_checkout_state(checkout) is None
