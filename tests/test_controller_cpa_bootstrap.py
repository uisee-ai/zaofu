"""Reopen the original cloud volume through the actual launcher bootstrap."""

import json

import httpx2
import pytest
import yaml

from tests.test_controller_project_admission import cloud as cloud
from tests.test_controller_workspace import cli, workspace as workspace
from zf.core.config.controller_workspace import load_controller_workspace
from zf.integrations.controller import binding
from zf.integrations.controller.installation import Installation
from zf.integrations.controller.workspace import synchronize_workspace


@pytest.fixture
def adoption(cloud, monkeypatch):
    old, peer = cloud
    monkeypatch.setattr(binding, "SYSTEM_CONFIG", old.path)
    monkeypatch.setenv("ZF_CPA_ACCESS_PATH", "direct")
    peer.deployment_id, peer.generation, peer.client_id = "new", 5, "new-client"
    peer.policy["version"] += 1
    raw = yaml.safe_load(old.path.read_text())
    modes = {"codex": "managed_cpa", "claude-code": "managed_cpa"}
    raw["workspace"]["controller"].update(
        mode="managed_cpa", provider_modes=modes, cpa_request_namespace="site-a"
    )
    old.path.write_text(yaml.safe_dump(raw))
    config = load_controller_workspace(old.path)
    for name, value in {
        "ZF_CONTROLLER_ISSUER": config.issuer,
        "ZF_CONTROLLER_URL": config.endpoint,
        "ZFC_WORKSPACE_ID": config.workspace_id,
        "ZF_CONTROLLER_DEPLOYMENT_ID": peer.deployment_id,
        "ZF_CONTROLLER_CLIENT_ID": peer.client_id,
        "ZF_CONTROLLER_CLIENT_SECRET": peer.secret,
    }.items():
        monkeypatch.setenv(name, value)
    peer.grants = []
    peer.override = {}
    previous = peer.handle

    def handle(request):
        if request.url.path == "/internal/v1/me/exports":
            return httpx2.Response(200, json=[])
        if request.url.path == "/internal/v1/me/activity":
            return httpx2.Response(200, json={"status": "recorded"})
        if request.url.path != "/internal/v1/me/cpa-bootstrap":
            return previous(request)
        assert request.method == "POST"
        body = json.loads(request.content)
        assert body == {
            "protocol": "zfc.cpa-bootstrap.v1",
            "origin_id": "deployment-a",
            "origin_generation": 1,
        }
        peer.grants.append(body)
        return httpx2.Response(
            200,
            json={
                **body,
                "deployment_id": "new",
                "workspace_id": old.workspace_id,
                "generation": 5,
                "mode": "managed_cpa",
                "provider_modes": modes,
                "request_namespace": "site-a",
                **peer.override,
            },
        )

    peer.handle = handle
    return old, config, peer


@pytest.mark.parametrize(
    "fail_at", [None, "managed.json", "target.json", "binding.json"]
)
def test_approved_launcher_keeps_key_and_prior_identity(adoption, monkeypatch, fail_at):
    old, config, peer = adoption
    installation = Installation(config)
    key = (installation.path / "private.pem").read_bytes()
    envelope = (installation.path / "binding.json").read_bytes()
    with pytest.raises(ValueError, match="target changed"):
        installation.credentials()
    if fail_at:
        write = Installation.write

        def interrupt(self, name, value):
            if name == fail_at:
                raise OSError("interrupted")
            write(self, name, value)

        with monkeypatch.context() as patch:
            patch.setattr(Installation, "write", interrupt)
            assert cli(config, "bootstrap") == 2
    assert cli(config, "bootstrap") == 0
    assert peer.grants
    assert installation.credentials()["deployment_id"] == "new"
    assert (installation.path / "private.pem").read_bytes() == key
    assert (installation.path / "retired-generation-1.json").read_bytes() == envelope
    binding.bind(config)
    assert binding.managed_config().mode == "managed_cpa"
    assert synchronize_workspace(config)["status"] == "synchronized"
    with pytest.raises(ValueError, match="target changed"):
        Installation(old).credentials()


@pytest.mark.parametrize(
    "bad",
    [
        "issuer",
        "gateway",
        "path",
        "origin",
        "namespace",
        "generation",
        "revoked",
        "external",
        "reverse",
    ],
)
def test_unauthorized_transition_preserves_every_pin(adoption, monkeypatch, bad):
    old, config, peer = adoption
    path = Installation(config).path
    files = [
        binding.binding_path(),
        *(
            path / name
            for name in ("target.json", "managed.json", "binding.json", "private.pem")
        ),
    ]
    before = [p.read_bytes() for p in files]
    if bad == "revoked":
        peer.revoked = True
    elif bad in {"namespace", "origin", "generation"}:
        peer.override[
            {
                "namespace": "request_namespace",
                "origin": "origin_id",
                "generation": "generation",
            }[bad]
        ] = "other"
    elif bad == "path":
        monkeypatch.setattr(binding, "SYSTEM_CONFIG", config.path.with_name("other"))
    else:
        raw = yaml.safe_load(config.path.read_text())
        fields = raw["workspace"]["controller"]
        if bad == "external":
            fields["hosting"] = "external"
        if bad == "reverse":
            fields.update(
                mode="self_managed_cli",
                allowed_modes=["managed_cpa", "self_managed_cli"],
            )
        if bad == "issuer":
            fields["issuer"] += "/other"
            monkeypatch.setenv("ZF_CONTROLLER_ISSUER", fields["issuer"])
        if bad == "gateway":
            fields["gateway_origin"] = "https://other.example.test"
        config.path.write_text(yaml.safe_dump(raw))
    assert cli(config, "bootstrap") == 2
    assert [p.read_bytes() for p in files] == before
    assert Installation(old).credentials()["generation"] == 1
