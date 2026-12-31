"""Resolve cloud models against the bound Profile, current budget and Workspace CPA identity."""

from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from zf.integrations.controller import cpa_client
from zf.integrations.controller.binding import ManagedDenied, project_binding
from zf.integrations.controller.workspace_transport import WorkspaceTransport


class ModelAccessError(ManagedDenied):
    def __init__(self, code, status=403, last_success=None):
        self.code, self.status, self.last_success = code, status, last_success
        super().__init__(code)


def controller_error(exc):
    response = getattr(exc, "response", None)
    if response is None:
        return ModelAccessError("model_catalog_unavailable", 503)
    try:
        code = response.json().get("error")
    except (ValueError, AttributeError):
        code = None
    known = {
        "user_budget_not_configured",
        "budget_scope_not_granted",
        "execution_scope_not_granted",
        "budget_not_admitted",
        "model_not_allowed",
        "model_policy_version_mismatch",
        "budget_policy_mismatch",
        "budget_frozen",
        "cpa_key_frozen",
        "cpa_key_pending",
        "cpa_key_retired",
        "cpa_previous_key_pending",
        "cpa_usage_stale",
        "cpa_observed_limit_reached",
        "cpa_limit_unconfigured",
        "cpa_policy_requires_guard",
        "model_access_mode_mismatch",
        "model_policy_deployment_mismatch",
        "budget_exceeded",
        "budget_exhausted",
        "execution_capacity_exhausted",
        "expired_reservation_requires_reconciliation",
    }
    return ModelAccessError(
        code if code in known else "controller_model_access_denied",
        response.status_code if 400 <= response.status_code < 600 else 503,
    )


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@lru_cache(maxsize=32)
def _discovery_state(identity):
    return threading.Lock(), {}


def visible_models(config, credentials, client):
    cli = "claude" if client == "claude-code" else "codex"
    origin = os.environ.get(cpa_client.URL_VARIABLE[cli], "").rstrip("/")
    if not origin:
        raise ModelAccessError("cpa_inference_endpoint_missing", 503)
    url = origin + ("/models" if cli == "codex" else "/v1/models")
    try:
        key = (
            "discovery"
            if os.environ.get("ZF_CPA_MODEL_GUARD") == "1"
            else cpa_client.read_key(cpa_client.KEY_FILE)
        )
    except (OSError, ValueError):
        raise ModelAccessError("cpa_inference_key_unavailable", 503) from None
    import hashlib

    identity = (
        config.workspace_id,
        credentials["deployment_id"],
        url,
        hashlib.sha256(key.encode()).digest(),
    )
    lock, state = _discovery_state(identity)
    with lock:
        if time.monotonic() < state.get("expires", 0):
            return state["models"], state["at"]
        request = Request(
            url,
            headers={"Authorization": "Bearer " + key, "Accept": "application/json"},
        )
        try:
            with build_opener(NoRedirect()).open(request, timeout=5) as response:
                raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise ValueError
            rows = json.loads(raw)["data"]
            if not isinstance(rows, list) or not all(
                isinstance(r, dict) and isinstance(r.get("id"), str) for r in rows
            ):
                raise ValueError
        except HTTPError as exc:
            code = (
                "cpa_inference_key_rejected"
                if exc.code in (401, 403)
                else "model_catalog_unavailable"
            )
            raise ModelAccessError(code, 503, state.get("at")) from None
        except (OSError, URLError, ValueError, TypeError, KeyError):
            raise ModelAccessError(
                "model_catalog_unavailable", 503, state.get("at")
            ) from None
        state.update(
            models=frozenset(row["id"] for row in rows),
            expires=time.monotonic() + 30,
            at=datetime.now(timezone.utc).isoformat(),
        )
        return state["models"], state["at"]


_CODEX_EFFORTS = {"low", "medium", "high", "xhigh", "max", "ultra"}


def _codex_reasoning(remote, allowed):
    """Only advertise settings for admitted models visible to this Workspace key."""
    configured = remote.get("codex_reasoning", {})
    if not isinstance(configured, dict):
        raise ModelAccessError("model_policy_version_mismatch", 409)
    result = {}
    for model in allowed:
        if model not in configured:
            continue
        rule = configured[model]
        levels = rule.get("efforts") if isinstance(rule, dict) else None
        if (
            not isinstance(levels, list)
            or not levels
            or not all(isinstance(v, str) and v in _CODEX_EFFORTS for v in levels)
            or len(set(levels)) != len(levels)
            or rule.get("default") not in levels
        ):
            raise ModelAccessError("model_policy_version_mismatch", 409)
        result[model] = rule
    return result


