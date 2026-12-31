"""Authenticated, project-scoped provider actions bypass persistent response caches."""

from pathlib import Path
from typing import Any

from zf.core.events.factory import event_log_from_project
from zf.core.events.writer import EventWriter
from zf.integrations.controller.access import request_authority
from zf.runtime.provider_recovery import provider_action
from zf.web.local_login import current_grant


PROVIDER_ACTIONS = frozenset({"provider-verification-link", "provider-recheck"})


def handle_provider_action(state_dir: Path, config: Any, action: str, payload: dict, *,
                           scoped: bool, authenticated: bool) -> dict:
    # A trusted-local flag alone must never grant access to login URLs.
    grant = current_grant.get()
    if not scoped or not (authenticated or request_authority.get() or (grant and grant.writable)):
        return {"_status_code": 403, "ok": False, "status": "unauthorized"}
    log = event_log_from_project(state_dir, config=config)
    return provider_action(state_dir, log, EventWriter(log), action, payload)
