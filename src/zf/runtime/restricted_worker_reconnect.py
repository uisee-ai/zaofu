"""Recreate restricted IPC for preserved Codex launches without rotating grants."""
from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import re
import sys

from zf.core.state.atomic_io import atomic_write_text


def _locator(state: Path, identity) -> Path:
    from zf.runtime.restricted_worker_cli import _KEYS

    # The original launch must still possess both credentials. In particular
    # the generation-specific read file disappears when a role is replaced.
    first, second = (Path(identity[key]).read_bytes() for key in _KEYS)
    digest = hmac.digest(first, b"worker-reconnect-v1\0" + second, "sha256").hex()
    return state / "processes" / f"worker-reconnect-{digest}"


def replacement_pipe(original: Path) -> Path:
    state = Path(os.environ["ZF_STATE_DIR"]).resolve()
    if original.parent.parent.resolve() != state / "processes":
        raise ValueError("worker pipe belongs to another state directory")
    name = _locator(state, os.environ).read_text().strip()
    if not re.fullmatch(r"worker-cli-[a-z0-9_]+", name):
        raise ValueError("invalid replacement pipe")
    return state / "processes" / name / "request"


def restore_restarted_worker_pipe(runtime, event) -> bool:
    """Move IPC service from the short-lived restart CLI to the persistent kernel."""
    data = event.payload
    generation = data.get("artifact_read_generation")
    if (event.actor != "zf-cli" or event.origin != "kernel" or data.get("recovery_action") != "respawn"
            or type(generation) is not int or generation < 1):
        return False
    role = next((r for r in runtime.config.roles if r.instance_id == data.get("role_instance")
                 and r.name == data.get("role")), None)
    return bool(role and restore_worker_pipe(runtime.project_root, runtime.state_dir, role,
                                             runtime.transport, expected_generation=generation))


def restore_worker_pipe(root: Path, state: Path, role, transport, *, expected_generation: int | None = None) -> bool:
    """Only attach to existing, live, workspace-write launches at controller restart."""
    from zf.runtime import artifact_read_capability as reads, result_submit as results
    from zf.runtime.restricted_worker_cli import start_worker_pipe

    if (sys.platform != "linux" or role.backend != "codex" or not role.provider_session
            or role.provider_session.sandbox != "workspace-write" or not transport.is_alive(role.instance_id)):
        return False
    instance = role.instance_id
    identity = {"ZF_ROLE_INSTANCE": instance, "ZF_ROLE_NAME": role.name, "ZF_ROLE_BACKEND": role.backend}
    with reads.role_credential_lock(state, instance):
        for purpose, module in (("artifact-read", reads), ("result-submit", results)):
            record = module._credential_metadata(state, instance)
            if (purpose == "artifact-read" and expected_generation is not None
                    and record.get("generation") != expected_generation):
                return False
            if record.get("role_instance") != instance:
                return False
            path = Path(record["token_ref"])
            if (path.parent.resolve() != state.resolve() / "private" / purpose / "roles"
                    or path.is_symlink() or not path.is_file()
                    or hashlib.sha256(path.read_bytes().strip()).hexdigest() != record.get("token_sha256")):
                return False
            identity[f"ZF_{purpose.upper().replace('-', '_')}_TOKEN_FILE"] = str(path)
        locator = _locator(state, identity)
        pipe = start_worker_pipe(root, state, identity, reconnected=True)
        atomic_write_text(locator, pipe.parent.name)
    return True
