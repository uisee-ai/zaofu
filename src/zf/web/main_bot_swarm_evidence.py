"""Bind an approved writer scope and independent regression evidence to one board version."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path, PurePosixPath

from zf.core.security.redaction import redact_text
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import connect, loads
from zf.web.main_bot_review import review_diff
from zf.web.main_bot_review_checks import available_tests, check_environment, review_checks, verified_check


def writer_scope(state: Path, cwd: Path, tree: str, spec: dict) -> dict:
    """Only exact relative filenames are eligible. The operator selects the regression before work."""
    if not isinstance(spec, dict) or not isinstance(spec.get("test"), str):
        raise ValueError("Choose the files and regression for every writer.")
    paths = spec.get("files")
    if not isinstance(paths, list) or not 1 <= len(paths) <= 12:
        raise ValueError("Choose one to twelve files per writer.")
    for name in paths:
        if (not isinstance(name, str) or not name.isprintable() or not 1 <= len(name) <= 160
                or name in {".", spec.get("test")} or name.startswith("/") or str(PurePosixPath(name)) != name
                or any(c in name for c in "*?[]{}\\:") or any(p in {".git", ".."} for p in PurePosixPath(name).parts)
                or (cwd / name).resolve() != cwd / name or (cwd / name).is_relative_to(state)
                or redact_text(name) != name):
            raise ValueError("Use exact project paths outside the runtime and the selected regression.")
    test = next((t for t in available_tests(state, cwd, tree) if t["path"] == spec.get("test")), None)
    if not test:
        raise ValueError("Choose an existing Python or Node regression file in the writer's checkout.")
    return {"files": paths, "test": test}


def check_scope(state: Path, cwd: Path, binding: dict, tree: str) -> None:
    diff = review_diff(state, cwd, base_tree=binding["original"], target_tree=tree)
    if diff["file_count"] > 12 or any(f["path"] not in binding["scope"]["files"] for f in diff["files"]):
        raise ValueError("The writer changed a file outside the confirmed scope. Inspect the isolated checkout.")


def request_check(run: dict, post: dict, binding: dict) -> None:
    tree = binding["tree"]
    if tree == binding["original"] or any(
        p.get("check", {}).get("tree") == tree and p["sender"] == post["sender"] for p in run["posts"]
    ):
        raise ValueError("The writer must deliver a changed version before verification.")
    post.update(state="awaiting_check", check={
        **binding["scope"]["test"], "checkout_id": binding["checkout"], "tree": tree, "head": binding["head"],
        "request_id": f"check-{run['id']}-{post['number']}",
    })


def checked_result(state: Path, cwd: Path, project: str, post: dict) -> dict | None:
    """A button click or a model's verdict cannot stand in for the bound immutable test log."""
    check = post["check"]
    with closing(connect(state)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='main_bot_review_check'").fetchone():
            return None
        row = db.execute("SELECT result FROM main_bot_review_check WHERE request_id=?",
                         (check["request_id"],)).fetchone()
    if not row:
        return None
    result = loads(row[0], {})
    if result.get("status") == "unconfirmed":
        return None
    scope = dict(project_id=project, thread_id=post["sender"], checkout_id=check["checkout_id"])
    proof = verified_check(AgentArtifactStore(state), scope, result)
    latest = next((c for c in review_checks(state, **scope, head=check["head"], tree=check["tree"])
                   if c.get("path") == check["path"]), {})
    if (proof.get("status") not in ("failed", "passed") or proof.get("id") != latest.get("id")
            or proof.get("environment") != check_environment(cwd) or latest.get("stale")
            or any(proof.get(k) != check[k] for k in ("path", "blob", "command", "head", "tree"))):
        raise ValueError("The required check is stale, superseded, inconclusive or lacks evidence.")
    return {**{k: proof[k] for k in ("id", "path", "status", "artifact_ref", "digest", "previous_failure_id")},
            "excerpt": redact_text(proof["output"][-400:])}
