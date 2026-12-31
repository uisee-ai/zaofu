"""Compose reviewed writer snapshots and verify a separately approved integration test."""

from __future__ import annotations

import hashlib
from pathlib import Path
import stat
import subprocess
import tempfile
from typing import Any
import uuid

from zf.core.security.redaction import redact_text
from zf.web.agent_artifact_store import AgentArtifactStore
from zf.web.agent_runtime_db import digest_json, dumps, utc_now
from zf.web.chat_checkout import resolve_checkout
from zf.web.main_bot_checkpoint_git import capture_workspace_tree, changed_paths, git_output
from zf.web.main_bot_review_checks import _run_test, available_tests, check_environment, verified_check


def integration_test(ctx: Any, bindings: dict, path: str) -> dict:
    """Multiple writers need a shared base and one regression outside all write scopes."""
    writers = [b for b in bindings.values() if b["write"]]
    if not path and len(writers) < 2:
        return {}
    if not writers or not isinstance(path, str) or not path:
        raise ValueError("Select a combined regression for multiple writers.")
    files = [name for b in writers for name in b["scope"]["files"]]
    tests = {path, *(b["scope"]["test"]["path"] for b in writers)}
    if len(set(files)) != len(files) or tests.intersection(files):
        raise ValueError("Writer scopes must be disjoint and exclude every regression.")
    if len({(b["head"], b["original"]) for b in writers}) != 1:
        raise ValueError("Writers must start from the same HEAD and workspace tree.")
    first = writers[0]
    cwd = resolve_checkout(ctx.project_root, first["checkout"], expected_head=first["head"])
    test = next((t for t in available_tests(ctx.state_dir, cwd, first["original"]) if t["path"] == path), None)
    if not test:
        raise ValueError("Choose an existing Python or Node integration test on the common base.")
    return test


def _entries(cwd: Path, tree: str) -> dict[str, tuple[str, str]]:
    files = {}
    for row in filter(None, git_output(cwd, "ls-tree", "-rz", tree, "--", ".").split("\0")):
        attrs, name = row.split("\t", 1)
        mode, kind, oid = attrs.split()
        if (kind != "blob" or mode not in ("100644", "100755") or name.startswith("/")
                or any(p in (".", "..", ".git") for p in name.split("/")) or "\\" in name):
            raise ValueError("Combined tests require regular project files without links or submodules.")
        files[name] = (mode, oid)
    return files


def compose(ctx: Any, run: dict, post: dict) -> dict:
    """Use a private index. Reject drift, directory/file collisions and unreviewed paths."""
    if post["versions"] != run["verified"] or set(run["verified"]) != set(run["authors"]):
        raise ValueError("Candidate author versions changed.")
    updates = {}
    for mid in run["scopes"]:
        b = run["binding"][mid]
        cwd = resolve_checkout(ctx.project_root, b["checkout"], expected_head=b["head"])
        if capture_workspace_tree(ctx.state_dir, cwd) != b["tree"]:
            raise ValueError("Candidate writer changed after review.")
        if not any(p.get("delivery") == run["verified"][mid] and p["target"] == mid
                   and p["tree"] == b["tree"] and p["stage"] in ("work", "revise", "integrate")
                   for p in run["posts"]):
            raise ValueError("Candidate delivery does not match its approved snapshot.")
        original = b["original"]
        paths = changed_paths(ctx.state_dir, cwd, original, b["tree"])
        if not paths or not paths.issubset(b["scope"]["files"]) or updates.keys() & paths:
            raise ValueError("Candidate change is empty, conflicting or outside the reviewed scope.")
        entries = _entries(cwd, b["tree"])
        updates.update({path: entries.get(path, ("0", "0" * len(original))) for path in paths})
    prefix = git_output(cwd, "rev-parse", "--show-prefix")
    with tempfile.TemporaryDirectory(prefix="zf-combine-") as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git_output(cwd, "read-tree", original, env=env)
        instructions = "".join(f"{mode} {oid}\t{prefix}{path}\0" for path, (mode, oid) in sorted(updates.items()))
        git_output(cwd, "update-index", "-z", "--index-info", stdin=instructions.encode(), env=env)
        tree = git_output(cwd, "write-tree", env=env)
    if changed_paths(ctx.state_dir, cwd, original, tree) != updates.keys():
        raise ValueError("The merged paths differ from the reviewed paths.")
    combined = _entries(cwd, tree)
    if any(combined.get(path, ("0", "0" * len(tree))) != entry for path, entry in updates.items()):
        raise ValueError("The combined blobs differ from the reviewed versions.")
    test = run["integration"]
    if test not in available_tests(ctx.state_dir, cwd, tree, frozen=True):
        raise ValueError("The combined regression changed.")
    return {**test, "checkout_id": run["id"], "head": b["head"], "tree": tree,
            "request_id": f"combined-{run['id']}-{post['number']}",
            "version": digest_json([run["id"], post["versions"], tree, test])}


