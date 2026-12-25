from __future__ import annotations

from types import SimpleNamespace

import pytest

from zf.runtime.channel_provider_preflight import (
    channel_provider_preflight,
    normalize_channel_dispatch_policy,
)


def test_setup_normalizes_model_provider_alias_before_signing() -> None:
    from zf.web.channel_setup_plan import normalize_channel_setup_submit_payload

    request = {"template_id": "prd-clarification", "mode": "clarification"}
    payload, details, error = normalize_channel_setup_submit_payload(
        {**request, "overrides": {"provider": "codex"}}
    )
    assert not error
    assert payload["overrides"] == {"backend": "codex"}
    assert {profile["provider"] for profile in details["profiles"]} == {"codex"}
    for overrides in ({"provider": None}, {"provider": " "}, {"provider": ["codex"]},
                      {"provider": "codex", "backend": "claude-code"},
                      {"provider": "codex", "unknown": True}, {"provider": "unsupported"}):
        _, _, error = normalize_channel_setup_submit_payload({**request, "overrides": overrides})
        assert error, overrides


def test_trigger_only_defers_provider_probe() -> None:
    calls: list[str] = []

    result = channel_provider_preflight(
        [{"backend": "codex", "member_id": "arch"}],
        dispatch_policy="trigger_only",
        auth_probe=lambda backend: calls.append(backend) or (False, "should not run"),
    )

    assert result["status"] == "deferred"
    assert result["dispatch_policy"] == "trigger_only"
    assert calls == []


def test_codex_preflight_reports_auth_failure_without_turn() -> None:
    result = channel_provider_preflight(
        [{"backend": "codex-headless", "member_id": "arch"}],
        auth_probe=lambda backend: (False, "authenticate with `codex login`"),
        command_lookup=lambda command: "/usr/bin/" + command,
    )

    assert result["status"] == "blocked"
    assert result["checks"] == [{
        "backend": "codex-headless",
        "status": "blocked",
        "detail": "authenticate with `codex login`",
    }]
    assert "codex-headless" in result["reason"]


def test_fake_backend_preflight_does_not_require_external_command() -> None:
    result = channel_provider_preflight(
        [{"backend": "fake", "member_id": "critic"}],
        command_lookup=lambda command: None,
    )

    assert result["status"] == "passed"
    assert result["checks"][0]["detail"].startswith("deterministic backend")


def test_dispatch_policy_is_bounded() -> None:
    assert normalize_channel_dispatch_policy(None) == "auto"
    assert normalize_channel_dispatch_policy("trigger-only") == "trigger_only"
    try:
        normalize_channel_dispatch_policy("background")
    except ValueError as exc:
        assert "auto" in str(exc)
        assert "trigger_only" in str(exc)
    else:  # pragma: no cover - assertion guard
        raise AssertionError("invalid policy was accepted")


def _codex_check(root, *models):
    return channel_provider_preflight(
        [{"backend": "codex", "model": m} for m in models],
        project_root=root,
        config=SimpleNamespace(channel=SimpleNamespace(codex_model="retired")),
        command_lookup=lambda _: "codex", auth_probe=lambda _: (True, "ok"),
    )


def test_live_models_override_obsolete_project_default_without_changing_it(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "zf.web.kanban_model_catalog.codex_model_catalog",
        lambda root: calls.append(root) or {"models": [{"model": "current"}]},
    )
    result = _codex_check(tmp_path, "current", "current")
    assert result["status"] == "passed"
    assert result["checks"][0]["models"] == ["current"]
    assert calls == [tmp_path]
    assert "retired" in _codex_check(tmp_path, "current", "")["reason"]
    assert "pinned" in _codex_check(tmp_path, "current", "pinned")["reason"]


@pytest.mark.parametrize("rows", [[], None, [{"model": "current", "hidden": True}]])
def test_unverifiable_catalog_blocks_without_curated_fallback(tmp_path, monkeypatch, rows):
    def catalog(_):
        if rows is None:
            raise RuntimeError("private-account-diagnostics")
        return {"models": rows}

    monkeypatch.setattr("zf.web.kanban_model_catalog.codex_model_catalog", catalog)
    result = _codex_check(tmp_path, "current")
    assert result["status"] == "blocked"
    assert "private-account-diagnostics" not in str(result)


def test_managed_catalog_uses_policy_default_instead_of_local_config(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "zf.integrations.controller.model_catalog.web_catalog",
        lambda root, provider: {"models": [{"model": "approved", "default": True}]},
    )
    monkeypatch.setattr("zf.web.kanban_model_catalog.codex_model_catalog", lambda _: pytest.fail())
    assert _codex_check(tmp_path, "", "approved")["status"] == "passed"
    assert _codex_check(tmp_path, "other")["status"] == "blocked"


def test_claude_preflight_only_initializes_and_checks_advertised_models(tmp_path, monkeypatch):
    from zf.web import claude_sdk_headless
    from zf.web.channel_setup_plan import normalize_channel_setup_submit_payload

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get_server_info(self):
            return {"models": [{"value": "sonnet", "displayName": "claude-sonnet-test"}]}

    sdk = SimpleNamespace(ClaudeAgentOptions=dict, ClaudeSDKClient=lambda options: Client())
    monkeypatch.setattr(claude_sdk_headless, "_load_claude_agent_sdk", lambda: sdk)
    _, details, error = normalize_channel_setup_submit_payload(
        {"template_id": "quick-change", "mode": "conversation"},
        main_backend="claude-headless", main_model="claude-sonnet-test",
    )
    assert not error
    members = details["profiles"]
    assert {row["provider"] for row in members} == {"claude-code"}
    assert {row["model"] for row in members} == {"claude-sonnet-test"}
    kwargs = dict(project_root=tmp_path, command_lookup=lambda _: "claude", auth_probe=lambda _: (True, "ok"))
    assert channel_provider_preflight(members, **kwargs)["status"] == "passed"
    members[0]["model"] = "retired"
    assert channel_provider_preflight(members, **kwargs)["status"] == "blocked"
