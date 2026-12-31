"""One-way, online transition of a fenced cloud installation to direct CPA."""

from dataclasses import replace
import json
import os

from zf.core.state.atomic_io import atomic_write_text
from zf.integrations.controller import binding
from zf.integrations.controller.installation import private_read


def prior_installation(installation, target):
    """Check the old target before a launcher secret can be used on the network."""
    config = installation.config
    old = replace(
        config, mode="self_managed_cli", provider_modes={}, cpa_request_namespace=""
    )
    if (
        config.hosting != "cloud"
        or config.management != "managed"
        or config.path != binding.SYSTEM_CONFIG
        or config.path.resolve() != config.path
        or os.getenv("ZF_CPA_ACCESS_PATH") != "direct"
        or target != old.target()
        or config.mode != "managed_cpa"
        or config.allowed_modes != ("managed_cpa",)
        or config.provider_modes
        != {"codex": "managed_cpa", "claude-code": "managed_cpa"}
    ):
        raise ValueError("installation target changed; explicit migration is required")
    pins = (binding.managed_pin(old), binding.managed_pin(config))
    # An interrupted attempt may have committed one or both pins. Neither a
    # missing pin nor a different routing, config path or project root is valid.
    for path in (binding.binding_path(), installation.path / "managed.json"):
        if json.loads(private_read(path)) not in pins:
            raise ValueError("cloud installation pin mismatch")
    prior = installation.decode(
        json.loads(private_read(installation.path / "binding.json"))
    )
    policy = json.loads(private_read(installation.path / "policy.json"))
    if (
        policy.get("generation") != prior["generation"]
        or policy.get("deployment_id") != prior["deployment_id"]
        or policy.get("management") != "managed"
        or policy.get("limits", {}).get("runtime_settings")
    ):
        raise ValueError("cloud policy does not match prior installation")
    return prior


def authorize(transport, prior, body):
    config = transport.config
    if (
        body["generation"] <= prior["generation"]
        or body["deployment_id"] == prior["deployment_id"]
    ):
        raise ValueError("cloud adoption requires a successor deployment")
    request = dict(
        protocol="zfc.cpa-bootstrap.v1",
        origin_id=prior["deployment_id"],
        origin_generation=prior["generation"],
    )
    grant = transport.request("POST", "/internal/v1/me/cpa-bootstrap", request)
    expected = dict(
        **request,
        workspace_id=config.workspace_id,
        deployment_id=body["deployment_id"],
        generation=body["generation"],
        mode=config.mode,
        provider_modes=config.provider_modes,
        request_namespace=config.cpa_request_namespace,
    )
    if (
        grant != expected
        or type(grant["generation"]) is not int
        or type(grant["origin_generation"]) is not int
    ):
        raise ValueError("cloud adoption grant mismatch")


def commit_pins(installation):
    """Commit the target last so partial writes must reauthorize before retry."""
    pin = binding.managed_pin(installation.config)
    path = binding.binding_path()
    atomic_write_text(path, json.dumps(pin))
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    installation.write("managed.json", pin)
    installation.write("target.json", pin["target"])
