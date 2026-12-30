"""Read bounded, dispatch-bound evidence from the resident Antigravity CLI."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sqlite3

from zf.runtime import antigravity_session_observer as observer
from zf.runtime.provider_failure import ProviderFailure, parse_failure


@dataclass(frozen=True)
class NativeOutcome:
    conversation: str
    index: int
    input_index: int
    fingerprint: str
    failure: ProviderFailure | None = None
    response: bool = False

    def resumed(self, previous: dict) -> bool:
        return (self.response and self.conversation == previous.get("conversation")
                and self.index > self.input_index > previous.get("step", -1))


def _timestamp(metadata: bytes) -> datetime | None:
    # Step metadata field 1 is a protobuf Timestamp with int64 seconds.
    if not isinstance(metadata, bytes) or metadata[:1] != b"\x0a" or metadata[2:3] != b"\x08":
        return None
    seconds = 0
    for shift, byte in enumerate(metadata[3:13]):
        seconds |= (byte & 127) << (7 * shift)
        if not byte & 128:
            return datetime.fromtimestamp(seconds, timezone.utc)
    return None


def latest_outcome(row: dict, session_id: str) -> NativeOutcome | None:
    """Ignore foreign sessions, old turns, unsupported schemas and partial writes."""
    if row.get("backend") != "antigravity" or not re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session_id,
    ):
        return None
    path = observer.ANTIGRAVITY_CLI_HOME / "conversations" / (session_id + ".db")
    briefing = str(row.get("briefing_ref") or "")
    sent = observer.parse_iso_epoch(str(row.get("sent_at") or ""))
    if not Path(briefing).is_absolute() or not sent:
        return None
    try:
        if not path.is_file() or path.resolve() != path:
            return None
        stat = path.stat()
        if stat.st_uid != os.getuid():
            return None
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            # Bound work on a busy or unexpectedly large conversation.
            db.set_progress_handler(lambda: 1, 250_000)
            last = db.execute(
                "SELECT idx,step_type,substr(step_payload,1,16384),substr(metadata,1,32) "
                "FROM steps ORDER BY idx DESC LIMIT 1"
            ).fetchone()
            if not last or last[1] not in (15, 17):
                return None
            inputs = db.execute(
                "SELECT idx,substr(step_payload,1,16384),substr(metadata,1,32) FROM steps "
                "WHERE step_type=14 ORDER BY idx DESC LIMIT 8"
            ).fetchall()
        observed = _timestamp(last[3])
        if (not observed or observed.timestamp() < int(sent)
                or observed.timestamp() > datetime.now(timezone.utc).timestamp() + 5
                or not isinstance(last[2], bytes) or not last[2]):
            return None
        for _, data, meta in inputs:
            at = _timestamp(meta)
            if not at or at.timestamp() < int(sent) - 2 or at > observed:
                return None
            if re.search(re.escape(briefing.encode()) + rb"(?=\.?[;,\s\x00-\x1f]|\.?$)", data):
                break
            # Only scheduler continuation prompts may follow the bound briefing.
            nudge = f"/briefings/{row['instance_id']}-{row['task_id']}-completion-nudge"
            if nudge.encode() not in data and data.strip() != b"continue":
                return None
        else:
            return None
        identity = f"{session_id}:{stat.st_dev}:{stat.st_ino}"
        return NativeOutcome(
            hashlib.sha256(identity.encode()).hexdigest(), last[0], inputs[0][0],
            hashlib.sha256(last[2]).hexdigest(),
            parse_failure(last[2], observed) if last[1] == 17 else None, last[1] == 15,
        )
    except (sqlite3.Error, OSError, OverflowError, TypeError, ValueError, RuntimeError):
        return None
