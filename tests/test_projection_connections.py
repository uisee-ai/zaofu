"""Idle Web projections must release workspace files before runtime admission."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gc
import multiprocessing
from multiprocessing.connection import Connection
import os
from pathlib import Path
import sqlite3

import pytest

from zf.runtime.environment_resources import register_environment_resources
from zf.web.projection_worker import ProjectionJob, _serve
from zf.web.projections import read_model
from zf.web.projections.sqlite_reader import connect_readonly
from zf.web.projections.workbench_cache import WorkbenchProjectionCache


def _serve_without_collection(pipe: Connection) -> None:
    # A long-lived worker can sit idle between two GC cycles.
    gc.disable()
    _serve(pipe)


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="Linux workspace holder detection")
def test_idle_projection_worker_releases_projects_before_first_registration(tmp_path: Path) -> None:
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_serve_without_collection, args=(child,))
    process.start()
    child.close()
    try:
        for name, group in (("a", "board"), ("b", "board-cards")):
            project = tmp_path / name
            state = project / "custom-state"
            state.mkdir(parents=True)
            parent.send(ProjectionJob(state, project, group))
            assert parent.poll(20), "projection did not finish"
            assert parent.recv()["state"] == "ready"
            assert read_model.db_path(state).is_file()
        for name in ("b", "a"):
            assert process.is_alive()
            register_environment_resources(tmp_path / name, [".venv", "web/node_modules"])
    finally:
        parent.close()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)


def _projection_database(database: str | Path, tmp_path: Path) -> bool:
    # Writers use local paths, readers use file: URIs. Ignore unrelated SQLite users.
    directory = tmp_path / "projections"
    return str(database).startswith((str(directory) + os.sep, directory.resolve().as_uri() + "/"))


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[sqlite3.Connection]:
    """Keep real connections alive so a finalizer cannot mask a missing close."""
    opened = []
    connect = sqlite3.connect

    def track(database, *args, **kwargs):
        conn = connect(database, *args, **kwargs)
        if _projection_database(database, tmp_path):
            opened.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", track)
    return opened


def assert_closed(connections: list[sqlite3.Connection]) -> None:
    assert connections
    for conn in connections:
        try:
            # SQL execution can fail a thread check even on a closed connection.
            _ = conn.in_transaction
        except sqlite3.ProgrammingError as exc:
            assert "closed" in str(exc)
        else:
            raise AssertionError("projection connection still open")


def test_tracking_isolates_foreign_sqlite_and_detects_unclosed_projection(tmp_path, connections):
    def unrelated_query() -> None:
        other = sqlite3.connect(":memory:")
        other.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(unrelated_query).result()

    conn = read_model._connect(read_model.db_path(tmp_path))
    try:
        assert connections == [conn]
        with pytest.raises(AssertionError, match="still open"):
            assert_closed(connections)
    finally:
        conn.close()
    assert_closed(connections)


def test_cached_projection_persists_then_releases(tmp_path, connections):
    read_model.set_cached_projection(tmp_path, "board", kind="board", source_seq=2, payload={"value": 1})
    assert read_model.get_cached_projection(tmp_path, "board", source_seq=2)["value"] == 1
    assert_closed(connections)


def test_rebuild_rolls_back_and_releases_on_failure(tmp_path, monkeypatch, connections):
    read_model.rebuild(tmp_path)

    def fail(conn, key, value):
        conn.execute("UPDATE projection_meta SET value='999' WHERE key='source_seq'")
        raise RuntimeError("interrupted projection")

    monkeypatch.setattr(read_model, "_set_meta", fail)
    with pytest.raises(RuntimeError, match="interrupted projection"):
        read_model.rebuild(tmp_path)
    with connect_readonly(read_model.db_path(tmp_path)) as conn:
        assert read_model._meta(conn)["source_seq"] == "0"
    assert_closed(connections)


def test_workbench_releases_fingerprint_hit_and_query_connections(tmp_path, connections):
    cache = WorkbenchProjectionCache(tmp_path)
    cache.rebuild()
    assert cache.query_needs_you()["items"] == []
    assert cache.query_deliveries()["items"] == []
    assert_closed(connections)


@pytest.mark.parametrize("readonly", [False, True])
def test_connection_setup_failure_releases_file(tmp_path, monkeypatch, connections, readonly):
    class FailPragma(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.startswith("PRAGMA"):
                raise sqlite3.OperationalError("interrupted setup")
            return super().execute(sql, *args)

    path = read_model.db_path(tmp_path)
    path.parent.mkdir()
    path.touch()
    connect = sqlite3.connect

    def inject_failure(database, *args, **kwargs):
        if _projection_database(database, tmp_path):
            kwargs["factory"] = FailPragma
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", inject_failure)
    with pytest.raises(sqlite3.OperationalError, match="interrupted setup"):
        if readonly:
            with connect_readonly(path):
                pytest.fail("setup should fail")
        else:
            read_model.rebuild(tmp_path)
    assert_closed(connections)
