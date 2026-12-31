"""A CI check waits in the originating conversation, independent of any product verdict."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from contextlib import closing
from pathlib import Path

from fastapi import HTTPException

from zf.core.events import EventWriter
from zf.core.events.factory import event_log_from_project
from zf.runtime.call_result_envelope import write_immutable_json_sidecar
from zf.runtime.checkout_service import service_output
from zf.runtime.sidecar_refs import hydrate_sidecar_ref
from zf.web.agent_runtime_db import connect, database_path, digest_json, dumps, loads, transaction, utc_now
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import git_output

_KEYS = ("repository", "head", "run_id", "step", "check")
_TTL = 86400


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _text(value, length=160, required=True):
    if (not isinstance(value, str) or len(value) > length or (required and not value.strip())
            or service_output(value) != value or any(ord(c) < 32 for c in value)):
        raise ValueError("Use short, non-sensitive CI fields.")
    return value.strip()


def _ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS main_agent_ci (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, thread TEXT NOT NULL,
        binding TEXT UNIQUE NOT NULL, secret_hash TEXT NOT NULL, expires INTEGER NOT NULL,
        payload TEXT NOT NULL, receipt TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT ''
    )""")


def ci_summary(state_dir: Path, project_id: str, thread_id: str, *, limit: int | None = 50) -> list[dict]:
    if not database_path(state_dir).exists():
        return []
    with closing(connect(state_dir)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='main_agent_ci'").fetchone():
            return []
        rows = db.execute("SELECT id,payload,evidence,receipt,expires FROM main_agent_ci WHERE project=? AND thread=? "
                          "ORDER BY rowid DESC LIMIT ?", (project_id, thread_id, -1 if limit is None else limit)).fetchall()
    results = []
    for row in rows:
        data = loads(row["payload"], {})
        if not row["evidence"] and row["expires"] < time.time():
            data["status"] = "expired"
        if row["evidence"]:
            try:
                ref = loads(row["evidence"], {})
                evidence = hydrate_sidecar_ref(state_dir, ref).payload
                if (row["id"] != data["id"] or ref["ref"] != data["evidence_ref"]
                        or digest_json(evidence) != row["receipt"] or evidence["result"] != data["status"]
                        or any(evidence[k] != data[k] for k in (*_KEYS, "id"))):
                    raise ValueError("Invalid evidence binding.")
                data.update({key: evidence[key] for key in ("summary", "failed_tests", "source_ref")})
            except (KeyError, TypeError, ValueError, OSError):
                data.update(status="needs_evidence", evidence_ref="")
        results.append(data)
    return results


def create_wait(ctx, project, thread, body):
    checkout = _text(body.get("checkout_id"))
    cwd = resolve_checkout(ctx.project_root, checkout)
    identity = {k: _text(body.get(k)) for k in _KEYS}
    if not re.fullmatch(r"[\w.\-]+(?:/[\w.\-]+)*", identity["repository"]):
        raise ValueError("Use a repository slug such as org/repository.")
    if identity["head"] != git_output(cwd, "rev-parse", "HEAD"):
        raise ValueError("The commit changed. Refresh before creating the CI wait.")
    key = secrets.token_hex(16)
    secret = secrets.token_urlsafe(36)
    data = {**identity, "id": key, "checkout_id": checkout, "status": "waiting",
            "created_at": utc_now(), "evidence_ref": ""}
    binding = digest_json([identity, checkout, project, thread])
    with transaction(ctx.state_dir) as db:
        _ensure(db)
        old = db.execute("SELECT * FROM main_agent_ci WHERE binding=?", (binding,)).fetchone()
        if old:
            if old["receipt"] or old["expires"] > time.time():
                raise ValueError("This check already exists. Refresh its status.")
            db.execute("UPDATE main_agent_ci SET binding=id WHERE id=?", (old["id"],))
        db.execute("INSERT INTO main_agent_ci(id,project,thread,binding,secret_hash,expires,payload)"
                   " VALUES(?,?,?,?,?,?,?)",
                   (key, project, thread, binding, _digest(secret), int(time.time()) + _TTL, dumps(data)))
    # Only the creator sees the capability. It cannot access Web actions or any other wait.
    return {**data, "callback_token": secret}


def receive(ctx, project: str, key: str, token: str, body: dict) -> dict:
    denied = HTTPException(403, "No valid CI callback for this check.")
    if not token or not re.fullmatch(r"[0-9a-f]{32}", key) or not database_path(ctx.state_dir).is_file():
        raise denied
    with transaction(ctx.state_dir) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='main_agent_ci'").fetchone():
            raise denied
        row = db.execute("SELECT * FROM main_agent_ci WHERE id=? AND project=?", (key, project)).fetchone()
        if not row or not hmac.compare_digest(row["secret_hash"], _digest(token)) or row["expires"] < time.time():
            raise denied
        data = loads(row["payload"], {})
        if any(body.get(k) != data[k] for k in _KEYS):
            raise ValueError("The callback does not match the registered CI step.")
        if set(body) - {*_KEYS, "result", "summary", "source_ref", "failed_tests"}:
            raise ValueError("Unexpected CI fields.")
        result = body.get("result")
        tests = body.get("failed_tests", [])
        if result not in ("passed", "failed", "needs_input") or not isinstance(tests, list) or len(tests) > 40:
            raise ValueError("Expected a CI outcome and a bounded list of failed tests.")
        evidence = {**{k: data[k] for k in _KEYS}, "id": key, "result": result,
                    "summary": _text(body.get("summary", ""), 1600, False),
                    "source_ref": _text(body.get("source_ref", ""), 512, False),
                    "failed_tests": [_text(t, 240) for t in tests]}
        if result == "passed" and tests:
            raise ValueError("A successful check cannot include failed tests.")
        fingerprint = digest_json(evidence)
        if row["receipt"]:
            if row["receipt"] != fingerprint:
                raise ValueError("Conflicting results for the same CI check.")
            return {"id": key, "status": data["status"], "duplicate": True}
        if not evidence["source_ref"] or not evidence["summary"]:
            data["status"] = "needs_evidence"
            db.execute("UPDATE main_agent_ci SET payload=? WHERE id=?", (dumps(data), key))
            return {"id": key, "status": "needs_evidence", "duplicate": False}
        ref = write_immutable_json_sidecar(ctx.state_dir, evidence, root="main-agent/ci",
                                           kind="ci-check", schema_version="ci-check.v1", created_by="ci")
        data.update(status=result, evidence_ref=ref["ref"], received_at=utc_now())
        db.execute("UPDATE main_agent_ci SET payload=?, receipt=?, evidence=? WHERE id=?",
                   (dumps(data), fingerprint, dumps(ref), key))
        EventWriter(event_log_from_project(ctx.state_dir, config=ctx.config)).emit(
            "web.action.completed", actor="web", payload={
                "action": "main-agent-ci-result", "ok": True, "project_id": project, "thread_id": row["thread"],
                "check_id": key, "checkout_id": data["checkout_id"], "head": data["head"],
                "result": result, "evidence_ref": ref,
            },
        )
    return {"id": key, "status": result, "duplicate": False}
