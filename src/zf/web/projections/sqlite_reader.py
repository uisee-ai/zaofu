"""Read-only connections: a query must not initialize or maintain the store."""

from contextlib import closing, contextmanager
from collections.abc import Iterator
from pathlib import Path
import sqlite3


@contextmanager
def connect_readonly(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        yield conn