def options(binding, client, selection=None, reasoning=None):
    from zf.integrations.controller.execution import current_policy

    config, credentials, context = binding
    policy = config.cpa_model_policy
    project = context.config.observability.controller.project_id
    with WorkspaceTransport(config, credentials) as transport:
        try:
            current = current_policy(config, credentials, transport, project)
            remote = transport.request(
                "POST",
                "/internal/v1/me/model-catalog",
                {
                    "project_id": project,
                    "policy_version": current["version"],
                    "client": client,
                },
            )
        except ManagedDenied:
            raise
        except Exception as exc:
            raise controller_error(exc) from None
    if (
        remote.get("version") != 1
        or remote.get("digest") != policy.digest
        or remote.get("client") != client
        or remote.get("default") != policy.defaults.get(client)
        or not isinstance(remote.get("models"), list)
    ):
        raise ModelAccessError("model_policy_version_mismatch", 409)
    if selection is not None and selection not in remote["models"]:
        raise ModelAccessError("model_not_allowed")
    visible, checked = visible_models(config, credentials, client)
    allowed = [
        m
        for m, clients in policy.models.items()
        if client in clients and m in remote["models"] and m in visible
    ]
    if reasoning is not None and client == "codex" and policy.direct:
        reasoning.update(_codex_reasoning(remote, allowed))
    return allowed, checked


def check_access_path(policy):
    if policy.direct:
        if os.environ.get("ZF_CPA_ACCESS_PATH") != "direct" or os.environ.get("ZF_CPA_MODEL_GUARD") == "1":
            raise ModelAccessError("cpa_access_path_mismatch", 503)
    elif os.environ.get("ZF_CPA_MODEL_GUARD") != "1" or os.environ.get("ZF_CPA_ACCESS_PATH") == "direct":
        raise ModelAccessError("model_guard_required", 503)


def resolve(binding, client, requested):
    return resolve_turn(binding, client, requested, None)[0]


def resolve_turn(binding, client, requested, effort):
    """Resolve both values from the same current admission and discovery result."""
    policy = binding[0].cpa_model_policy
    check_access_path(policy)
    model = requested or policy.defaults[client]
    reasoning = {}
    allowed, _ = options(binding, client, model, reasoning)
    if model not in allowed:
        raise ModelAccessError(
            "model_not_available"
            if client in policy.models.get(model, [])
            else "model_not_allowed"
        )
    rule = reasoning.get(model)
    if rule:
        if effort is None or effort == "":
            effort = rule["default"]
        elif effort not in rule["efforts"]:
            raise ModelAccessError("reasoning_effort_not_allowed")
    return model, effort


def configured_client(root, client):
    binding = project_binding(root)
    return bool(
        binding
        and binding[0].cpa_model_policy
        and client in binding[0].cpa_model_policy.defaults
    )


def web_catalog(root, client, *, state_dir=None, thread_key="", task_id=""):
    binding = project_binding(root)
    policy = binding[0].cpa_model_policy if binding else None
    if not policy or client not in policy.defaults:
        return None
    reasoning = {}
    models, checked = options(binding, client, None, reasoning)
    default = policy.defaults[client]
    backend = "codex-headless" if client == "codex" else "claude-headless"
    session_model = None
    if state_dir and thread_key:
        from zf.web.headless_agent import HeadlessThreadStore

        thread = HeadlessThreadStore(state_dir=state_dir, project_root=root).load(
            thread_key=thread_key, task_id=task_id
        )
        session_model = (
            (thread.get("providers") or {}).get(backend, {}).get("cpa_model")
        )
    selected = session_model if session_model in models else default if default in models else None
    return {
        "backend": backend,
        "profile_default": default,
        "models": [
            {
                "model": m,
                "label": m,
                "default": m == default,
                "default_effort": reasoning.get(m, {}).get("default", ""),
                "efforts": reasoning.get(m, {}).get("efforts", []),
            }
            for m in models
        ],
        "last_success": checked,
        "session_defaults": {
            "model": selected,
            "effort": reasoning.get(selected, {}).get("default"),
            "source": "runtime_profile",
        },
    }
