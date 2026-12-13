"""Focused tests for ZF-SPEC-007 ProviderDescriptor registry, capabilities, usage, and state foundations."""

from __future__ import annotations

from pathlib import Path
import pytest

from zf.core.config.backend_identity import canonical_backend_id, catalog_backend_id
from zf.core.config.loader import ConfigError, load_config
from zf.core.config.provider_registry import (
    canonical_headless_backend_id,
    get_provider_descriptor,
    target_headless_backends,
    target_provider_descriptors,
    target_workflow_backends,
)
from zf.core.cost.catalog import provider_for_backend
from zf.core.profile.flows import flow_id
from zf.core.profile.recommender import VALID_BACKENDS
from zf.core.state.role_sessions import RoleSessionRegistry
from zf.core.state.task_attempts import TaskAttemptStore
from zf.runtime.provider_capabilities import (
    project_provider_capabilities,
    provider_capability_for_backend,
)
from zf.runtime.provider_usage import canonical_usage_tokens


def test_target_provider_matrix_has_exact_five_providers_without_opencode() -> None:
    targets = target_provider_descriptors()
    assert [d.workflow_id for d in targets] == [
        "claude-code",
        "codex",
        "dsh",
        "qoder",
        "antigravity",
    ]
    assert target_workflow_backends() == (
        "claude-code",
        "codex",
        "dsh",
        "qoder",
        "antigravity",
    )
    assert target_headless_backends() == (
        "claude-headless",
        "codex-headless",
        "dsh-headless",
        "qoder-headless",
        "antigravity-headless",
    )
    # Preserved non-target providers remain readable.
    assert get_provider_descriptor("opencode") is not None
    assert get_provider_descriptor("opencode").target_matrix is False
    assert get_provider_descriptor("pi") is not None
    assert get_provider_descriptor("kimi-headless-canary") is not None


def test_canonical_backend_aliases_and_catalog_ids() -> None:
    assert canonical_backend_id("claude") == "claude-code"
    assert canonical_backend_id("claude-code-headless") == "claude-headless"
    assert canonical_backend_id("codex-app-server") == "codex-headless"
    assert canonical_backend_id("deepseek") == "dsh"
    assert canonical_backend_id("dsh-acp") == "dsh-headless"
    assert canonical_backend_id("qodercli") == "qoder"
    assert canonical_backend_id("qoder-acp") == "qoder-headless"
    assert canonical_backend_id("agy") == "antigravity"
    assert canonical_backend_id("agy-acp") == "antigravity-headless"

    assert catalog_backend_id("agy") == "antigravity"
    assert catalog_backend_id("dsh-headless") == "dsh"
    assert catalog_backend_id("qodercli") == "qoder"

    assert canonical_headless_backend_id("agy") == "antigravity-headless"
    assert canonical_headless_backend_id("deepseek-harness") == "dsh-headless"
    assert canonical_headless_backend_id("qoder") == "qoder-headless"


def test_flow_id_and_recommender_do_not_silently_fallback_new_providers_to_claude() -> None:
    assert flow_id("prd", "dsh") == "prd-dsh"
    assert flow_id("prd", "qoder") == "prd-qoder"
    assert flow_id("prd", "agy") == "prd-antigravity"
    assert set(VALID_BACKENDS) == {"claude", "codex", "dsh", "qoder", "antigravity"}


def test_provider_usage_and_cost_catalog_do_not_misattribute_new_providers_as_claude() -> None:
    usage = {"input_tokens": 1000, "cached_input_tokens": 400, "output_tokens": 100}
    for backend in ("claude-code", "antigravity", "antigravity-headless"):
        receipt = canonical_usage_tokens(usage, backend=backend)
        assert receipt["input_semantics"] == "fresh_plus_cache"
        assert receipt["total_tokens"] == 1500

    # Verified against live agy 1.5.25 ACP camelCase usage payload:
    # inputTokens (2339) + cachedReadTokens (7134) + outputTokens (74) == totalTokens (9547).
    agy_receipt = canonical_usage_tokens(
        {
            "inputTokens": 2339,
            "outputTokens": 74,
            "cachedReadTokens": 7134,
            "cachedWriteTokens": 0,
            "thoughtTokens": 64,
            "totalTokens": 9547,
        },
        backend="antigravity-headless",
    )
    assert agy_receipt["fresh_input_tokens"] == 2339
    assert agy_receipt["cache_read_input_tokens"] == 7134
    assert agy_receipt["reasoning_output_tokens"] == 64
    assert agy_receipt["total_tokens"] == 9547

    for backend in ("codex", "dsh", "qoder", "dsh-headless", "qoder-headless"):
        receipt = canonical_usage_tokens(usage, backend=backend)
        assert receipt["input_semantics"] == "combined_includes_cache"
        assert receipt["fresh_input_tokens"] == 600
        assert receipt["total_tokens"] == 1100

    assert provider_for_backend("dsh") == "deepseek"
    assert provider_for_backend("qoder") == "qoder"
    assert provider_for_backend("antigravity") == "google"
    assert provider_for_backend("agy") == "google"


