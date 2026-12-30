"""A supervised repair can be tested without ever applying it to the running checkout."""

from types import SimpleNamespace

import pytest

from tests.test_self_repair_runner import _git, _repair_process_events, _repair_worktree, _writer
from zf.cli.validate import _unattended_autonomy_enabled
from zf.core.config.schema import ZfConfig
from zf.runtime import run_manager as rm
from zf.runtime.self_repair_runner import CLOSEOUT_REQUIRED, emit_self_repair_closeouts


def supervised():
    config = ZfConfig()
    trigger = config.autoresearch.trigger_policy
    trigger.enabled = True
    trigger.mode = "supervised"
    trigger.repair_mode = "bounded_repair"
    policy = config.runtime.run_manager.source_repair
    policy.enabled = policy.publish_candidate = True
    policy.apply_policy = "proposal_only"
    return config


def test_unattended_owner_gate_remains_for_apply_and_continuous_modes():
    cfg = supervised()
    assert not _unattended_autonomy_enabled(cfg)
    for target, key, value in [
        (cfg.autoresearch.trigger_policy, "mode", "continuous"),
        (cfg.autoresearch.trigger_policy, "enabled", False),
        (cfg.autoresearch.trigger_policy, "repair_mode", "proposal_only"),
        (cfg.runtime.run_manager.source_repair, "apply_policy", "verified_checkpoint_apply"),
        (cfg.runtime.run_manager.source_repair, "publish_candidate", False),
    ]:
        original = getattr(target, key)
        setattr(target, key, value)
        assert _unattended_autonomy_enabled(cfg)
        setattr(target, key, original)


@pytest.mark.parametrize("fault", ["", "failing_test", "disabled", "no_publish", "out_of_scope"])
def test_repair_runs_checks_on_private_commit_and_never_auto_applies(tmp_path, monkeypatch, fault):
    root, worktree, _ = _repair_worktree(tmp_path)
    config = supervised()
    policy = config.runtime.run_manager.source_repair
    policy.enabled = fault != "disabled"
    policy.publish_candidate = fault != "no_publish"
    monkeypatch.setattr("zf.core.config.project_context.resolve_project_context",
                        lambda **kwargs: SimpleNamespace(config=config))
    monkeypatch.setattr("zf.runtime.self_repair_runner.harness_root", lambda *args: root)
    # Install a tiny impact runner in the baseline. Both steps execute in the candidate checkout.
    (root / "scripts").mkdir()
    (root / "scripts/dev-verify.py").write_text(
        "import sys, pathlib\n"
        "assert sys.argv[1] in ('plan', 'run')\n"
        "if sys.argv[1] == 'run':\n"
        "    assert pathlib.Path('src/zf/fix.py').read_text().strip() == 'ok = True'\n"
    )
    _git(root, "add", "--", "scripts/dev-verify.py")
    _git(root, "commit", "-qm", "test: add impact runner", "--", "scripts/dev-verify.py")
    base = _git(root, "rev-parse", "HEAD")
    _git(worktree, "merge", "--ff-only", base)
    state = tmp_path / "state"
    state.mkdir()
    log, writer = _writer(state)
    dispatched, spawned = _repair_process_events(state, worktree=worktree, base_commit=base,
                                                status="completed", returncode=0)
    dispatched.payload["branch"] = "self-repair/test"
    (worktree / "src/zf").mkdir(parents=True)
    (worktree / "src/zf/fix.py").write_text("ok = False\n" if fault == "failing_test" else "ok = True\n")
    if fault == "out_of_scope":
        (worktree / "README.md").write_text("unapproved change")
    writer.append(dispatched)
    writer.append(spawned)
    count = emit_self_repair_closeouts(log.read_all(), writer, root=str(root))
    assert _git(root, "rev-parse", "HEAD") == base
    if fault in {"disabled", "no_publish", "out_of_scope"}:
        assert count == 0 and not any(e.type == CLOSEOUT_REQUIRED for e in log.read_all())
        return
    assert count == 1
    assert emit_self_repair_closeouts(log.read_all(), writer, root=str(root)) == 0
    closeout, = [e for e in log.read_all() if e.type == CLOSEOUT_REQUIRED]
    assert closeout.payload["auto_merge"] is False
    assert closeout.payload["operator_approval_required"] is True
    candidate = closeout.payload["source_commit"]
    assert candidate != base and _git(worktree, "rev-parse", "HEAD") == candidate
    rm.run_manager_tick(state_dir=state, writer=writer, config=config, event_log=log, spawn_repairs=False,
                        action_filter={"repair-closeout-validate"})
    events = log.read_all()
    queue = rm.build_repair_merge_queue(events)
    item, = queue["items"]
    assert item["validation"]["status"] == ("failed" if fault else "passed"), item["validation"]
    result = item["validation"]["result"]
    assert [r["kind"] for r in result["results"]][-2:] == ["impact_plan", "impact_run"]
    if not fault:
        assert result["tested_candidate"]["source_commit"] == candidate
        assert item["next_allowed_action"] == "operator_merge_or_reject"
    assert item["apply_candidate"]["decision"] == "human_approval_required"
    assert item["apply_candidate"]["approval_token"]
    assert not rm._pending_repair_apply_actions(queue, events, config=config)
    policy.apply_policy = "verified_checkpoint_apply"
    assert not rm._pending_repair_apply_actions(queue, events, config=config)
    followups = rm._pending_repair_validation_actions(queue, events)
    assert [row["action"] for row in followups] == (["diagnose-attention"] if fault else [])
    assert _git(root, "rev-parse", "HEAD") == base
    assert not any(e.type in {"run.manager.repair.merge.merged", "task.done"} for e in events)


@pytest.mark.parametrize("spawn", [False, True])
def test_supervised_repair_contract_pins_owner_approval_at_dispatch(tmp_path, monkeypatch, spawn):
    from unittest.mock import MagicMock, patch
    from tests.test_self_repair_runner import _dispatch_requested
    from zf.runtime.repair_dispatch import RepairContractError, validate_repair_contract_action
    from zf.runtime.self_repair_runner import dispatch_pending_self_repairs
    from zf.runtime.sidecar_refs import hydrate_sidecar_ref

    cfg = supervised()
    monkeypatch.setattr("zf.core.config.project_context.resolve_project_context",
                        lambda **kwargs: SimpleNamespace(config=cfg))
    log, writer = _writer(tmp_path)
    request = _dispatch_requested()
    request.type = "run.manager.repair.accepted"
    request.origin = "kernel"
    request.actor = "run-manager"
    writer.append(request)
    with patch("zf.runtime.self_repair_runner.subprocess.run") as git, \
            patch("zf.runtime.self_repair_runner.subprocess.Popen"):
        git.return_value = MagicMock(returncode=0, stderr="")
        for n in (1, 0):
            assert dispatch_pending_self_repairs(log.read_all(), writer, root=str(tmp_path), tmp_root=str(tmp_path),
                                                request_types=(request.type,), spawn=spawn, backend="codex") == n
    dispatch, = [e for e in log.read_all() if e.type == "autoresearch.repair.dispatched"]
    contract = hydrate_sidecar_ref(tmp_path, dispatch.payload["repair_contract_ref"]).payload
    assert contract["operator_approval_required"]
    with pytest.raises(RepairContractError, match="operator review"):
        validate_repair_contract_action(tmp_path, {**dispatch.payload, "action": "repair-closeout-apply"})
