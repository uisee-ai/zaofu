"""Native credential selection at the Web, Channel, Workflow and worker boundaries."""

import subprocess
from types import SimpleNamespace

import pytest

from zf.runtime.channel_provider_preflight import channel_provider_preflight
from zf.runtime.preflight import probe_provider_auth
from zf.runtime.provider_credentials import codex_credential, tmux_codex_key
from zf.web.codex_rpc_mux import CodexSharedServerKey
from zf.web.main_bot_providers import require_provider


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    for key in ("ZF_KANBAN_AGENT_CODEX_HEADLESS_CMD", "ZF_KANBAN_AGENT_CODEX_CMD", "ZF_CPA_CODEX_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    return tmp_path


def config(home, setting):
    (home / "config.toml").write_text('model_provider="custom"\n[model_providers.custom]\n' + setting)


@pytest.mark.parametrize("key", ["CPA_API_KEY", "OPENAI_API_KEY"])
@pytest.mark.parametrize("value", ["test-credential", "  ", None])
def test_explicit_selected_key_across_entry_points(home, monkeypatch, key, value):
    config(home, f'env_key="{key}"')
    monkeypatch.setenv("OPENAI_API_KEY" if key == "CPA_API_KEY" else "CPA_API_KEY", "unrelated")
    if value is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Unexpected provider or login request"))
    expected = bool(value and value.strip())
    assert probe_provider_auth("codex")[0] is expected
    assert channel_provider_preflight([{"backend": "codex"}])["status"] == ("passed" if expected else "blocked")
    if expected:
        require_provider("codex-headless", "chat")
    else:
        with pytest.raises(ValueError, match=f"missing_env:{key}"):
            require_provider("codex-headless", "chat")


def test_web_lists_command_without_running_it(home, monkeypatch):
    config(home, '[model_providers.custom.auth]\ncommand="credential"')
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Web executed a credential command"))
    require_provider("codex-headless", "chat")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout=b"", stderr=b"error"))
    assert not probe_provider_auth("codex")[0]


def test_web_managed_key_is_authoritative(home, monkeypatch):
    from zf.integrations.controller import cpa_client

    key = home / "inference-key"
    monkeypatch.setattr(cpa_client, "KEY_FILE", key)
    monkeypatch.setattr("shutil.which", lambda name: str(cpa_client.WRAPPER_BIN / name))
    for client, backend in (("codex", "codex-headless"), ("claude", "claude-headless")):
        monkeypatch.setenv(cpa_client.URL_VARIABLE[client], "https://example.test")
        monkeypatch.setenv("OPENAI_API_KEY", "personal")
        with pytest.raises(ValueError, match="workspace_credential_unavailable"):
            require_provider(backend, "chat")
        key.write_text("workspace-fixture")
        require_provider(backend, "chat")
        assert probe_provider_auth(backend)[0]
        key.unlink()


@pytest.mark.parametrize("client,backend", [("codex", "codex-headless"), ("claude", "claude-headless")])
def test_workspace_guard_uses_grant_instead_of_static_key(home, monkeypatch, client, backend):
    from zf.integrations.controller import cpa_client

    monkeypatch.setattr(cpa_client, "KEY_FILE", home / "missing")
    monkeypatch.setattr("shutil.which", lambda name: str(cpa_client.WRAPPER_BIN / name))
    monkeypatch.setenv(cpa_client.URL_VARIABLE[client], "https://example.test")
    monkeypatch.setenv("ZF_CPA_MODEL_GUARD", "1")
    monkeypatch.delenv("ZF_CPA_ACCESS_PATH", raising=False)
    assert probe_provider_auth(backend) == (True, "Workspace CPA model guard configured")
    require_provider(backend, "chat")
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct")
    assert not probe_provider_auth(backend)[0]
    with pytest.raises(ValueError, match="workspace_credential_unavailable"):
        require_provider(backend, "chat")


def test_only_operator_provider_can_select_worker_credential(home, monkeypatch):
    config(home, 'env_key="CPA_API_KEY"')
    other = home / "project"
    other.mkdir()
    config(other, 'env_key="UNRELATED_SECRET"')
    with pytest.raises(ValueError, match="operator"):
        tmux_codex_key(["env", f"CODEX_HOME={other}", "codex"])
    config(other, '[model_providers.custom.auth]\ncommand="untrusted"')
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Executed project credential command"))
    assert codex_credential(execute_command=True, home=other) == (False, "untrusted_provider_home")


def test_custom_key_rotation_changes_shared_process_key(home):
    config(home, 'env_key="CUSTOM_KEY"')
    def key(value):
        return CodexSharedServerKey.build(binary_path="codex", account_env={"CUSTOM_KEY": value})
    assert key("old") != key("new")


def test_workflow_probes_private_home_used_by_existing_worker(home, tmp_path, monkeypatch):
    from zf.runtime.preflight import _check_provider_auth_readiness

    config(home, 'env_key="CPA_API_KEY"')
    monkeypatch.setenv("CPA_API_KEY", "current")
    monkeypatch.setenv("ZF_PROVIDER_HOME_MODE", "legacy_private")
    role = SimpleNamespace(backend="codex", instance_id="worker", transport="tmux")
    runtime = SimpleNamespace(roles=[role])
    private = tmp_path / "workdirs/worker/codex-home"
    private.mkdir(parents=True)
    config(private, 'env_key="OLD_KEY"')
    result = _check_provider_auth_readiness(runtime, state_dir=tmp_path)
    assert not result.ok and "untrusted_provider_home" in result.detail
    config(private, 'env_key="CPA_API_KEY"')
    assert _check_provider_auth_readiness(runtime, state_dir=tmp_path).ok
