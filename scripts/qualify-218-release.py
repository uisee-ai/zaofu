"""Check a pinned release against evaluator-owned journeys in fresh Python containers."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

IMAGE = "sha256:54a0b2beae90fe14c2131f1e880e1388c9df77390bc260d7317e589765e064e8"


def sudoku_journeys(invoke, exact, rejects):
    """Play from public inputs and verify the exact board passed between fresh processes."""
    start = "1004040000404001"
    solution = "1234341221434321"

    def run(name, args, expect):
        return invoke(name, args, expect, needs_source=True)

    def rejects_board(code, out, err):
        return rejects(code, out, err) and not re.search(
            r"^(?:[0-4]{16}|won|playing)$", out, re.M
        )

    def read_board(name, args, expected):
        board = None

        def capture(code, out, err):
            nonlocal board
            if exact(expected)(code, out, err):
                board = out.rstrip("\r\n")
            return board is not None

        run(name, args, capture)
        return board

    def move(board, row, col, digit):
        return ["play.py", "move", board, str(row), str(col), str(digit)]

    board = read_board("new-puzzle", ["play.py", "new"], start)
    run("classify-initial", ["check.py", start], exact("playing"))
    first = start[:2] + "2" + start[3:]
    run("legal-alternative", move(start, 1, 3, 2), exact(first))
    run("classify-an-intermediate-board", ["check.py", first], exact("playing"))
    run("box-only-conflict", move(first, 2, 4, 2), rejects_board)
    run(
        "checker-rejects-box-only-conflict",
        ["check.py", first[:7] + "2" + first[8:]],
        rejects_board,
    )
    run("clue-overwrite", move(start, 1, 1, 2), rejects_board)
    run("filled-cell-overwrite", move(first, 1, 3, 3), rejects_board)
    run("row-only-conflict", move(start, 1, 3, 1), rejects_board)
    run("column-only-conflict", move(start, 3, 1, 1), rejects_board)
    run("out-of-range-coordinate", move(start, 0, 2, 3), rejects_board)
    run("bad-digit", move(start, 1, 2, 5), rejects_board)
    run("malformed-board", ["check.py", start[:-1]], rejects_board)
    run("changed-given", ["check.py", "0" + start[1:]], rejects_board)
    run("move-on-malformed-board", move(start[:-1], 1, 2, 3), rejects_board)
    for index, digit in enumerate(solution):
        if board is None:
            break
        if board[index] == "0":
            updated = board[:index] + digit + board[index + 1 :]
            board = read_board(
                f"play-{index + 1}",
                move(board, index // 4 + 1, index % 4 + 1, digit),
                updated,
            )
    run("classify-played-board-as-won", ["check.py", board or ""], exact("won"))
    alternate = solution.translate(str.maketrans("23", "32"))
    run("classify-another-valid-completion", ["check.py", alternate], exact("won"))
    run(
        "shipped-tests",
        ["-m", "unittest", "discover", "-s", "tests", "-v"],
        lambda code, out, err: (
            code == 0 and re.search(r"Ran [1-9][0-9]* tests? in", err)
        ),
    )


def check_release(project, commit, case):
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError(
            "Supply the full released Git commit, as bound to the terminal receipt"
        )
    actual = subprocess.check_output(
        ["git", "-C", str(project), "rev-parse", "--verify", commit + "^{commit}"],
        text=True,
    ).strip()
    if actual != commit:
        raise ValueError("The supplied object must be a commit")
    subprocess.run(
        ["docker", "image", "inspect", IMAGE], stdout=subprocess.DEVNULL, check=True
    )
    observations = []
    with tempfile.TemporaryDirectory(prefix="spec218-release-") as name:
        work = Path(name)
        source, installed, state = (
            work / key for key in ("source", "installed", "state")
        )
        build_output = work / "build-output"
        build_output.mkdir()
        installed.mkdir()
        state.mkdir()
        subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "clone",
                "--local",
                "--no-hardlinks",
                "--no-checkout",
                "-q",
                "--",
                str(project),
                str(source),
            ],
            check=True,
        )
        subprocess.run(
            [
                "git",
                "-c",
                "core.hooksPath=/dev/null",
                "-C",
                str(source),
                "checkout",
                "--detach",
                "-q",
                commit,
            ],
            check=True,
        )

        def invoke(label, arguments, judge, *, build=False, needs_source=False):
            args = [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--network",
                "none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,size=64m",
                "--memory",
                "256m",
                "--pids-limit",
                "64",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "-e",
                "PYTHONDONTWRITEBYTECODE=1",
                "-e",
                "HOME=/tmp",
            ]
            if needs_source:
                args += ["-v", f"{source}:/source:ro", "-w", "/source"]
            else:
                args += ["-w", "/tmp"]
            args += [
                "-v",
                f"{build_output if build else installed}:/out:"
                + ("rw" if build else "ro"),
                "-v",
                f"{state}:/state:rw",
                IMAGE,
                "timeout",
                "--kill-after=2s",
                "40s",
                "python3",
                *arguments,
            ]
            proc = subprocess.run(args, capture_output=True, timeout=60)
            out, err = proc.stdout, proc.stderr
            try:
                passed = bool(judge(proc.returncode, out.decode(), err.decode()))
            except (ValueError, KeyError, TypeError, UnicodeError, csv.Error):
                passed = False
            observations.append(
                {
                    "check": label,
                    "passed": passed,
                    "exit_code": proc.returncode,
                    "stdout_sha256": hashlib.sha256(out).hexdigest(),
                    "stderr_sha256": hashlib.sha256(err).hexdigest(),
                }
            )
            return passed

        def exact(expected):
            return lambda code, out, err: (
                code == 0 and out in {expected, expected + "\n", expected + "\r\n"}
            )

        def rejects(code, out, err):
            message = (out + "\n" + err).strip()
            return (
                code not in {0, 124, 125, 126, 127, 137}
                and bool(message)
                and not re.search(
                    r"no module named|can't open file|traceback \(most recent",
                    message,
                    re.I,
                )
                and not re.search(r"^(?:[AB]-\d{3}|\d+\.\d{2})$", out, re.M)
            )

        if case == "sudoku":
            sudoku_journeys(invoke, exact, rejects)
        elif case == "parcel":
            for command, weight, zone, expected in (
                ("label", 3, "B", "B-003"),
                ("quote", 3, "B", "9.00"),
                ("label", 1, "A", "A-001"),
                ("quote", 999, "A", "1998.00"),
                ("quote", 1, "B", "3.00"),
                ("label", 999, "B", "B-999"),
            ):
                invoke(
                    f"{command}-{zone}-{weight}",
                    ["-m", "parcel", command, "--weight", str(weight), "--zone", zone],
                    exact(expected),
                    needs_source=True,
                )
            for command in ("label", "quote"):
                for tag, args in (
                    ("zero", ["--weight", "0", "--zone", "B"]),
                    ("high", ["--weight", "1000", "--zone", "A"]),
                    ("zone", ["--weight", "2", "--zone", "Z"]),
                    ("missing", ["--zone", "B"]),
                ):
                    invoke(
                        command + "-reject-" + tag,
                        ["-m", "parcel", command, *args],
                        rejects,
                        needs_source=True,
                    )
            invoke(
                "delivered-tests",
                ["-m", "unittest", "discover", "-s", "tests", "-v"],
                lambda code, out, err: (
                    code == 0 and re.search(r"Ran [1-9][0-9]* tests? in", err)
                ),
                needs_source=True,
            )
        else:
            built = invoke(
                "clean-build",
                ["build.py", "--output", "/out/orderbook.pyz"],
                lambda code, out, err: code == 0,
                build=True,
                needs_source=True,
            )
            artifact = build_output / "orderbook.pyz"
            if built and artifact.is_file() and not artifact.is_symlink():
                shutil.copyfile(artifact, installed / artifact.name)

                def cli(label, args, judge):
                    return invoke(
                        label,
                        ["-I", "/out/orderbook.pyz", "--store", "/state/orders", *args],
                        judge,
                    )

                def ok(code, out, err):
                    return code == 0

                fixtures = [
                    ("b", "2025-01-01", 300),
                    ("z", "2024-12-31", 100),
                    ("a", "2025-01-01", 0),
                    ("x", "2025-01-02", 500),
                ]
                records = [{"id": i, "date": d, "cents": n} for i, d, n in fixtures]
                for i, d, n in fixtures:
                    cli(
                        "add-" + i,
                        ["add", "--id", i, "--date", d, "--cents", str(n)],
                        ok,
                    )
                for tag, i, d, n in (
                    ("duplicate", "b", "2025-01-01", 999),
                    ("date", "bad", "2025-02-30", 100),
                    ("amount", "bad", "2025-02-01", -1),
                ):
                    cli(
                        "reject-" + tag,
                        ["add", "--id", i, "--date", d, "--cents", str(n)],
                        rejects,
                    )
                cli(
                    "reopen-existing",
                    ["get", "--id", "b"],
                    lambda code, out, err: code == 0 and json.loads(out) == records[0],
                )
                cli("missing-id", ["get", "--id", "missing"], rejects)
                cli("invalid-add-left-no-record", ["get", "--id", "bad"], rejects)
                for name, start, end in (
                    ("cross-year", "2024-12-31", "2025-01-01"),
                    ("one-day", "2025-01-01", "2025-01-01"),
                    ("empty", "2024-05-01", "2024-05-05"),
                ):
                    want = sorted(
                        [r for r in records if start <= r["date"] <= end],
                        key=lambda r: (r["date"], r["id"]),
                    )
                    args = ["--from", start, "--through", end]
                    cli(
                        "query-" + name,
                        ["list", *args],
                        lambda code, out, err: code == 0 and json.loads(out) == want,
                    )
                    wanted_csv = [
                        ["id", "date", "cents"],
                        *[[r["id"], r["date"], str(r["cents"])] for r in want],
                    ]
                    cli(
                        "csv-" + name,
                        ["export", *args],
                        lambda code, out, err: (
                            code == 0
                            and list(csv.reader(io.StringIO(out))) == wanted_csv
                        ),
                    )
                for operation in ("list", "export"):
                    cli(
                        "reversed-" + operation,
                        [operation, "--from", "2025-01-02", "--through", "2025-01-01"],
                        rejects,
                    )
            else:
                observations.append(
                    {"check": "standalone-installed-file", "passed": False}
                )
    return {
        "schema_version": "spec218-clean-release-check.v1",
        "case": case,
        "commit": commit,
        "image": IMAGE,
        "journeys_passed": all(o["passed"] for o in observations),
        "observations": observations,
    }


def native_release(project, run_id):
    """Resolve the landed Git object from a unique native goal and its ship receipt."""
    from zf.core.config.loader import load_config
    from zf.core.events.log import EventLog
    from zf.runtime.artifact_context_events import ArtifactContextEvents
    from zf.runtime.goal_completion_receipt import build_goal_completion_receipt
    from zf.runtime.run_scope import events_for_run

    state = project / load_config(project / "zf.yaml").project.state_dir
    events = ArtifactContextEvents(EventLog(state / "events.jsonl"), preserve_run_aliases=True).read_all()
    scoped = [e for e in events_for_run(events, run_id=run_id) if e.origin == "kernel"]
    goals = [e for e in scoped if e.type == "run.goal.completed"]
    settlements = [e for e in scoped if e.type == "run.delivery.settled"]
    if len(goals) != 1 or len(settlements) != 1:
        raise ValueError("The Run must have one successful goal and one settled delivery")
    goal, settled = goals[0], settlements[0]
    receipt = build_goal_completion_receipt(events, run_id=run_id, generated_at=goal.ts)
    requests = [e for e in scoped if e.type == "run.delivery.requested" and e.id == settled.causation_id]
    ship = [e for e in scoped if e.type == "ship.completed" and e.causation_id == settled.causation_id]
    if (len(requests) != 1 or len(ship) != 1 or receipt["delivery"]["event_id"] != settled.id
            or requests[0].payload.get("delivery_operation_id") != settled.payload.get("delivery_operation_id")):
        raise ValueError("The native settlement must resolve to its original ship receipt")
    effect = ship[0].payload
    admitted = settled.payload.get("ship_result") or {}
    candidate = receipt["candidate"]["head_commit"]
    landed = effect.get("final_commit")
    if (not candidate or not isinstance(landed, str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", landed)
            or receipt["completion_gate"]["verified_target_commit"] != candidate
            or requests[0].payload.get("target_commit") != candidate or settled.payload.get("target_commit") != candidate
            or effect.get("source_commit") != candidate or admitted.get("source_commit") != candidate
            or admitted.get("final_commit") != landed):
        raise ValueError("Verified candidate, ship effect, and delivery settlement disagree")

    def git(*args):
        return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

    git("merge-base", "--is-ancestor", candidate, landed)
    tag = effect.get("final_tag")
    if tag and git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}") != landed:
        raise ValueError("The final delivery tag no longer resolves to the settled Git commit")
    return {"run_id": run_id, "goal_event": goal.id, "settlement_event": settled.id, "ship_event": ship[0].id,
            "candidate_commit": candidate, "landed_commit": landed, "final_tag": tag,
            "candidate_tree": git("rev-parse", f"{candidate}^{{tree}}"), "landed_tree": git("rev-parse", f"{landed}^{{tree}}")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("sudoku", "parcel", "orderbook"))
    parser.add_argument("--project", type=Path, required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--commit")
    target.add_argument("--run-id", help="Resolve the commit actually landed by the native ship operation")
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    delivery = native_release(project, args.run_id) if args.run_id else None
    result = check_release(project, delivery["landed_commit"] if delivery else args.commit, args.case)
    if delivery:
        result["native_delivery"] = delivery
    print(json.dumps(result, indent=2))
    return 0 if result["journeys_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
