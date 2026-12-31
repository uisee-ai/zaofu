"""Main Bot (ZF-SPEC-008) runtime services: multimodal images, 5-provider cached
model catalog, blocking tool approvals, thread lifecycle + FTS5 search, queue
edit leases, real compaction, and structured diagnostics.
"""

from __future__ import annotations

import base64
import mimetypes
import re
import subprocess
import threading
import time
from collections.abc import Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from zf.core.config.provider_registry import (
    canonical_headless_backend_id,
    get_provider_descriptor,
    resolve_cli_binary,
)
from zf.core.events import ZfEvent
from zf.runtime.provider_usage import normalize_provider_usage
from zf.core.security.redaction import redact_obj, redact_text
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, digest_json, transaction, utc_now
from zf.web.agent_turn_contract import TURN_TERMINAL_STATES, lease_expiry, new_runtime_id
from zf.web.agent_turn_store import AgentTurnNotFound, AgentTurnStore
from zf.web.main_bot_threads import (
    MainBotThreadMetaStore,
    execute_thread_clear,
    execute_thread_compact,
)

# ── 1. Cached 5-Provider Model Catalog (MB5) ─────────────────────────────────

_CATALOG_TTL_SECONDS = 180.0
_CATALOG_CACHE_LOCK = threading.Lock()
_CatalogKey = tuple[str, str, str, str, str]
_CATALOG_CACHE: dict[_CatalogKey, tuple[float, dict[str, Any]]] = {}
_CATALOG_READS: dict[_CatalogKey, Future] = {}
_CODEX_DEFAULT_MODEL = "gpt-6.3-astra"

