"""User-confirmed regression runs with a fixed runner, version checks and immutable output."""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from zf.core.state.locks import FileLock
from zf.runtime.checkout_service import service_output
from zf.runtime.environment_usage import environment_in_use
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, digest_json, dumps, loads, transaction, utc_now
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import capture_workspace_tree, git_output, preview_workspace_tree

_MAX_OUTPUT = 256_000
_TEST_FILE = re.compile(r"(?:.+\.(?:test|spec)\.[cm]?js|(?:test_.+|.+_test)\.py)$")


def _argv(path: str) -> list[str]:
    if path.endswith(".py"):
        # Do not let a project-local pytest.py replace the reviewed test runner.
        return [sys.executable, "-I", "-B", "-m", "pytest", "-p", "no:cacheprovider",
                "-o", "addopts=", "-q", "--", "./" + path]
    return ["node", "--test", "--test-reporter=tap", "--", "./" + path]


def available_tests(
    state_dir: Path, cwd: Path, tree: str, env: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Offer only regular test files from the previewed project subtree."""
    listing = git_output(cwd, "ls-tree", "-rz", tree, "--", ".", env=env)
    items = []
    for record in filter(None, listing.split("\0")):
        attrs, path = record.split("\t", 1)
        if (not attrs.startswith("100") or not _TEST_FILE.fullmatch(Path(path).name)
                or not path.isprintable() or service_output(path) != path
                or any(c in path for c in "*?[]{}\\:")):
            continue
        source = cwd / path
        if (source.resolve() != source or not source.is_file()
                or state_dir.is_relative_to(cwd) and source.is_relative_to(state_dir)):
            continue
        items.append({"path": path, "blob": attrs.split()[2], "command": shlex.join(_argv(path))})
    return items


def _run_test(cwd: Path, path: str) -> tuple[str, int | None, str]:
    env = {k: os.environ[k] for k in ("LANG", "LC_ALL", "TZ") if k in os.environ}
    env["PATH"] = os.pathsep.join(
        p for p in os.get_exec_path() if os.path.isabs(p) and not Path(p).resolve().is_relative_to(cwd)
    ) or os.defpath
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    source = cwd / path
    if source.resolve() != source or not source.is_file():
        return "changed", None, "The selected test file changed."
    with tempfile.TemporaryDirectory(prefix="zf-regression-") as home, tempfile.TemporaryFile() as output:
        env.update(HOME=home, TMPDIR=home, PYTHONDONTWRITEBYTECODE="1")
        try:
            proc = subprocess.Popen(
                _argv(path), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
        except OSError:
            return "unavailable", None, "The selected test runner could not start."
        try:
            code = proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            return "timeout", None, "Independent check timed out after 60 seconds."
        output.seek(0)
        data = output.read(_MAX_OUTPUT + 1)
    if len(data) > _MAX_OUTPUT:
        return "inconclusive", code, "Test output exceeded the evidence limit."
    log = service_output(data.decode(errors="replace"))
    if path.endswith(".py"):
        passed = re.search(r"\b[1-9]\d* passed\b", log)
        failed = re.search(r"\b[1-9]\d* failed\b", log)
    else:
        passed = re.search(r"^# pass [1-9]\d*$", log, re.M)
        failed = re.search(r"^# fail [1-9]\d*$", log, re.M)
    status = "passed" if code == 0 and passed else "failed" if code == 1 and failed else "inconclusive"
    return status, code, log


def review_checks(
    state_dir: Path, *, project_id: str, thread_id: str, checkout_id: str, tree: str, head: str,
) -> list[dict[str, Any]]:
    conn = connect(state_dir)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_review_check'").fetchone():
            return []
        rows = conn.execute(
            "SELECT result FROM main_bot_review_check WHERE project_id=? AND thread_id=? AND checkout_id=? "
            "ORDER BY rowid DESC LIMIT 50", (project_id, thread_id, checkout_id),
        ).fetchall()
    finally:
        conn.close()
    results = [loads(row["result"], {}) for row in rows]
    for check in results:
        check["stale"] = check["tree"] != tree or check["head"] != head or check["status"] == "changed"
    return results


def run_review_check(
    state_dir: Path, project_root: Path, *, project_id: str, thread_id: str, body: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    required = {"checkout_id", "request_id", "path", "blob", "head", "tree", "command", "confirmed"}
    if set(body) != required or body.get("confirmed") is not True or not all(
        isinstance(body.get(key), str) and body[key] for key in required - {"confirmed"}
    ):
        raise ValueError("Review the test and confirm the displayed command and workspace version.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", body["request_id"]):
        raise ValueError("Invalid request ID.")
    checkout_id = body["checkout_id"]
    cwd = resolve_checkout(project_root, checkout_id)
    scope = {"project_id": project_id, "thread_id": thread_id, "checkout_id": checkout_id}
    fingerprint = digest_json([scope, body])
    with FileLock(state_dir / f"review-{checkout_id}.lock", timeout_seconds=1), environment_in_use(cwd):
        with transaction(state_dir) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS main_bot_review_check (
                    request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    project_id TEXT NOT NULL, thread_id TEXT NOT NULL, checkout_id TEXT NOT NULL,
                    result TEXT NOT NULL
                )
            """)
            old = conn.execute(
                "SELECT * FROM main_bot_review_check WHERE request_id=?", (body["request_id"],),
            ).fetchone()
            if old and old["fingerprint"] != fingerprint:
                raise ValueError("This request already refers to another check.")
        head = git_output(cwd, "rev-parse", "HEAD")
        with preview_workspace_tree(state_dir, cwd) as (tree, env):
            if old:
                result = loads(old["result"], {})
                return {**result, "stale": tree != result["tree"] or head != result["head"]
                        or result["status"] == "changed"}, False
            if tree != body["tree"] or head != body["head"]:
                raise ValueError("The workspace changed. Review the new version before testing.")
            selected = {k: body[k] for k in ("path", "blob", "command")}
            if selected not in available_tests(state_dir, cwd, tree, env):
                raise ValueError("Select an existing test file in this worktree.")
        if capture_workspace_tree(state_dir, cwd) != tree:
            raise ValueError("The workspace changed. Review the new version before testing.")
        resolve_checkout(project_root, checkout_id, expected_head=head)
        check_id = uuid.uuid4().hex
        git_output(cwd, "update-ref", f"refs/zf-review-checks/{check_id}", tree, "")
        result = {
            **selected, "id": check_id, "head": head, "tree": tree, "created_at": utc_now(),
            "previous_failure_id": "", "status": "unconfirmed", "summary": "",
        }
        # A crash after reservation must never auto-run the same test on a retry.
        with transaction(state_dir) as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO main_bot_review_check VALUES (?,?,?,?,?,?)",
                (body["request_id"], fingerprint, project_id, thread_id, checkout_id, dumps(result)),
            )
            if not inserted.rowcount:
                raise ValueError("This request already refers to another check.")
        status, code, log = _run_test(cwd, selected["path"])
        try:
            resolve_checkout(project_root, checkout_id, expected_head=head)
            with preview_workspace_tree(state_dir, cwd) as (after, _):
                if after != tree:
                    status = "changed"
        except (RuntimeError, ValueError, OSError):
            status = "changed"
        if status == "passed":
            prior = review_checks(state_dir, **scope, tree=tree, head=head)
            result["previous_failure_id"] = next((
                row["id"] for row in prior if row["status"] == "failed" and row["tree"] != tree
                and all(row[k] == v for k, v in selected.items())
            ), "")
        result.update(status=status, exit_code=code, summary=log.strip()[-1400:], stale=status == "changed")
        artifact, _ = AgentArtifactStore(state_dir).capture_bytes(
            project_id=project_id, logical_name=f"review/{check_id}.json",
            data=dumps({**scope, **result, "output": log}).encode(), media_type="application/json",
            producer={"agent_id": "independent-check"}, lineage={**scope, "tree": tree, "head": head},
        )
        result.update(artifact_ref=artifact["storage_uri"], digest=artifact["digest"])
        with transaction(state_dir) as conn:
            conn.execute(
                "UPDATE main_bot_review_check SET result=? WHERE request_id=?",
                (dumps(result), body["request_id"]),
            )
        return result, True
