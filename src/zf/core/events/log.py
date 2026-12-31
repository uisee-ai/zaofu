"""EventLog — append-only JSONL event store with lazy date archival.

Layout (active+archive):

    .zf/events.jsonl           ← today's active file
    .zf/events/<date>.jsonl    ← historical archived days

Rotation happens lazily on append(): if active file's mtime is not
today, it gets moved to an immutable event segment. Same-day collisions
keep separate files so durable byte positions retain their file identity.
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from zf.core.events.model import ZfEvent
from zf.core.events.offset import EventOffset, current_offset, read_tail
from zf.core.events.rotation import archive_segment, rotate_by_date
from zf.core.state.locks import locked_path
from zf.core.state.rotation import list_archives

if TYPE_CHECKING:
    from zf.core.security.signing import EventSigner


_READ_ALL_CACHE: dict[tuple, tuple] = {}
# R11-1 (2026-07-03): append-fold companion. _READ_ALL_CACHE is exact-key
# (mtime,size) so EVERY append invalidated it and forced a full re-decode of
# archives+active for all ~16 read_all consumers (metrics, channel projection,
# run archive, ...). events.jsonl is append-only and archives are immutable,
# so when the archive inventory is unchanged and the active file only grew we
# decode just the tail. Keyed by (path, signer, allow_unsigned) — stable
# across appends.
_READ_ALL_FOLD: dict[tuple, dict] = {}
# Recent-day consumers repeatedly read the active file independently of
# read_all. Cache that file separately so appends only decode the new tail.
_READ_ACTIVE_FOLD: dict[tuple, dict] = {}


def _fast_copy_json(value):
    """Fast deep copy for JSON-shaped payload trees, falling back to deepcopy."""
    value_type = type(value)
    if value_type is str or value_type is int or value_type is float or value_type is bool or value is None:
        return value
    if value_type is dict:
        return {k: _fast_copy_json(v) for k, v in value.items()}
    if value_type is list:
        return [_fast_copy_json(item) for item in value]
    return deepcopy(value)


def _clone_event(event: ZfEvent) -> ZfEvent:
    payload = event.payload
    return ZfEvent(
        type=event.type,
        id=event.id,
        ts=event.ts,
        actor=event.actor,
        task_id=event.task_id,
        payload=_fast_copy_json(payload) if type(payload) is dict else deepcopy(payload),
        causation_id=event.causation_id,
        correlation_id=event.correlation_id,
        origin=event.origin,
    )


def _copy_events(
    events: tuple[ZfEvent, ...] | list[ZfEvent],
    event_types: Collection[str] | None = None,
    *,
    limit: int | None = None,
) -> list[ZfEvent]:
    """Select a tail before copying bodies; retain integrity diagnostics in selection."""
    selected = events if event_types is None else [
        event for event in events
        if event.type in event_types or event.type == "event.malformed"
    ]
    if limit is not None:
        selected = selected[-limit:] if limit else []
    return [_clone_event(event) for event in selected]


def _boundary_marker(path: Path, offset: int) -> bytes | None:
    """Remember the old complete-line boundary across truncate-and-regrow."""
    import hashlib

    if offset <= 0:
        return b""
    try:
        with path.open("rb") as handle:
            if offset <= 8 * 1024 * 1024:
                data = handle.read(offset)
                if len(data) != offset:
                    return None
                return hashlib.blake2b(data, digest_size=16).digest()
            head = handle.read(65536)
            handle.seek(max(0, offset // 2 - 32768))
            mid = handle.read(65536)
            handle.seek(max(0, offset - 65536))
            tail = handle.read(65536)
    except OSError:
        return None
    if len(tail) != 65536:
        return None
    h = hashlib.blake2b(digest_size=16)
    h.update(head)
    h.update(mid)
    h.update(tail)
    return h.digest()


class EventLedgerAdvanced(ValueError):
    """A conditional append lost its original ledger position."""


class EventLog:
    def __init__(
        self,
        path: Path,
        *,
        signer: "EventSigner | None" = None,
        allow_unsigned: bool = False,
        durable_observer: Callable[[ZfEvent], None] | None = None,
    ) -> None:
        self.path = path
        self.signer = signer
        self.durable_observer = durable_observer
        # Read-path tolerance: when a signer is configured, plain
        # (non-envelope) lines are rejected as event.malformed unless the
        # project explicitly opted in to legacy tolerance. Without this,
        # appending one unsigned line bypasses signing entirely (I1).
        self.allow_unsigned = allow_unsigned
        self._index_synced_stat: tuple[int, int, int, int] | None = None
        self.index = self._build_index()

    def _log_stat_signature(self) -> tuple[int, int, int, int] | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return (0, 0, 0, 0)
        except OSError:
            return None
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

    def index_is_fresh(self) -> bool:
        """Return True only when the in-process EventIndex matches on-disk events.jsonl."""
        if self.index is None or self.signer is not None:
            return False
        if self._index_synced_stat is None:
            return False
        return self._log_stat_signature() == self._index_synced_stat

    def _build_index(self):
        # Lazy import to avoid a hard dependency cycle during minimal
        # imports; the index is a pure projection and is optional.
        try:
            from zf.core.events.index import EventIndex
        except ImportError:
            return None
        index_path = self.path.parent / "event_index.json"
        index = EventIndex(path=index_path)
        try:
            index.load()
        except Exception:
            pass
        return index

    @property
    def _archive_dir(self) -> Path:
        """Archive sibling directory: .zf/events/ for .zf/events.jsonl."""
        return self.path.parent / self.path.stem

    def append(self, event: ZfEvent, *, expected_offset: EventOffset | None = None,
               allow_intervening: frozenset[str] = frozenset()) -> None:
        with locked_path(self.path):
            pre_stat = self._log_stat_signature()
            if expected_offset is not None:
                actual = self.current_offset()
                if actual != expected_offset or actual.identity != expected_offset.identity:
                    safe = False
                    if (allow_intervening and actual.identity == expected_offset.identity
                            and 0 < actual - expected_offset <= 256 * 1024):
                        tail, consumed = self._parse_tail(self.path, expected_offset, actual)
                        safe = (consumed == actual - expected_offset and bool(tail) and
                                all(row.type in allow_intervening for row in tail))
                    if not safe:
                        raise EventLedgerAdvanced("event ledger advanced before conditional append; retry the same request")
            from zf.core.events.append_witness import observe_append, signature, witness_path
            observed = signature(self.path) if witness_path(self.path).exists() else None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            rotate_by_date(self.path)
            self._rotate_by_size_if_needed()
            line = self._encode(event)
            prefix = ""
            try:
                with self.path.open("rb") as previous:
                    previous.seek(0, os.SEEK_END)
                    if previous.tell():
                        previous.seek(-1, os.SEEK_END)
                        if previous.read(1) != b"\n":
                            # Keep the unknown tail uncommitted even if it is
                            # complete JSON without its terminating newline.
                            prefix = "!\n"
            except FileNotFoundError:
                pass
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(prefix + line + "\n")
                if self.durable_observer is not None:
                    f.flush()
                    os.fsync(f.fileno())
            if observed is not None:
                observe_append(self.path, observed)
            if self.durable_observer is not None:
                # Required configured observation is not a best-effort diagnostic projector.
                # A failed queue append leaves the occurrence replayable and propagates failure.
                self.durable_observer(event)
            post_stat = self._log_stat_signature()
        if self.index is not None:
            try:
                was_synced = (
                    self._index_synced_stat is not None
                    and pre_stat == self._index_synced_stat
                ) or (self._index_synced_stat is None and pre_stat == (0, 0, 0, 0))
                self.index.observe(event)
                if was_synced and post_stat is not None:
                    self._index_synced_stat = post_stat
                else:
                    self._index_synced_stat = None
                # Flush at coarse cadence — every 5 observes — to keep
                # append latency low while still surfacing the index
                # file early enough that short-lived runs (e.g. tests,
                # E2E smoke) see a representative snapshot. Graceful
                # shutdown should call ``EventLog.close()`` for a final
                # flush. Best-effort: persistence failure is non-fatal
                # because rebuild is possible.
                count = len(self.index._event_by_id)
                if count == 1 or count % 5 == 0:
                    self.index.flush()
            except Exception:
                pass

    def close(self) -> None:
        """Best-effort flush of the in-process index to disk."""
        if self.index is not None:
            try:
                self.index.flush()
            except Exception:
                pass

    def _rotate_by_size_if_needed(self) -> bool:
        raw_limit = os.environ.get("ZF_EVENT_LOG_MAX_ACTIVE_BYTES", "").strip()
        if not raw_limit:
            return False
        try:
            max_bytes = int(raw_limit)
        except ValueError:
            return False
        if max_bytes <= 0 or not self.path.exists():
            return False
        try:
            stat = self.path.stat()
        except OSError:
            return False
        if stat.st_size < max_bytes:
            return False
        day = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
        archive_segment(self.path, day, numbered=True)
        return True

    def _encode(self, event: ZfEvent) -> str:
        event_json = event.to_json()
        if self.signer is None:
            return event_json
        sig = self.signer.sign(event_json)
        envelope = {"event": json.loads(event_json), "sig": sig}
        return json.dumps(envelope, ensure_ascii=False)

    def _decode(self, line: str) -> ZfEvent | None:
        """Decode one complete JSONL line. Invalid JSON, signatures or schema
        return a synthetic ``event.malformed`` ZfEvent in-memory so
        callers of ``read_all`` can surface the corruption; nothing is
        written back to disk, so repeated reads stay idempotent."""
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            return self._malformed(line, exc)
        if isinstance(obj, dict) and "event" in obj and "sig" in obj:
            # Signed envelope. Verify if we have a signer; else accept as-is.
            event_dict = obj["event"]
            sig = obj["sig"]
            if not isinstance(event_dict, dict) or (
                self.signer is not None and not isinstance(sig, str)
            ):
                return self._malformed(line, ValueError("malformed signed event envelope"))
            event_json = json.dumps(event_dict, ensure_ascii=False, sort_keys=False)
            if self.signer is not None and not self.signer.verify(event_json, sig):
                # Try the canonical encoding the signer would produce
                try:
                    fresh_json = ZfEvent.from_dict(event_dict).to_json()
                except (TypeError, KeyError, ValueError, AttributeError) as exc:
                    return self._malformed(line, exc)
                if not self.signer.verify(fresh_json, sig):
                    return self._malformed(line, ValueError("event signature verification failed"))
            try:
                return ZfEvent.from_dict(event_dict)
            except (TypeError, KeyError, ValueError, AttributeError) as e:
                return self._malformed(line, e)
        # Legacy plain event — schema validation before constructing ZfEvent.
        if self.signer is not None and not self.allow_unsigned:
            # Fail-closed: a signed log must not accept unsigned lines,
            # otherwise injecting one plain `judge.passed` line defeats
            # the entire signing feature. Surfaced (not silently dropped)
            # so operators see the tamper signal.
            return self._malformed(
                line,
                ValueError("unsigned event line rejected: event signing is enabled"),
            )
        if not isinstance(obj, dict):
            return self._malformed(line, TypeError("top-level must be object"))
        if "type" not in obj or not isinstance(obj.get("type"), str):
            return self._malformed(line, TypeError("missing or non-string `type`"))
        payload = obj.get("payload")
        if payload is not None and not isinstance(payload, dict):
            return self._malformed(line, TypeError("`payload` must be a dict"))
        try:
            return ZfEvent.from_dict(obj)
        except (json.JSONDecodeError, TypeError) as e:
            return self._malformed(line, e)

    def decode_line(self, line: str) -> ZfEvent | None:
        """Decode one raw JSONL line using this log's signer.

        Raw-tail consumers such as EventWatcher and Web SSE use this
        instead of assuming every line is a plain event JSON object.
        """
        return self._decode(line.strip())

    @staticmethod
    def _malformed(line: str, error: Exception) -> ZfEvent:
        """Synthetic in-memory event representing a bad log line.

        Not written to disk: repeated reads generate the same synthetic
        event from the same bad line, keeping counts bounded and avoiding
        append-during-decode recursion.
        """
        import hashlib

        return ZfEvent(
            id="malformed-" + hashlib.sha256(line.encode("utf-8", errors="replace")).hexdigest()[:24],
            ts="1970-01-01T00:00:00+00:00",
            type="event.malformed",
            actor="zf-cli",
            payload={
                "line": line[:200],
                "error": str(error),
                "ledger_integrity": "unknown",
            },
        )

    def current_offset(self) -> EventOffset:
        return current_offset(self.path)

    def read_from_offset(
        self, offset: int, *, through: int | None = None,
    ) -> tuple[list[ZfEvent], EventOffset]:
        """Read complete events, following bound offsets across lazy rotation.

        ``through`` pins a pushed watcher batch so callback appends remain
        unconsumed. Bare legacy integers still address the active file only.
        """
        complete, new_offset = read_tail(self.path, offset, through=through)
        events: list[ZfEvent] = []
        for raw in complete.split(b"\n"):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            ev = self._decode(line)
            if ev is not None:
                events.append(ev)
        return events, new_offset

    def _parse_file(self, path: Path) -> list[ZfEvent]:
        events, _consumed = self._parse_file_consumed(path)
        return events

    def _parse_file_consumed(self, path: Path) -> tuple[list[ZfEvent], int]:
        """Parse a log file; also return how many bytes were consumed.

        The consumed offset (last complete line boundary) lets read_all's
        fold cache decode only the appended tail on the next call."""
        if not path.exists():
            return [], 0
        try:
            snapshot_size = path.stat().st_size
        except FileNotFoundError:
            return [], 0
        # Bound reads to the size observed before opening. A concurrent
        # append is picked up on the next fold, and an unterminated final row
        # remains unconsumed. Streaming avoids retaining another full copy of
        # large archived ledgers and their split byte strings in memory.
        events: list[ZfEvent] = []
        consumed = 0
        try:
            with path.open("rb") as stream:
                while consumed < snapshot_size:
                    raw = stream.readline(snapshot_size - consumed)
                    if not raw or not raw.endswith(b"\n"):
                        break
                    consumed += len(raw)
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    ev = self._decode(line)
                    if ev is not None:
                        events.append(ev)
        except FileNotFoundError:
            return [], 0
        return events, consumed

    def _parse_tail(self, path: Path, offset: int, snapshot_size: int) -> tuple[list[ZfEvent], int]:
        """Decode only bytes [offset, snapshot_size) — the appended tail."""
        try:
            with path.open("rb") as f:
                f.seek(offset)
                data = f.read(max(0, snapshot_size - offset))
        except (FileNotFoundError, OSError):
            return [], 0
        last_newline = data.rfind(b"\n")
        if last_newline < 0:
            return [], 0
        data = data[: last_newline + 1]
        events: list[ZfEvent] = []
        for raw in data.split(b"\n"):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            ev = self._decode(line)
            if ev is not None:
                events.append(ev)
        return events, len(data)

    def _read_all_cached(self) -> tuple[tuple[ZfEvent, ...] | list[ZfEvent], bool]:
        """Return (events, needs_copy) backed by the process-wide fold cache.

        Signed logs always re-read and re-verify bytes on disk and return freshly
        parsed objects (`needs_copy=False`). Unsigned logs reuse the cached tuple
        (`needs_copy=True`) so read-only callers can skip copying entirely.
        """
        # Signed reads must reverify actual bytes on disk so in-place tampering
        # that preserves size/mtime cannot hide behind the fold cache.
        if self.signer is not None:
            events: list[ZfEvent] = []
            for f in list_archives(self._archive_dir, suffix=".jsonl"):
                events.extend(self._parse_file(f))
            active_events, _ = self._parse_file_consumed(self.path)
            events.extend(active_events)
            return events, False
        try:
            stat = self.path.stat()
            identity = (stat.st_dev, stat.st_ino)
            file_marker = _boundary_marker(self.path, stat.st_size)
            key = (
                str(self.path.resolve()),
                identity,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
                stat.st_size,
                file_marker,
                "unsigned",
                self.allow_unsigned,
            )
        except OSError:
            identity = None
            key = None
        if key is not None:
            cached = _READ_ALL_CACHE.get(key)
            if cached is not None:
                return cached, True
        try:
            archive_inventory = tuple(
                (str(f), f.stat().st_size)
                for f in list_archives(self._archive_dir, suffix=".jsonl")
            )
        except OSError:
            archive_inventory = None
        fold_key = None if key is None else (key[0], key[1], key[6], key[7])
        if (
            fold_key is not None
            and archive_inventory is not None
        ):
            entry = _READ_ALL_FOLD.get(fold_key)
            if (
                entry is not None
                and entry["archives"] == archive_inventory
                and key[4] >= entry["consumed"]
                and _boundary_marker(self.path, entry["consumed"]) == entry.get("marker")
            ):
                # Append-only tail: decode just the new bytes.
                tail, tail_bytes = self._parse_tail(
                    self.path, entry["consumed"], key[4],
                )
                folded = entry["events"] + tuple(tail) if tail else entry["events"]
                marker = _boundary_marker(self.path, entry["consumed"] + tail_bytes)
                if marker is not None:
                    _READ_ALL_FOLD[fold_key] = {
                        "archives": entry["archives"],
                        "consumed": entry["consumed"] + tail_bytes,
                        "events": folded,
                        "marker": marker,
                    }
                    if len(_READ_ALL_CACHE) > 8:
                        _READ_ALL_CACHE.clear()
                    _READ_ALL_CACHE[key] = folded
                return folded, True
        events = []
        # Archives in chronological order (oldest first)
        for f in list_archives(self._archive_dir, suffix=".jsonl"):
            events.extend(self._parse_file(f))
        # Today's active file
        active_events, consumed = self._parse_file_consumed(self.path)
        events.extend(active_events)
        if key is not None:
            if len(_READ_ALL_CACHE) > 8:
                _READ_ALL_CACHE.clear()
            events_tuple = tuple(events)
            _READ_ALL_CACHE[key] = events_tuple
            marker = _boundary_marker(self.path, consumed)
            if archive_inventory is not None and marker is not None:
                while len(_READ_ALL_FOLD) > 8:
                    _READ_ALL_FOLD.pop(next(iter(_READ_ALL_FOLD)))
                _READ_ALL_FOLD[fold_key] = {
                    "archives": archive_inventory,
                    "consumed": consumed,
                    "events": events_tuple,
                    "marker": marker,
                }
            return events_tuple, True
        return events, False

    def read_all_readonly(self) -> tuple[ZfEvent, ...]:
        """Return a read-only snapshot of all events without per-event cloning.

        Callers MUST NOT mutate any returned ZfEvent or its payload dict.
        """
        events, _needs_copy = self._read_all_cached()
        return events if isinstance(events, tuple) else tuple(events)

    def read_all(self) -> list[ZfEvent]:
        """Read archives (oldest first) + today's active file.

        Process-wide mtime+size cache: snapshot composition fans out into
        30+ projections that each construct an EventLog and re-read the same
        append-only file (2026-06-11 profile: 15 full reads / 91k json.loads
        per snapshot). events.jsonl is append-only, so (mtime_ns, size) is a
        sound freshness key. Signer identity joins the key because _decode
        verifies with a specific key; otherwise one signer can poison another
        signer's read cache for the same file. Returns freshly copied events so
        callers may mutate the list or payloads safely.
        """
        events, needs_copy = self._read_all_cached()
        if not needs_copy:
            return list(events)
        return _copy_events(events, None)

    def events_for_task(self, task_id: str, *, limit: int | None = None) -> list[ZfEvent]:
        """Return events for one task using the task index when complete.

        Large long-horizon runs commonly render task timelines and recovery
        packets by task id. The index path avoids repeatedly scanning the
        whole event log; fallback preserves correctness whenever the cache is
        missing, stale, or incomplete.
        """
        if self.index_is_fresh():
            try:
                cached = self.index.events_for_task(task_id, limit=limit)
            except Exception:
                cached = None
            if cached is not None:
                return cached
        events = [event for event in self.read_all_readonly() if event.task_id == task_id]
        if limit is not None:
            events = events[-limit:] if limit else []
        return _copy_events(events, None)

    def read_days(
        self, last_days: int = 1, *, event_types: Collection[str] | None = None,
        limit: int | None = None,
    ) -> list[ZfEvent]:
        """Read only the last N days of events.

        last_days=1 → today (active) only
        last_days=N → today + most recent (N-1) archive days

        Optional type selection copies only relevant bodies, preserving their
        full contents and order. Integrity diagnostics remain in that selection.
        ``limit`` returns its last N events across the whole day window, including
        diagnostics in that tail; zero returns none. Active bodies outside the
        requested tail are not copied. The default retains the full window.
        """
        if limit is not None and limit < 0:
            raise ValueError("event tail limit must be non-negative")
        events: list[ZfEvent] = []
        if last_days > 1:
            for f in list_archives(
                self._archive_dir,
                last_days=last_days - 1,
                suffix=".jsonl",
            ):
                archived = self._parse_file(f)
                events.extend(archived if event_types is None else _copy_events(archived, event_types))
        events.extend(self._read_active_cached(event_types=event_types, limit=limit))
        if limit is not None:
            events = events[-limit:] if limit else []
        return events

    def _read_active_cached(
        self, *, event_types: Collection[str] | None = None,
        limit: int | None = None,
    ) -> list[ZfEvent]:
        # Signed reads must reverify the actual bytes, even when file metadata
        # was deliberately preserved after tampering.
        if self.signer is not None:
            events = self._parse_file(self.path)
            return (
                events if event_types is None and limit is None
                else _copy_events(events, event_types, limit=limit)
            )
        try:
            stat = self.path.stat()
        except OSError:
            return []
        key = (str(self.path.resolve()), self.allow_unsigned)
        identity = (stat.st_dev, stat.st_ino)
        entry = _READ_ACTIVE_FOLD.get(key)
        if entry is not None and entry["identity"] == identity:
            if entry["size"] == stat.st_size and entry["mtime"] == stat.st_mtime_ns:
                return _copy_events(entry["events"], event_types, limit=limit)
            if (
                stat.st_size > entry["size"]
                and stat.st_size >= entry["consumed"]
                and _boundary_marker(self.path, entry["consumed"]) == entry["marker"]
            ):
                tail, consumed = self._parse_tail(self.path, entry["consumed"], stat.st_size)
                try:
                    after = self.path.stat()
                except OSError:
                    _READ_ACTIVE_FOLD.pop(key, None)
                    return []
                if (after.st_dev, after.st_ino) != identity or after.st_size < stat.st_size:
                    _READ_ACTIVE_FOLD.pop(key, None)
                    events = self._parse_file(self.path)
                    return (
                        events if event_types is None and limit is None
                        else _copy_events(events, event_types, limit=limit)
                    )
                if not consumed:
                    # A partial line or transient read failure must be retried.
                    return _copy_events(entry["events"], event_types, limit=limit)
                events = entry["events"] + tuple(tail) if tail else entry["events"]
                marker = _boundary_marker(self.path, entry["consumed"] + consumed)
                if marker is None:
                    return _copy_events(events, event_types, limit=limit)
                _READ_ACTIVE_FOLD[key] = {
                    "identity": identity, "size": stat.st_size, "mtime": stat.st_mtime_ns,
                    "consumed": entry["consumed"] + consumed, "events": events, "marker": marker,
                }
                return _copy_events(events, event_types, limit=limit)
        events, consumed = self._parse_file_consumed(self.path)
        if not consumed and stat.st_size:
            return (
                events if event_types is None and limit is None
                else _copy_events(events, event_types, limit=limit)
            )
        marker = _boundary_marker(self.path, consumed)
        if marker is None:
            return (
                events if event_types is None and limit is None
                else _copy_events(events, event_types, limit=limit)
            )
        while len(_READ_ACTIVE_FOLD) >= 8 and key not in _READ_ACTIVE_FOLD:
            _READ_ACTIVE_FOLD.pop(next(iter(_READ_ACTIVE_FOLD)))
        _READ_ACTIVE_FOLD[key] = {
            "identity": identity, "size": stat.st_size, "mtime": stat.st_mtime_ns,
            "consumed": consumed, "events": tuple(events), "marker": marker,
        }
        return _copy_events(events, event_types, limit=limit)

    def get_causation_chain(self, event_id: str) -> list[ZfEvent]:
        """Return the causal ancestors of an event in chronological order.

        Walks the causation_id chain backwards from the target event
        until it hits an event with causation_id=None or the chain
        becomes unresolvable. Returns [oldest_ancestor, ..., target].

        Returns an empty list if event_id is not found. Has a cycle
        guard: self-references or loops are truncated safely.
        """
        all_events = self.read_all_readonly()
        by_id = {e.id: e for e in all_events}
        if event_id not in by_id:
            return []
        chain: list[ZfEvent] = []
        seen_ids: set[str] = set()
        current_id: str | None = event_id
        while current_id and current_id in by_id and current_id not in seen_ids:
            seen_ids.add(current_id)
            chain.append(by_id[current_id])
            current_id = by_id[current_id].causation_id
        return _copy_events(list(reversed(chain)), None)

    def query(
        self,
        *,
        type: str | None = None,
        event_type: str | None = None,
        task_id: str | None = None,
        actor: str | None = None,
        last: int | None = None,
    ) -> list[ZfEvent]:
        if type is not None and event_type is not None and type != event_type:
            raise ValueError("type and event_type filters must match when both are set")
        effective_type = type if type is not None else event_type
        if task_id is not None:
            events = self.events_for_task(task_id)
            already_copied = True
        else:
            events = list(self.read_all_readonly())
            already_copied = False
        if effective_type is not None:
            events = [e for e in events if e.type == effective_type]
        if actor is not None:
            events = [e for e in events if e.actor == actor]
        if last is not None:
            events = events[-last:] if last else []
        return events if already_copied else _copy_events(events, None)

    def count(self) -> int:
        return len(self.read_all_readonly())
