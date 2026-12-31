"""Write one receipt per upstream attempt in the guard-only writable volume."""

import hmac
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

DATABASE = Path("/run/zaofu-model-receipts/requests.sqlite3")
LEGACY_ID = re.compile(r"req_[A-Za-z0-9_-]{16,120}")
CODEX_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def response_id(headers, codex):
    # CPAMP maps x-oai-request-id to trace.openai_request_id. A proxy's generic
    # UUID or its short CPA trace cannot stand in for that upstream identity.
    candidate = headers.get("x-oai-request-id", "")
    if CODEX_ID.fullmatch(candidate) or LEGACY_ID.fullmatch(candidate):
        return candidate
    for name in (("openai-request-id", "x-request-id") if codex else ("request-id", "x-request-id")):
        candidate = headers.get(name, "")
        if LEGACY_ID.fullmatch(candidate):
            return candidate
    return None


def begin_request(path, grant):
    attempt = str(uuid4())
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS requests (grant_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL, "
            "provider_id TEXT, seen_at INTEGER NOT NULL)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS requests_age ON requests(seen_at)")
        db.execute("CREATE TABLE IF NOT EXISTS attempt_receipts (attempt_id TEXT PRIMARY KEY, "
                   "grant_id TEXT NOT NULL, provider_id TEXT, proof TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS receipts_grant ON attempt_receipts(grant_id)")
        now = int(time.time())
        # Historical requests had a saturated count (1 or 2). Their absent attempts
        # remain absent, so upgrading cannot turn an incomplete grant into a proof.
        db.execute("DELETE FROM attempt_receipts WHERE grant_id IN "
                   "(SELECT grant_id FROM requests WHERE seen_at < ?)", (now - 172800,))
        db.execute("DELETE FROM requests WHERE seen_at < ?", (now - 172800,))
        db.execute("INSERT INTO requests VALUES (?,1,NULL,?) ON CONFLICT(grant_id) DO UPDATE SET "
                   "attempts=attempts+1, provider_id=NULL, seen_at=excluded.seen_at", (grant, now))
        db.execute("INSERT INTO attempt_receipts(attempt_id,grant_id) VALUES (?,?)", (attempt, grant))
    return attempt


def observe_response(path, grant, attempt, upstream_id, key):
    if not upstream_id or not (LEGACY_ID.fullmatch(upstream_id) or CODEX_ID.fullmatch(upstream_id)):
        return
    message = f"zaofu.guard-receipt.v1/{grant}/{attempt}/{upstream_id}".encode("ascii")
    proof = hmac.digest(key.encode("ascii"), message, "sha256").hex()
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        recorded = db.execute("UPDATE attempt_receipts SET provider_id=?,proof=? WHERE grant_id=? "
                              "AND attempt_id=? AND provider_id IS NULL", (upstream_id, proof, grant, attempt))
        if recorded.rowcount:
            db.execute("UPDATE requests SET provider_id=? WHERE grant_id=? AND attempts=1", (upstream_id, grant))


def request_proofs(grant, path=DATABASE):
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            rows = db.execute("SELECT r.attempts,a.attempt_id,a.provider_id,a.proof FROM requests r "
                              "JOIN attempt_receipts a USING(grant_id) WHERE r.grant_id=? "
                              "ORDER BY a.attempt_id LIMIT 257", (grant,)).fetchall()
    except sqlite3.Error:
        return None
    if not rows or len(rows) != rows[0][0] or len(rows) > 256 or any(not row[3] for row in rows):
        return None
    return [dict(attempt_id=attempt, request_id=rid, proof=proof) for _, attempt, rid, proof in rows]


def single_request(grant, path=DATABASE):
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute(
                "SELECT provider_id FROM requests WHERE grant_id=? AND attempts=1", (grant,)
            ).fetchone()
    except sqlite3.Error:
        return None
    # Legacy grants retain their original request-ID grammar.
    return row[0] if row and LEGACY_ID.fullmatch(row[0] or "") else None
