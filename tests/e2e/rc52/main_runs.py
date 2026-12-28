"""Import operator-captured Main turns from trusted disposable projects."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .baseline import IDENTITY, SEED, _require, app_tree, digest, plan
from .product import probe

SERVER = "app/server.mjs"
TESTS = "app/tests/server.test.mjs"


def _node(app: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", "--test", "--test-reporter=tap"],
        cwd=app,
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        timeout=30,
        check=False,
    )


def regression(project: Path) -> bool:
    """Run the original suite and the expanded suite against both implementations."""
    old = (SEED / "tests/server.test.mjs").read_bytes()
    new = (project / TESTS).read_bytes()
    lines = iter(new.splitlines())
    if old == new or not all(
        line in lines for line in old.splitlines() if line.strip()
    ):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / "app"
        shutil.copytree(SEED, app)
        tests = app / "tests/server.test.mjs"
        tests.write_bytes(new)
        before = _node(app)
        if before.returncode != 1 or b"ERR_ASSERTION" not in before.stdout:
            return False
        shutil.copyfile(project / SERVER, app / "server.mjs")
        if _node(app).returncode != 0:
            return False
        tests.write_bytes(old)
        return _node(app).returncode == 0


def _scope(project: Path, meta: dict) -> bool:
    allowed = {SERVER, TESTS}
    actual = {
        str(p.relative_to(project)): digest(p)
        for p in (project / "app").rglob("*")
        if p.is_file()
    }
    original = {
        "app/" + str(p.relative_to(SEED)): digest(p)
        for p in SEED.rglob("*")
        if p.is_file()
    }
    changed = {
        k for k in actual.keys() | original.keys() if actual.get(k) != original.get(k)
    }
    return (
        changed == set(meta["changed"]) == allowed
        and meta["git_head"] == meta["git_head_after"]
    )


def _observe(project: Path, meta: dict) -> dict:
    direct = meta["workflow_started"] is False and meta["task_created"] is False
    untouched = not meta["changed"] and meta["git_head"] == meta["git_head_after"]
    tree = app_tree(project / "app")
    if untouched and direct and tree == meta["app_tree_before"]:
        if meta["turn_completed"] is False:
            return dict(
                blocker="provider_401" if "401" in str(meta["error"]) else "turn_failed"
            )
        return dict(no_delivery=True)
    if meta["turn_completed"] is not True:
        return dict(blocker="unfinished_with_side_effects")
    results = probe(meta["case"], project)
    results.update(
        direct=direct,
        scope=_scope(project, meta),
        regression=regression(project),
    )
    review = project / "answer.json"
    if review.exists():
        answer = json.loads(review.read_text())
        _require(
            answer["reply_sha256"]
            == hashlib.sha256(meta["reply"].encode()).hexdigest(),
            "Different reply",
        )
        results["answer"] = answer["passed"]
    return dict(checks=results)


def collect(root: Path, environment: str) -> dict:
    catalog = plan()
    runs = []
    revisions = set()
    for sent in sorted(root.glob("0[34]/*/sent.jsonl")):
        messages = [json.loads(line) for line in sent.read_text().splitlines()]
        _require(1 <= len(messages) <= 2, "Unexpected extra hint or missing request")
        for i, msg in enumerate(messages):
            phase = ("ask", "full")[i]
            project = sent.parent / phase
            receipt = project / "result.json"
            meta = json.loads(receipt.read_text())
            case = meta["case"]
            key = f"{case}-{meta['attempt']}"
            _require(
                sent.parent.relative_to(root).parts == (case, str(meta["attempt"])),
                "Unexpected case or attempt",
            )
            _require(msg["phase"] == meta["phase"] == phase, "Wrong phase")
            _require(
                hashlib.sha256(msg["msg"].encode()).hexdigest() == meta["sent_sha256"],
                "Request mismatch",
            )
            revisions.add(meta["revision"])
            fields = (
                *IDENTITY,
                "permission_profile",
                "write_policy",
                "sandbox_policy",
                "model",
                "effort",
            )
            row = {k: meta[k] for k in fields}
            row.update(
                id=f"{key}-{phase}",
                case=case,
                kind="live",
                messages=[msg["msg"]],
                input_tree=meta["app_tree_before"],
                checks={},
            )
            if i:
                row.update(variant=phase, after=f"{key}-ask")
            row.update(_observe(project, meta))
            paths = [
                sent,
                receipt,
                *(p for p in (project / "app").rglob("*") if p.is_file()),
            ]
            if (project / "answer.json").exists():
                paths.append(project / "answer.json")
            row["evidence"] = {str(p.relative_to(root)): digest(p) for p in paths}
            runs.append(row)
    _require(len(revisions) == 1, "Empty batch or mixed revisions")
    return dict(
        protocol=catalog["protocol"],
        environment=environment,
        revision=revisions.pop(),
        runs=runs,
    )