def _materialize(cwd: Path, dest: Path, files: dict[str, tuple[str, str]]) -> None:
    """Read raw Git blobs, without checkout filters, repository metadata or writer environments."""
    with tempfile.TemporaryFile() as objects:
        subprocess.run(["git", "--no-replace-objects", "cat-file", "--batch"], cwd=cwd,
                       input="".join(f"{oid}\n" for _, oid in files.values()).encode(),
                       stdout=objects, stderr=subprocess.DEVNULL, check=True, timeout=60)
        objects.seek(0)
        for name, (mode, oid) in files.items():
            actual, kind, size = objects.readline().split()
            if actual.decode() != oid or kind != b"blob":
                raise ValueError("Candidate blob unavailable.")
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                remaining = int(size)
                while remaining:
                    chunk = objects.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("Incomplete candidate blob.")
                    target.write(chunk)
                    remaining -= len(chunk)
            if objects.read(1) != b"\n":
                raise ValueError("Invalid candidate stream.")
            path.chmod(int(mode, 8) & 0o777)


def _unchanged(dest: Path, files: dict[str, tuple[str, str]]) -> bool:
    seen = set()
    for path in dest.rglob("*"):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        name = path.relative_to(dest).as_posix()
        if not stat.S_ISREG(info.st_mode) or name not in files:
            return False
        mode, oid = files[name]
        if bool(info.st_mode & stat.S_IXUSR) != (mode == "100755"):
            return False
        digest = hashlib.new("sha1" if len(oid) == 40 else "sha256", usedforsecurity=False)
        digest.update(f"blob {info.st_size}\0".encode())
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != oid:
            return False
        seen.add(name)
    return seen == files.keys()


def _scope(project: str, run: dict) -> dict:
    return dict(project_id=project, thread_id=run["id"], checkout_id=run["id"])


def _previous_failure(ctx: Any, project: str, run: dict, post: dict) -> str:
    """Bind the retest to a verified failure of the same board and regression."""
    for prior in reversed(run["posts"][:post["number"] - 1]):
        if prior.get("stage") != "team_verify" or prior.get("superseded"):
            continue
        check = prior.get("check") or {}
        if (prior.get("state") != "answered" or prior.get("verdict") != "revise"
                or any(check.get(k) != post["check"].get(k) for k in ("head", "path", "blob", "command"))):
            return ""
        evidence = prior.get("evidence") or {}
        if evidence.get("status") != "failed":
            return ""
        result = run.get("candidate_results", {}).get(check.get("request_id"), {})
        proof = verified_check(AgentArtifactStore(ctx.state_dir), _scope(project, run), result)
        if (proof.get("status") != "failed" or any(result.get(k) != v for k, v in check.items())
                or any(proof.get(k) != evidence.get(k) for k in ("id", "digest", "artifact_ref"))):
            raise ValueError("The preceding failed combination no longer has matching evidence.")
        return proof["id"]
    return ""


def run_combined_check(ctx: Any, project: str, run: dict, post: dict) -> dict:
    """Called only after the operator confirms the exact candidate and command."""
    check = post["check"]
    b = run["binding"][next(iter(run["scopes"]))]
    cwd = resolve_checkout(ctx.project_root, b["checkout"], expected_head=b["head"])
    previous = _previous_failure(ctx, project, run, post)
    files = _entries(cwd, check["tree"])
    ident = uuid.uuid4().hex
    git_output(cwd, "update-ref", f"refs/zf-review-checks/{ident}", check["tree"], "")
    with tempfile.TemporaryDirectory(prefix="zf-combined-") as tmp:
        dest = Path(tmp).resolve()
        _materialize(cwd, dest, files)
        if not _unchanged(dest, files):
            raise ValueError("Could not reproduce the combined Git tree.")
        environment = check_environment(dest)
        status, code, log = _run_test(dest, check["path"])
        if not _unchanged(dest, files):
            status = "changed"
    scope = _scope(project, run)
    result = dict(**check, id=ident, status=status, exit_code=code, created_at=utc_now(),
                  environment=environment, previous_failure_id=previous)
    artifact, _ = AgentArtifactStore(ctx.state_dir).capture_bytes(
        project_id=project, logical_name=f"review/{ident}.json",
        data=dumps({**scope, **result, "output": log}).encode(), media_type="application/json",
        producer={"agent_id": "independent-check"}, lineage={**scope, "tree": check["tree"], "head": check["head"]},
    )
    return dict(result, artifact_ref=artifact["storage_uri"], digest=artifact["digest"])


def combined_evidence(ctx: Any, project: str, run: dict, post: dict) -> dict:
    check = post["check"]
    result = run["candidate_results"][check["request_id"]]
    proof = verified_check(AgentArtifactStore(ctx.state_dir), _scope(project, run), result)
    if (proof.get("status") not in ("passed", "failed")
            or any(result.get(k) != v for k, v in check.items())
            or (proof.get("previous_failure_id")
                and proof["previous_failure_id"] != _previous_failure(ctx, project, run, post))
            or post["versions"] != run["verified"]):
        raise ValueError("The combined check changed, was inconclusive or lacks verified evidence.")
    return {**{k: proof[k] for k in ("id", "path", "status", "artifact_ref", "digest")},
            **({"previous_failure_id": proof["previous_failure_id"]} if proof.get("previous_failure_id") else {}),
            "excerpt": redact_text(proof["output"][-400:])}
