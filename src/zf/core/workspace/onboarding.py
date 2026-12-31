"""First-run welcome onboarding state (global, per-install).

The Web welcome wizard must show on first `zf web` open and never again once
completed or explicitly skipped. The gate lives here as a global flag file
(`~/.zaofu/onboarding.json`), NOT in per-workspace registry (welcome covers
host-global environment setup: provider / preflight / access, which does
not vary by workspace) and NOT in browser localStorage (a server-backed tool
must behave the same across browsers hitting the same instance).

`step` supports mid-wizard resume; `completed`/`skipped` are the permanent
suppressors. `reset` re-arms the wizard (settings "replay onboarding").
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

from zf.core.config.backend_identity import canonical_backend_id
from zf.core.config.provider_registry import target_provider_descriptors, target_workflow_backends
from zf.core.state.atomic_io import atomic_write_text

SCHEMA_VERSION = "onboarding.v2"
PRIMARY_BACKENDS = target_workflow_backends()
_LEGACY_PAIRS = {"codex": "claude-code", "claude-code": "codex"}


def onboarding_path(*, home: Path | None = None) -> Path:
    env_home = os.environ.get("ZF_WORKSPACE_HOME", "").strip()
    root = Path(env_home).expanduser() if env_home else (home or Path.home()) / ".zaofu"
    return root / "onboarding.json"


@dataclass
class OnboardingState:
    schema_version: str = SCHEMA_VERSION
    completed: bool = False
    skipped: bool = False
    step: int = 1
    backend: str = ""
    mixed_enabled: bool = False
    verify_backend: str = ""
    notifications: str = ""
    completed_at: str = ""

    @property
    def show_welcome(self) -> bool:
        """First-run gate: show unless permanently suppressed."""
        return not (self.completed or self.skipped)

    @classmethod
    def from_dict(cls, raw: dict) -> "OnboardingState":
        if not isinstance(raw, dict):
            return cls()
        raw_backend = canonical_backend_id(
            raw.get("primary_backend") or raw.get("backend") or ""
        )
        legacy_mixed = raw_backend == "mixed"
        backend = "codex" if legacy_mixed else raw_backend
        if backend not in PRIMARY_BACKENDS:
            backend = ""
        mixed = bool(raw.get("mixed_enabled", legacy_mixed))
        verifier = canonical_backend_id(raw.get("verify_backend") or _LEGACY_PAIRS.get(backend, ""))
        if not mixed or verifier not in PRIMARY_BACKENDS or verifier == backend or not backend:
            verifier = ""
        return cls(
            schema_version=SCHEMA_VERSION,
            completed=bool(raw.get("completed", False)),
            skipped=bool(raw.get("skipped", False)),
            step=int(raw.get("step") or 1),
            backend=backend,
            mixed_enabled=bool(verifier),
            verify_backend=verifier,
            notifications=str(raw.get("notifications") or ""),
            completed_at=str(raw.get("completed_at") or ""),
        )


def read_onboarding(*, home: Path | None = None) -> OnboardingState:
    """Missing file = fresh install = show welcome (default state)."""
    path = onboarding_path(home=home)
    try:
        return OnboardingState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return OnboardingState()


def write_onboarding(state: OnboardingState, *, home: Path | None = None) -> None:
    path = onboarding_path(home=home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(asdict(state), ensure_ascii=False, indent=2))


def apply_action(
    action: str,
    *,
    step: int | None = None,
    backend: str = "",
    mixed_enabled: bool | None = None,
    verify_backend: str = "",
    notifications: str = "",
    now: str = "",
    home: Path | None = None,
) -> OnboardingState:
    """Mutate onboarding state by operator action. Returns the new state.

    action: ``step`` (advance/record progress) | ``complete`` | ``skip`` | ``reset``.
    """
    state = read_onboarding(home=home)
    if action == "reset":
        state = OnboardingState()
    elif action == "skip":
        state.skipped = True
    elif action in {"step", "complete"}:
        if action == "complete":
            state.completed = True
            state.completed_at = now
        elif step is not None:
            state.step = max(1, int(step))
        if backend:
            primary = normalize_primary_backend(backend)
            if primary != state.backend:
                state.verify_backend = ""
            state.backend = primary
        if mixed_enabled is not None:
            state.mixed_enabled = bool(mixed_enabled)
        state.verify_backend = (
            secondary_backend_for(state.backend, verify_backend or state.verify_backend)
            if state.mixed_enabled else ""
        )
        if notifications:
            state.notifications = notifications
    else:
        raise ValueError(f"unknown onboarding action: {action!r}")
    write_onboarding(state, home=home)
    return state


def detect_backends() -> list[dict]:
    """Find workflow commands on the service PATH without running a provider or reading credentials."""
    out: list[dict] = []
    for descriptor in target_provider_descriptors():
        path = next(filter(None, map(shutil.which, descriptor.cli_binaries)), "")
        out.append({
            "id": descriptor.workflow_id,
            "label": descriptor.label,
            "commands": list(descriptor.cli_binaries),
            "detected": bool(path),
            "path": path,
            "note": "推荐 · 默认" if descriptor.workflow_id == "claude-code" else "",
            "always_available": False,
        })
    return out


def normalize_primary_backend(value: object, *, default: str = "") -> str:
    backend = canonical_backend_id(value or default)
    if backend not in PRIMARY_BACKENDS:
        raise ValueError(
            "primary backend must be one of: " + ", ".join(PRIMARY_BACKENDS)
        )
    return backend


def secondary_backend_for(primary_backend: object, verify_backend: object = "") -> str:
    primary = normalize_primary_backend(primary_backend)
    verifier = normalize_primary_backend(verify_backend, default=_LEGACY_PAIRS.get(primary, ""))
    if primary == verifier:
        raise ValueError("Choose a different coding assistant for verification.")
    return verifier


def mixed_backends_available(backends: list[dict] | None = None) -> bool:
    detected = {
        str(item.get("id") or "")
        for item in (backends if backends is not None else detect_backends())
        if item.get("detected")
    }
    return len(detected.intersection(PRIMARY_BACKENDS)) >= 2