_CURATED_CATALOGS: dict[str, list[dict[str, Any]]] = {
    "claude-headless": [
        {"model": "claude-opus-4-6", "label": "Claude Opus 4.6", "default": True, "default_effort": "high", "efforts": ["low", "medium", "high", "max"]},
        {"model": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6", "default": False, "default_effort": "medium", "efforts": ["low", "medium", "high", "max"]},
        {"model": "claude-haiku-4-5", "label": "Claude Haiku 4.5", "default": False, "default_effort": "low", "efforts": ["low", "medium", "high"]},
    ],
    "codex-headless": [
        {"model": _CODEX_DEFAULT_MODEL, "label": "GPT-6.3 Astra", "default": True, "default_effort": "high", "efforts": ["low", "medium", "high", "xhigh"]},
        {"model": "gpt-5.4", "label": "GPT-5.4", "default": False, "default_effort": "high", "efforts": ["low", "medium", "high", "xhigh"]},
        {"model": "gpt-5.3-codex", "label": "GPT-5.3 Codex", "default": False, "default_effort": "high", "efforts": ["low", "medium", "high", "xhigh"]},
        {"model": "gpt-5.3-codex-mini", "label": "GPT-5.3 Codex Mini", "default": False, "default_effort": "medium", "efforts": ["low", "medium", "high"]},
    ],
    "dsh-headless": [
        {"model": "deepseek-reasoner", "label": "DeepSeek Reasoner", "default": True, "default_effort": "high", "efforts": ["medium", "high"]},
        {"model": "deepseek-chat", "label": "DeepSeek Chat", "default": False, "default_effort": "medium", "efforts": ["low", "medium", "high"]},
    ],
    "qoder-headless": [
        {"model": "qoder-pro", "label": "Qoder Pro", "default": True, "default_effort": "high", "efforts": ["low", "medium", "high"]},
        {"model": "qoder-fast", "label": "Qoder Fast", "default": False, "default_effort": "medium", "efforts": ["low", "medium"]},
    ],
    "antigravity-headless": [
        {"model": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)", "default": True, "default_effort": "high", "efforts": ["low", "medium", "high", "xhigh"]},
        {"model": "gemini-4-neon-xhigh", "label": "Gemini 4 Neon (XHigh)", "default": False, "default_effort": "xhigh", "efforts": ["low", "medium", "high", "xhigh"]},
        {"model": "gemini-4-carbon-high", "label": "Gemini 4 Carbon (High)", "default": False, "default_effort": "high", "efforts": ["low", "medium", "high"]},
        {"model": "claude-opus-5-5-high", "label": "Claude Opus 5.5 (High)", "default": False, "default_effort": "high", "efforts": ["low", "medium", "high"]},
        {"model": "claude-sonnet-5-5-high", "label": "Claude Sonnet 5.5 (High)", "default": False, "default_effort": "high", "efforts": ["low", "medium", "high"]},
    ],
}


def invalidate_model_catalog_cache(project_root: Path | None = None, backend: str = "") -> None:
    with _CATALOG_CACHE_LOCK:
        if project_root is None and not backend:
            _CATALOG_READS.clear()
            _CATALOG_CACHE.clear()
            return
        root_key = str(project_root.resolve()) if project_root is not None else ""
        canonical = canonical_headless_backend_id(backend) if backend else ""
        for key in _CATALOG_CACHE.keys() | _CATALOG_READS.keys():
            if (not root_key or key[0] == root_key) and (not canonical or key[1] == canonical):
                _CATALOG_READS.pop(key, None)
                _CATALOG_CACHE.pop(key, None)


def _probe_antigravity_models() -> list[dict[str, Any]]:
    binary = resolve_cli_binary("antigravity")
    if not binary:
        return []
    try:
        proc = subprocess.run(
            [binary, "models"],
            capture_output=True,
            text=True,
            timeout=6.0,
            check=False,
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    rows: list[dict[str, Any]] = []
    for raw in proc.stdout.splitlines():
        line = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]|\r[^\n]*", "", raw).strip()
        if not line or line.lower().startswith("fetching"):
            continue
        parts = re.split(r"\t+|\s{2,}", line, maxsplit=1)
        model_id = parts[0].strip()
        if not model_id or " " in model_id or len(model_id) > 128:
            continue
        label = parts[1].strip() if len(parts) > 1 else model_id
        efforts = ["low", "medium", "high", "xhigh"] if "neon" in model_id or "hydrogen" in model_id else ["low", "medium", "high"]
        default_effort = "xhigh" if model_id.endswith("-xhigh") else ("low" if model_id.endswith("-low") else ("medium" if model_id.endswith("-medium") else "high"))
        rows.append({
            "model": model_id,
            "label": label,
            "default": len(rows) == 0,
            "default_effort": default_effort,
            "efforts": efforts,
        })
    return rows


def provider_model_catalog(
    project_root: Path,
    *,
    backend: str = "codex-headless",
    state_dir: Path | None = None,
    thread_key: str = "",
    task_id: str = "",
    refresh: bool = False,
) -> dict[str, Any]:
    """Return cached model & reasoning-effort catalog for any of the 5 target providers."""
    canonical = canonical_headless_backend_id(backend) or str(backend or "codex-headless").strip()
    client = {"codex-headless": "codex", "claude-headless": "claude-code"}.get(canonical)
    if client:
        from zf.integrations.controller.model_catalog import web_catalog

        # Model admission and session defaults can change independently of the local cache.
        managed = web_catalog(project_root, client, state_dir=state_dir, thread_key=thread_key, task_id=task_id)
        if managed is not None:
            return {**managed, "schema_version": "kanban-model-catalog.v1", "supported": True,
                    "source": "runtime_profile", "cached": False}
    # Codex returns session-specific defaults alongside the model list.
    scope = (thread_key, task_id) if canonical == "codex-headless" else ("", "")
    cache_key = (str(project_root.resolve()), canonical, *scope, str(state_dir.resolve()) if state_dir else "")
    with _CATALOG_CACHE_LOCK:
        hit = _CATALOG_CACHE.get(cache_key)
        if not refresh and hit and time.monotonic() - hit[0] < _CATALOG_TTL_SECONDS:
            return {**hit[1], "cached": True}
        pending = _CATALOG_READS.get(cache_key)
        if pending is None:
            flight = _CATALOG_READS[cache_key] = Future()
    if pending is not None:
        return {**pending.result(), "cached": True}

    try:
        result = _local_catalog(project_root, canonical, state_dir, thread_key, task_id)
        with _CATALOG_CACHE_LOCK:
            if _CATALOG_READS.get(cache_key) is flight:
                _CATALOG_CACHE[cache_key] = (time.monotonic(), result)
        flight.set_result(result)
        return {**result, "cached": False}
    except BaseException as exc:
        flight.set_exception(exc)
        raise
    finally:
        with _CATALOG_CACHE_LOCK:
            if _CATALOG_READS.get(cache_key) is flight:
                del _CATALOG_READS[cache_key]


def _local_catalog(project_root: Path, canonical: str, state_dir: Path | None,
                   thread_key: str, task_id: str) -> dict[str, Any]:
    result: dict[str, Any] | None = None
    source = "curated"
    if canonical == "codex-headless":
        try:
            from zf.web.kanban_model_catalog import codex_model_catalog

            live = codex_model_catalog(
                project_root, state_dir=state_dir, thread_key=thread_key, task_id=task_id,
            )
            if isinstance(live, dict) and live.get("models"):
                defaults = live.get("session_defaults") or {"effort": None, "source": "provider_config"}
                if defaults.get("source") == "provider_config" and not defaults.get("model"):
                    defaults = {**defaults, "model": _CODEX_DEFAULT_MODEL}
                result = {
                    "schema_version": "kanban-model-catalog.v1",
                    "backend": canonical,
                    "supported": True,
                    "source": "provider_live",
                    "models": list(live["models"]),
                    "session_defaults": defaults,
                }
                source = "provider_live"
        except Exception:
            result = None
    elif canonical == "antigravity-headless":
        live_rows = _probe_antigravity_models()
        if live_rows:
            result = {
                "schema_version": "kanban-model-catalog.v1",
                "backend": canonical,
                "supported": True,
                "source": "provider_live",
                "models": live_rows,
                "session_defaults": {"model": live_rows[0]["model"], "effort": live_rows[0]["default_effort"], "source": "provider_cli"},
            }
            source = "provider_live"

    if result is None:
        desc = get_provider_descriptor(canonical)
        curated = [dict(row) for row in _CURATED_CATALOGS.get(canonical, [])]
        default_row = next((r for r in curated if r.get("default")), curated[0] if curated else None)
        result = {
            "schema_version": "kanban-model-catalog.v1",
            "backend": canonical,
            "supported": bool(curated or (desc and desc.supports_model_selection)),
            "source": source,
            "models": curated,
            "session_defaults": {
                "model": default_row["model"] if default_row else None,
                "effort": default_row["default_effort"] if default_row else None,
                "source": "curated_baseline",
            },
        }

    return result


# ── 2. Multimodal Image Inputs Resolution (MB3 P0 Fix) ───────────────────────

_IMAGE_MEDIA_PREFIX = "image/"
_MAX_IMAGE_BYTES = 10 * 1024 * 1024


def resolve_image_inputs_for_attachments(
    state_dir: Path,
    project_root: Path,
    attachment_refs: list[Any] | None,
    *,
    project_id: str = "",
) -> list[dict[str, str]]:
    """Resolve uploaded image attachments into provider-ready `image_inputs`."""
    if not attachment_refs:
        return []
    artifacts = AgentArtifactStore(state_dir, project_root=project_root)
    resolved: list[dict[str, str]] = []
    seen_paths: set[str] = set()
    for item in attachment_refs:
        if isinstance(item, Mapping):
            # Support direct inline data_url / path entries as well as artifact refs.
            data_url = str(item.get("data_url") or "").strip()
            media_type = str(item.get("media_type") or item.get("mime_type") or "").strip().lower()
            name = str(item.get("name") or item.get("logical_name") or "image").strip()
            if data_url.startswith("data:image/") and ";base64," in data_url:
                header, b64 = data_url.split(";base64,", 1)
                mt = header.removeprefix("data:") or media_type or "image/png"
                resolved.append({"media_type": mt, "data": b64, "base64": b64, "name": name})
                continue
            ref = str(item.get("version_id") or item.get("artifact_ref") or item.get("ref") or item.get("path") or "").strip()
        else:
            ref = str(item or "").strip()
        if not ref:
            continue
        path = _resolve_artifact_image_path(artifacts, state_dir, project_root, ref, project_id=project_id)
        if path is None or not path.is_file():
            continue
        key = str(path.resolve())
        if key in seen_paths:
            continue
        mime = (mimetypes.guess_type(path.name)[0] or "").lower()
        if not mime.startswith(_IMAGE_MEDIA_PREFIX):
            # Try artifact version media_type fallback
            mime = _lookup_artifact_media_type(artifacts, ref, project_id=project_id)
        if not mime.startswith(_IMAGE_MEDIA_PREFIX):
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if not raw or len(raw) > _MAX_IMAGE_BYTES:
            continue
        seen_paths.add(key)
        b64 = base64.b64encode(raw).decode("ascii")
        resolved.append({
            "path": key,
            "media_type": mime,
            "data": b64,
            "base64": b64,
            "name": path.name,
        })
    return resolved


def _lookup_artifact_media_type(artifacts: AgentArtifactStore, ref: str, *, project_id: str = "") -> str:
    clean = ref.removeprefix("artifact://").split("/")[-1].strip()
    if not clean:
        return ""
    try:
        version = artifacts.get(clean, project_id=project_id)
        if not artifacts.access_allowed(version, principal="kanban-agent"):
            return ""
        return str(version.get("media_type") or "").lower()
    except Exception:
        return ""


def _resolve_artifact_image_path(
    artifacts: AgentArtifactStore,
    state_dir: Path,
    project_root: Path,
    ref: str,
    *,
    project_id: str = "",
) -> Path | None:
    if ref.startswith("artifact://"):
        parts = ref.removeprefix("artifact://").split("/")
        version_id = parts[-1].strip()
        try:
            ver = artifacts.get(version_id, project_id=project_id)
            if not artifacts.access_allowed(ver, principal="kanban-agent"):
                return None
            storage_ref = str(ver.get("storage_ref") or "").strip()
            if storage_ref:
                candidate = Path(storage_ref)
                if not candidate.is_absolute():
                    candidate = (Path(state_dir) / candidate).resolve()
                return candidate
        except Exception:
            return None
    # Try direct version_id lookup
    if re.fullmatch(r"[A-Za-z0-9._-]{4,128}", ref):
        try:
            ver = artifacts.get(ref, project_id=project_id)
            if not artifacts.access_allowed(ver, principal="kanban-agent"):
                return None
            storage_ref = str(ver.get("storage_ref") or "").strip()
            if storage_ref:
                candidate = Path(storage_ref)
                if not candidate.is_absolute():
                    candidate = (Path(state_dir) / candidate).resolve()
                return candidate
        except Exception:
            pass
    # Safe relative/absolute path restricted to state_dir or project_root
    raw_path = Path(ref)
    if not raw_path.is_absolute():
        raw_path = (Path(project_root) / raw_path).resolve()
    else:
        raw_path = raw_path.resolve()
    allowed_roots = (Path(state_dir).resolve(), Path(project_root).resolve())
    if any(raw_path.is_relative_to(root) for root in allowed_roots) and raw_path.is_file():
        return raw_path
    return None


# ── 3. Blocking Real-Time Tool Approval Broker (MB6 P0 Fix) ──────────────────

@dataclass
class _PendingApprovalSlot:
    event: threading.Event


class ToolApprovalBroker:
    """In-process blocking rendezvous between provider tool callbacks and HTTP answers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._slots: dict[str, _PendingApprovalSlot] = {}
        self._session_allows: dict[str, dict[str, tuple[str, int, str]]] = {}

    def _session_granted(self, store: AgentTurnStore, scope: str, key: str) -> bool:
        # A provider can reuse its session ID after a project at the same path
        # is rebuilt. A process-local grant needs its original durable receipt.
        with self._lock:
            grant = self._session_allows.get(scope, {}).get(key)
        if grant is None:
            return False
        iid, revision, turn = grant
        try:
            item = store.get_interaction(iid, revision=revision)
        except AgentTurnNotFound:
            return False
        if (item["turn_id"] != turn or item["kind"] != "tool_approval" or item["status"] != "answered"
                or item["response"].get("decision") != "allow_session"):
            return False
        with self._lock:
            return self._session_allows.get(scope, {}).get(key) == grant

    def clear_session(self, session_scope: str) -> None:
        with self._lock:
            self._session_allows.pop(session_scope, None)

    def revoke_directories(self, state: Path, thread: str) -> int:
        from zf.web.project_command_tools import directory_prefix

        prefix = directory_prefix(state, thread)
        with self._lock:
            scopes = [key for key in self._session_allows if key.startswith(prefix)]
            for key in scopes:
                self._session_allows.pop(key)
            return len(scopes)

    def request_and_wait(
        self,
        *,
        state_dir: Path,
        turn_id: str,
        attempt_id: str = "",
        session_scope: str = "",
        tool_name: str,
        tool_input: Any,
        directory_command: str = "",
        options: list[dict[str, Any]] | None = None,
        timeout_s: float = 300.0,
        on_created: Any = None,
        backend: str = "",
        workspace: str = "",
    ) -> dict[str, Any]:
        tool_key = digest_json([tool_name, tool_input])
        store = AgentTurnStore(state_dir)

        def live() -> bool:
            turn = store.get(turn_id)
            return bool(attempt_id and turn["current_attempt_id"] == attempt_id
                        and turn["state"] in ("claimed", "running"))

        if not live():
            return {"decision": "deny", "reason": "inactive provider attempt"}
        if session_scope and self._session_granted(store, session_scope, tool_key):
            return {"decision": "allow", "scope": "session_cached"}
        sanitized_input = redact_obj(tool_input)
        interaction_id = new_runtime_id("interaction")
        slot = _PendingApprovalSlot(event=threading.Event())
        # Register first so a quick answer cannot miss the waiting callback.
        with self._lock:
            self._slots[interaction_id] = slot
        try:
            interaction, _ = store.request_interaction(
                turn_id=turn_id, attempt_id=attempt_id, interaction_id=interaction_id,
                kind="tool_approval", expires_at=lease_expiry(timeout_s),
                request={
                    "origin": "provider_tool", "backend": backend, "workspace": workspace,
                    "tool": str(tool_name or "tool"), "args_digest": digest_json(sanitized_input),
                    "title": f"Approve {tool_name or 'tool'}", "input": sanitized_input,
                    "session_allowed": bool(session_scope),
                    **({"directory_command": redact_obj(directory_command)} if directory_command else {}),
                    "options": list(options or [
                        {"id": "allow_once", "label": "Allow once", "behavior": "allow"},
                        *([{"id": "allow_session", "label": "Allow for session", "behavior": "allow"}]
                          if session_scope else []),
                        {"id": "deny", "label": "Decline", "behavior": "deny"},
                    ]),
                    "supports_decline_words": True,
                },
            )
            if callable(on_created):
                try:
                    on_created(interaction)
                except Exception:
                    pass  # An observer cannot abandon the authoritative pending request.
            while True:
                slot.event.wait(timeout=0.5)
                current = store.get_interaction(interaction_id)
                if current["status"] == "answered":
                    break
                if current["status"] == "expired" or (
                    current["status"] == "pending" and utc_now() >= interaction["expires_at"]
                ):
                    current = store.expire_provider_approval(interaction_id)
                    if current["status"] == "answered":
                        break
                    return {"decision": "deny", "reason": "approval timed out"}
                if current["status"] != "pending" or slot.event.is_set():
                    return {"decision": "deny", "reason": current["status"]}
            if not live():
                return {"decision": "deny", "reason": "inactive provider attempt"}
            resp = dict(current["response"])
            decision = str(resp.get("decision") or resp.get("option_id") or "deny").strip().lower()
            if decision == "allow_session" and session_scope:
                with self._lock:
                    self._session_allows.setdefault(session_scope, {})[tool_key] = (
                        interaction_id, current["revision"], turn_id,
                    )
                resp["decision"] = "allow"
            elif decision == "allow_once":
                resp["decision"] = "allow"
            else:
                resp["decision"] = "deny"
            return resp
        finally:
            with self._lock:
                self._slots.pop(interaction_id, None)

    def resolve(self, interaction_id: str, response: Mapping[str, Any]) -> bool:
        with self._lock:
            slot = self._slots.get(str(interaction_id))
            if slot is None or slot.event.is_set():
                return False
            slot.event.set()
            return True


TOOL_APPROVAL_BROKER = ToolApprovalBroker()


# ── 4. Queue Edit Lease & Reorder (MB4) ──────────────────────────────────────

class QueueEditLeaseManager:
    """Prevents background dispatch from consuming a queued item while the user edits it."""

    def __init__(self, *, default_ttl_s: float = 120.0) -> None:
        self._ttl_s = default_ttl_s
        self._lock = threading.Lock()
        self._leases: dict[str, tuple[str, float]] = {}

    def acquire(self, queue_id: str, *, owner: str = "web", ttl_s: float | None = None) -> dict[str, Any]:
        now = time.monotonic()
        expires = now + (ttl_s if ttl_s is not None else self._ttl_s)
        with self._lock:
            self._prune(now)
            self._leases[queue_id] = (owner, expires)
        return {"queue_id": queue_id, "owner": owner, "leased": True, "ttl_seconds": int(ttl_s or self._ttl_s)}

    def release(self, queue_id: str, *, owner: str = "web", require_lease: bool = False) -> None:
        with self._lock:
            self._prune(time.monotonic())
            held = self._leases.get(queue_id)
            if (held and held[0] != owner) or (require_lease and not held):
                raise ValueError("queue edit lease expired or changed")
            self._leases.pop(queue_id, None)

    def is_leased(self, queue_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            return queue_id in self._leases

    def leased_ids(self) -> list[str]:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            return sorted(self._leases.keys())

    def _prune(self, now: float) -> None:
        for qid, (_owner, exp) in list(self._leases.items()):
            if exp <= now:
                self._leases.pop(qid, None)


QUEUE_EDIT_LEASES = QueueEditLeaseManager()


def lease_queued_item(
    state_dir: Path, *, project_id: str, queue_id: str, owner: str, release: bool,
) -> dict[str, Any]:
    # Take the same write lock as both dispatch paths before checking or publishing a lease.
    with transaction(state_dir) as conn:
        row = conn.execute(
            "SELECT state FROM webchat_queue WHERE project_id = ? AND queue_id = ?", (project_id, queue_id),
        ).fetchone()
        if row is None:
            raise KeyError(queue_id)
        if release:
            QUEUE_EDIT_LEASES.release(queue_id, owner=owner)
            return {"queue_id": queue_id, "leased": False}
        if row["state"] != "queued" or QUEUE_EDIT_LEASES.is_leased(queue_id):
            raise ValueError("queued item changed or is being edited")
        return QUEUE_EDIT_LEASES.acquire(queue_id, owner=owner)


def update_queued_item(
    state_dir: Path, *, project_id: str, queue_id: str, message: str, owner: str = "web",
) -> dict[str, Any]:
    text = str(message or "").strip()
    if not text:
        raise ValueError("queued message cannot be empty")
    now = utc_now()
    with transaction(state_dir) as conn:
        row = conn.execute(
            "SELECT * FROM webchat_queue WHERE queue_id = ? AND project_id = ?",
            (queue_id, project_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"queued item not found: {queue_id}")
        if str(row["state"]) != "queued":
            raise ValueError(f"queued item {queue_id} is no longer editable (state={row['state']})")
        conn.execute(
            "UPDATE webchat_queue SET message = ?, updated_at = ? WHERE queue_id = ?",
            (text, now, queue_id),
        )
        updated = conn.execute("SELECT * FROM webchat_queue WHERE queue_id = ?", (queue_id,)).fetchone()
        QUEUE_EDIT_LEASES.release(queue_id, owner=owner, require_lease=owner != "web")
    return {
        "queue_id": str(updated["queue_id"]),
        "thread_id": str(updated["thread_id"]),
        "message": str(updated["message"]),
        "state": str(updated["state"]),
        "updated_at": str(updated["updated_at"]),
    }


def reorder_queued_items(
    state_dir: Path, *, project_id: str, thread_id: str, queue_ids: list[str], conversation_id: str = "",
) -> list[str]:
    clean_ids = [str(qid).strip() for qid in queue_ids]
    if not clean_ids or len(set(clean_ids)) != len(clean_ids):
        raise ValueError("expected a complete ordered queue without duplicates")
    with transaction(state_dir) as conn:
        rows = conn.execute(
            "SELECT queue_id, conversation_id, state FROM webchat_queue WHERE project_id = ? AND thread_id = ? "
            "AND state IN ('queued', 'steering') AND (? = '' OR conversation_id = ?)",
            (project_id, thread_id, conversation_id, conversation_id),
        ).fetchall()
        if (len({row["conversation_id"] for row in rows}) != 1
                or {row["queue_id"] for row in rows} != set(clean_ids)
                or any(row["state"] != "queued" or QUEUE_EDIT_LEASES.is_leased(row["queue_id"]) for row in rows)):
            raise ValueError("queue changed or is being edited")
        now = utc_now()
        conn.executemany(
            "UPDATE webchat_queue SET queue_position = ?, updated_at = ? WHERE queue_id = ? AND state = 'queued'",
            ((position, now, qid) for position, qid in enumerate(clean_ids, 1)),
        )
    return clean_ids


# ── 5. Turn Parts Hydration & Structured Diagnostics (MB8) ───────────────────

def hydrate_turn_times(turns: AgentTurnStore, rows: list[dict[str, Any]]) -> None:
    """Project wall time from first claim through settlement, excluding the initial queue."""
    if not rows:
        return
    ids = [row["turn_id"] for row in rows]
    placeholders = ",".join("?" for _ in ids)
    with connect(turns.state_dir) as conn:
        starts = dict(conn.execute(
            f"SELECT turn_id, created_at FROM webchat_attempt WHERE attempt_no=1 AND turn_id IN ({placeholders})",
            ids,
        ))
    for row in rows:
        if start := starts.get(row["turn_id"]):
            row["started_at"] = start
            if row["state"] in TURN_TERMINAL_STATES:
                row["ended_at"] = row["updated_at"]


def hydrate_recent_turn_parts(
    turns: AgentTurnStore,
    turn_rows: list[dict[str, Any]],
    *,
    max_turns: int = 24,
    max_parts_per_turn: int = 80,
) -> dict[str, list[dict[str, Any]]]:
    """Hydrate persisted `webchat_part` records so page refresh never drops tool/thinking traces."""
    hydrated: dict[str, list[dict[str, Any]]] = {}
    # AgentTurnStore.list_turns returns the newest turn first.
    for row in turn_rows[:max_turns]:
        tid = str(row.get("turn_id") or "")
        if not tid:
            continue
        try:
            # Providers may send a status record per token. Read a bounded tail and fold
            # adjacent public deltas in this projection only. Keep the durable replay intact.
            cursor = int(row.get("stream_cursor") or 0)
            limit = min(1000, max(max_parts_per_turn, min(cursor, max_parts_per_turn * 4)))
            replayed = turns.replay_parts(tid, after_seq=max(0, cursor - limit), limit=limit)
            parts = []
            for item in replayed.get("items") or replayed.get("parts") or []:
                note = (item.get("refs") or {}).get("commentary_id") if item.get("kind") == "status" else None
                if note and parts and (parts[-1].get("refs") or {}).get("commentary_id") == note:
                    previous = parts[-1]
                    previous["content"] = (previous.get("content", previous.get("preview", ""))
                                           + (item.get("preview") or ""))[:12000]
                    previous["created_at"] = item.get("created_at")
                else:
                    parts.append(dict(item))
            if parts:
                hydrated[tid] = parts[-max_parts_per_turn:]
        except Exception:
            continue
    return hydrated


def build_turn_diagnostics(
    turn: Mapping[str, Any], parts: list[dict[str, Any]] | None = None, *, events: Sequence[ZfEvent] = (),
) -> dict[str, Any]:
    """Build LoopForge-inspired staged failure/execution diagnostics for any turn."""
    state = str(turn.get("state") or "")
    reason = str(turn.get("terminal_reason") or "")
    # The store also records normal transitions such as provider_completed.
    lower = "" if state in {"completed", "waiting_input"} else reason.lower()
    request = turn.get("request") or {}
    inputs = request.get("payload") or {}
    text_only = inputs.get("text_only") is True
    stage, kind = "execution", "runtime" if lower else ""
    inference = "unknown"
    tools = "disabled" if text_only else "untested"
    remediation = "Inspect the latest output before retrying." if lower else ""
    if "sandbox" in lower or "bwrap" in lower:
        stage, kind, tools = "orchestration", "tool_sandbox", "blocked"
        if "before model inference" in lower:
            inference = "not_started"
        remediation = "Check the host sandbox prerequisites for the selected provider."
    elif any(tok in lower for tok in ("rate limit", "429", "quota", "usage limit")):
        stage, kind, inference = "provider", "provider_quota", "rejected"
        remediation = "Wait for provider quota reset or hand off this thread to another provider."
    elif re.search(r"\b(401|403|unauthorized|forbidden|oauth|login|auth|authentication)\b|"
                   r"credential|api[ _-]?key|not logged in|invalid token|/login", lower):
        stage, kind, inference = "provider", "provider_credentials", "rejected"
        remediation = "Check the selected provider's native login or configured credentials."
    elif any(tok in lower for tok in ("timeout", "timed out", "connection", "eof", "broken pipe")):
        stage, kind = "connection", "provider_connection"
        remediation = "Check provider connectivity and confirm delivery before retrying."
    elif any(tok in lower for tok in ("command is unavailable", "not found", "binary", "missing_cli", "no such file")):
        stage, kind = "setup", "provider_setup"
        remediation = "Verify the selected coding CLI is installed on PATH or switch to an available provider."
    elif any(tok in lower for tok in ("permission", "drift")):
        stage, kind, tools = "orchestration", "tool_permissions", "blocked"
        remediation = "Review the selected permission profile and pending approvals."
    elif any(tok in lower for tok in ("json", "protocol", "rpc", "acp")):
        stage, kind = "protocol", "provider_protocol"
        remediation = "Inspect provider stderr or upgrade the CLI to a verified protocol version."

    counters = {}
    token_scope = "unavailable"
    for event in reversed(events):
        if event.type not in {"agent.session.run.completed", "agent.session.run.failed", "agent.session.run.started"}:
            continue
        payload = event.payload
        if payload.get("run_id") != turn.get("turn_id") or any(
            payload.get(key) != turn.get(key) for key in ("project_id", "thread_id", "conversation_id", "backend")
        ):
            continue
        if event.type != "agent.session.run.started":
            usage = payload.get("usage") or {}
            accounting = normalize_provider_usage(usage, backend=turn["backend"])
            counters = accounting["turn"]
            if "input_tokens" in counters or "output_tokens" in counters:
                last_only = (turn["backend"] == "codex-headless" and accounting["mode"] != "per_turn"
                             and not usage.get("codex_turn_usage"))
                token_scope = "last_request" if last_only else "turn"
        break
    if state == "completed" and token_scope != "unavailable":
        inference = "completed"
    elif any(counters.get(key, 0) for key in ("input_tokens", "output_tokens")):
        inference = "observed"
    if tools == "untested" and any(p.get("kind") == "tool_result" for p in parts or []):
        tools = "observed"
    credentials = "unknown"
    if kind == "provider_credentials":
        credentials = "rejected"
    elif inference in {"observed", "completed"}:
        credentials = "accepted"
    from zf.web.main_agent_history import context_diagnostics
    context_stats = context_diagnostics(turn, events)
    return {
        **({"context_usage": context_stats} if context_stats else {}),
        "schema_version": "main-bot-diagnostics.v1",
        "error_kind": kind,
        "web_authorization": "accepted" if inputs.get("source") == "main-bot" else "unknown",
        "provider_credentials": credentials,
        "inference": inference,
        "tool_execution": tools,
        "model": str(inputs.get("model") or ""),
        "tokens_in": counters.get("input_tokens"),
        "tokens_out": counters.get("output_tokens"),
        "token_scope": token_scope,
        "turn_id": str(turn.get("turn_id") or ""),
        "backend": str(turn.get("backend") or ""),
        "state": state,
        "stage": stage,
        "terminal_reason": redact_text(reason),
        "remediation": remediation,
        "provider_session_id": str(turn.get("provider_session_id") or ""),
        "permission_profile": str(turn.get("permission_profile") or ""),
        "part_count": len(parts or []),
        "created_at": str(turn.get("created_at") or ""),
        "updated_at": str(turn.get("updated_at") or ""),
        "cli_available": bool(resolve_cli_binary(str(turn.get("backend") or ""))),
    }


__all__ = [
    "MainBotThreadMetaStore",
    "QUEUE_EDIT_LEASES",
    "TOOL_APPROVAL_BROKER",
    "build_turn_diagnostics",
    "execute_thread_clear",
    "execute_thread_compact",
    "hydrate_recent_turn_parts",
    "hydrate_turn_times",
    "invalidate_model_catalog_cache",
    "lease_queued_item",
    "provider_model_catalog",
    "reorder_queued_items",
    "resolve_image_inputs_for_attachments",
    "update_queued_item",
]
