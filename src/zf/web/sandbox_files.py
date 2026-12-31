"""Bounded project snapshots. The workspace is the only writer of the real checkout."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import stat

from zf.web.managed_project_tools import _validate

FILE_LIMIT = 4 * 1024 * 1024
TOTAL = 16 * 1024 * 1024
COUNT = 2048
FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
JOURNAL = ".zf-sandbox-recovery"


def valid(part: str) -> None:
    _validate(part)
    if (part.lower().endswith((".key", ".pem", ".jks", ".p12", ".pfx", ".kubeconfig", ".env", ".sqlite", ".db"))
            or part.lower() in {"kubeconfig", "id_rsa", "id_ed25519", "auth.json", "session.json", "config.json.enc"}
            or "/" in part or len(part.encode()) > 255):
        raise ValueError("Protected filename")


def decode(files: dict, excluded: str = "") -> dict[str, bytes]:
    if not isinstance(files, dict) or len(files) > COUNT:
        raise ValueError
    result = {}
    size = 0
    for name, value in files.items():
        if not isinstance(name, str) or not isinstance(value, str) or len(name) > 1024:
            raise ValueError
        parts = name.split("/")
        if len(parts) > 24 or parts[0] == excluded:
            raise ValueError
        for part in parts:
            valid(part)
        data = base64.b64decode(value, validate=True)
        size += len(data)
        if len(data) > FILE_LIMIT or size > TOTAL:
            raise ValueError
        result[name] = data
    return result


def _read(fd: int, name: str) -> bytes:
    with open(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > FILE_LIMIT:
            raise ValueError
        data = stream.read(FILE_LIMIT + 1)
        if len(data) != info.st_size or os.fstat(stream.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise ValueError
        return data


def snapshot(root: int, excluded: str = "", *, output: bool = False) -> dict[str, str]:
    total = count = 0
    files = {}

    def visit(fd, prefix):
        nonlocal total, count
        with os.scandir(fd) as entries:
            for entry in entries:
                name = entry.name
                if not prefix and name == JOURNAL:
                    raise ValueError("Unfinished write requires recovery")
                if not prefix and name == excluded:
                    if output:
                        raise ValueError
                    continue
                try:
                    valid(name)
                except ValueError:
                    if output and name not in {".pytest_cache", "__pycache__", ".mypy_cache", ".ruff_cache"}:
                        raise
                    continue
                count += 1
                path = prefix + name
                if count > COUNT or path.count("/") >= 24 or len(path) > 1024:
                    raise ValueError
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    child = os.open(name, FLAGS, dir_fd=fd)
                    try:
                        if any(_exists(child, marker) for marker in (".git", "zf.yaml", "zf.yml")):
                            raise ValueError("Nested project boundary")
                        visit(child, path + "/")
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode):
                    data = _read(fd, name)
                    total += len(data)
                    if total > TOTAL:
                        raise ValueError
                    files[path] = base64.b64encode(data).decode("ascii")
                else:
                    raise ValueError("Links and special files are not supported")

    fd = os.open(".", FLAGS, dir_fd=root)
    try:
        visit(fd, "")
    finally:
        os.close(fd)
    return files


def _exists(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


@contextmanager
def _parent(root, path, created):
    *parts, leaf = path.split("/")
    fd = os.open(".", FLAGS, dir_fd=root)
    try:
        for i, part in enumerate(parts):
            try:
                child = os.open(part, FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if created is None:
                    raise
                os.mkdir(part, 0o700, dir_fd=fd)
                created.append("/".join(parts[:i + 1]))
                child = os.open(part, FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            if any(_exists(fd, marker) for marker in (".git", "zf.yaml", "zf.yml")):
                raise ValueError
        yield fd, leaf
    finally:
        os.close(fd)


def _stage(fd, name, data, mode=0o600):
    with open(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=fd), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def writeback(root: int, excluded: str, before: dict, after: dict) -> None:
    """Journal originals before replacing files. Never overwrite a concurrent creator on rollback."""
    import fcntl

    old, new = decode(before, excluded), decode(after, excluded)
    changes = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    fd = os.open(".", FLAGS, dir_fd=root)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if snapshot(fd, excluded) != before:
            raise ValueError("Stale project snapshot")
        if not changes:
            return
        os.mkdir(JOURNAL, 0o700, dir_fd=fd)
        journal = os.open(JOURNAL, FLAGS, dir_fd=fd)
        try:
            _stage(journal, "paths.json", json.dumps(changes).encode())
            os.fsync(journal)
            os.fsync(fd)
            _commit(fd, journal, changes, old, new)
        finally:
            os.close(journal)
    finally:
        os.close(fd)


def _commit(root, journal, changes, old, new):
    moved, written, created = set(), {}, []
    clean = False
    try:
        for index, path in enumerate(changes):
            with _parent(root, path, created) as (fd, name):
                mode = 0o600
                if path in old:
                    backup = str(index)
                    os.rename(name, backup, src_dir_fd=fd, dst_dir_fd=journal)
                    moved.add(index)
                    os.fsync(journal)
                    if _read(journal, backup) != old[path]:
                        raise ValueError
                    mode = os.stat(backup, dir_fd=journal).st_mode & 0o777
                if path in new:
                    stage = "new-" + secrets.token_hex(12)
                    _stage(journal, stage, new[path], mode)
                    os.link(stage, name, src_dir_fd=journal, dst_dir_fd=fd, follow_symlinks=False)
                    written[index] = os.stat(stage, dir_fd=journal).st_ino
                    os.unlink(stage, dir_fd=journal)
                os.fsync(fd)
        clean = True
    except Exception:
        for index in sorted(moved | written.keys(), reverse=True):
            with _parent(root, changes[index], None) as (fd, name):
                if index in written:
                    if (os.stat(name, dir_fd=fd, follow_symlinks=False).st_ino != written[index]
                            or _read(fd, name) != new[changes[index]]):
                        raise ValueError("Concurrent edit; retain journal")
                    os.unlink(name, dir_fd=fd)
                if index in moved:
                    os.link(str(index), name, src_dir_fd=journal, dst_dir_fd=fd, follow_symlinks=False)
        for path in reversed(created):
            with _parent(root, path, None) as (fd, name):
                os.rmdir(name, dir_fd=fd)
        clean = True
        raise
    finally:
        if clean:
            for name in os.listdir(journal):
                os.unlink(name, dir_fd=journal)
            os.rmdir(JOURNAL, dir_fd=root)
            os.fsync(root)
