"""Keep only exact upstream response IDs in a guard-writable, tenant-read-only volume."""

import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

DATABASE = Path("/run/zaofu-model-receipts/requests.sqlite3")
ID = re.compile(r"req_[A-Za-z0-9_-]{16,120}")


def begin_request(path, grant):
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS requests (grant_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL, "
            "provider_id TEXT, seen_at INTEGER NOT NULL)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS requests_age ON requests(seen_at)")
        now = int(time.time())
        # Even the longest reservation expires in 24 hours.
        db.execute("DELETE FROM requests WHERE seen_at < ?", (now - 172800,))
        db.execute(
            "INSERT INTO requests VALUES (?,1,NULL,?) ON CONFLICT(grant_id) DO UPDATE SET "
            "attempts=2, provider_id=NULL, seen_at=excluded.seen_at",
            (grant, now),
        )


def observe_response(path, grant, upstream_id):
    if ID.fullmatch(upstream_id or ""):
        with closing(sqlite3.connect(path, timeout=2)) as db, db:
            db.execute(
                "UPDATE requests SET provider_id=? WHERE grant_id=? AND attempts=1",
                (upstream_id, grant),
            )


def single_request(grant, path=DATABASE):
    try:
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            row = db.execute(
                "SELECT provider_id FROM requests WHERE grant_id=? AND attempts=1",
                (grant,),
            ).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row and ID.fullmatch(row[0] or "") else None