def test_provider_capabilities_project_all_five_targets_without_mock_fallback() -> None:
    projection = project_provider_capabilities()
    by_backend = {row["backend"]: row for row in projection["providers"]}
    for backend, expected_family in (
        ("claude-headless", "claude"),
        ("codex-headless", "codex"),
        ("dsh-headless", "dsh"),
        ("qoder-headless", "qoder"),
        ("antigravity-headless", "antigravity"),
        ("dsh", "dsh"),
        ("qoder", "qoder"),
        ("antigravity", "antigravity"),
    ):
        assert backend in by_backend
        assert by_backend[backend]["family"] == expected_family
        assert by_backend[backend]["target_matrix"] is True
    assert provider_capability_for_backend("dsh")["family"] == "dsh"
    assert provider_capability_for_backend("antigravity-headless")["supports_background_activity"] is True


def test_loader_accepts_project_terminal_providers_and_canonicalizes_role_backends(tmp_path: Path) -> None:
    cfg_path = tmp_path / "zf.yaml"
    cfg_path.write_text(
        'version: "1.0"\n'
        "project:\n"
        "  name: demo\n"
        "  terminal_providers: [claude, codex, dsh, qodercli, agy]\n"
        "roles:\n"
        "  - name: dev\n"
        "    backend: agy\n"
        "  - name: qa\n"
        "    backends: [dsh, qodercli]\n"
        "    replicas: 2\n"
        "runtime:\n"
        "  run_manager:\n"
        "    backend: dsh\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.project.terminal_providers == ["claude-code", "codex", "dsh", "qoder", "antigravity"]
    assert [r.backend for r in cfg.roles] == ["antigravity", "dsh", "qoder"]
    assert cfg.runtime.run_manager.backend == "dsh"

    bad_path = tmp_path / "bad.yaml"
    bad_path.write_text(
        'version: "1.0"\n'
        "project:\n"
        "  name: demo\n"
        "  terminal_providers: [unknown-cli]\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="terminal_providers"):
        load_config(bad_path)


def test_role_session_registry_supports_opaque_handles_and_fixes_rotate_and_drift(tmp_path: Path) -> None:
    state_dir = tmp_path / ".custom-state"
    reg = RoleSessionRegistry(state_dir / "role_sessions.yaml", tmp_path)

    # Opaque non-UUID handle for Antigravity / DSH / Qoder
    assert reg.bind_provider_session(
        "dev-1",
        "conv_agy_opaque_991",
        backend="antigravity",
        observed_from="acp",
        provider_version="1.2.3",
        account_profile_id="acct-dev",
        transcript_sidecar_ref="sidecars/conv_agy_opaque_991.json",
    )
    assert reg.get_native_session_id("dev-1") == "conv_agy_opaque_991"
    assert reg.get("dev-1") is None  # Does not crash with ValueError on opaque ID
    assert reg.all_native_sessions()["dev-1"] == "conv_agy_opaque_991"
    meta = reg.instance_meta()["dev-1"]
    assert meta["provider_version"] == "1.2.3"
    assert meta["account_profile_id"] == "acct-dev"
    assert meta["transcript_sidecar_ref"] == "sidecars/conv_agy_opaque_991.json"

    # clear() retires opaque handles and prevents rebinding the retired ID.
    reg.clear("dev-1")
    assert reg.get_native_session_id("dev-1") is None
    assert reg.bind_provider_session("dev-1", "conv_agy_opaque_991", backend="antigravity") is False

    # Task-stage binding rejects backend drift and suppresses synthetic uuid5 for non-preseed backends.
    binding = reg.bind_task_stage_session(
        workflow_run_id="run-1",
        task_id="T1",
        stage="impl",
        rework_affinity_id="aff-1",
        role_instance="dev-dsh",
        backend="dsh",
        role_config_digest="digest-1",
        workspace_generation=1,
        placement_epoch=1,
    )
    with pytest.raises(ValueError, match="backend changed"):
        reg.bind_task_stage_session(
            workflow_run_id="run-1",
            task_id="T1",
            stage="impl",
            rework_affinity_id="aff-1",
            role_instance="dev-dsh",
            backend="qoder",
            role_config_digest="digest-1",
            workspace_generation=1,
            placement_epoch=2,
        )
    reg.activate_task_stage_session(binding_key=binding["binding_key"], role_instance="dev-dsh")
    assert reg.get_native_session_id("dev-dsh") is None  # Not polluted by synthetic uuid5

    # rotate() preserves backend in UUID seed.
    first_claude = reg.get_or_create("rev-1", backend="claude-code")
    rotated_claude = reg.rotate("rev-1")
    assert rotated_claude != first_claude
    # Re-creating a fresh registry with counter=1 and backend="claude-code" must match rotated UUID.
    from zf.core.state.role_sessions import _uuid5_seed
    assert rotated_claude == _uuid5_seed(tmp_path, "rev-1", 1, "claude-code")


def test_task_attempt_store_persists_backend_and_session_binding(tmp_path: Path) -> None:
    store = TaskAttemptStore(tmp_path / "task_attempts.json")
    ensured = store.ensure_for_dispatch(
        run_id="run-1",
        task_id="T1",
        dispatch_id="disp-1",
        role="dev",
        instance_id="dev-1",
        operation_id="op-1",
        briefing_ref="briefings/T1.md",
        created_at="2026-12-07T00:00:00+00:00",
        lease_expires_at="2026-12-07T01:00:00+00:00",
        max_attempts=3,
        backend="dsh",
        task_stage_session_binding="task-stage-abc",
    )
    assert ensured.attempt["backend"] == "dsh"
    assert ensured.attempt["task_stage_session_binding"] == "task-stage-abc"
