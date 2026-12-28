"""Score immutable 5.2 acceptance evidence. This module never launches a workflow."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = HERE.parent / "fixtures/product-pulse/issue-baseline/app"
IDENTITY = ("project_id", "thread_id", "context_id", "session_id", "turn_id")
PULSE = {"02", "03", "04", "05", "06", "07", "12", "13"}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_object(kind: str, content: bytes) -> bytes:
    header = f"{kind} {len(content)}\0".encode()
    return hashlib.sha1(header + content, usedforsecurity=False).digest()


def app_tree(root: Path) -> str:
    """Compute the Git tree from a fixture copy without writing to the object store."""
    entries = []
    for path in sorted(
        root.iterdir(), key=lambda p: p.name + ("/" if p.is_dir() else "")
    ):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_dir():
            mode, oid = "40000", bytes.fromhex(app_tree(path))
        else:
            mode = "100755" if path.stat().st_mode & 0o100 else "100644"
            oid = _git_object("blob", path.read_bytes())
        entries.append(f"{mode} {path.name}\0".encode() + oid)
    return _git_object("tree", b"".join(entries)).hex()


def plan() -> dict:
    catalog = json.loads((HERE / "cases.json").read_text())
    if app_tree(SEED) != catalog["app_tree"]:
        raise ValueError("Product Pulse seed drift")
    catalog["probe_sha256"] = digest(HERE / "product.py")
    catalog["collector_sha256"] = digest(HERE / "main_runs.py")
    catalog["scorer_sha256"] = digest(HERE / "baseline.py")
    spec = json.dumps(catalog, sort_keys=True).encode()
    return dict(catalog, protocol=hashlib.sha256(spec).hexdigest())


def _require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    _require(isinstance(value, str) and value.strip(), f"Missing {key}")
    return value


def _evidence(root: Path, row: dict) -> None:
    files = row["evidence"]
    _require(isinstance(files, dict) and files, "Missing evidence")
    for name, expected in files.items():
        path = (root / name).resolve()
        _require(
            not Path(name).is_absolute() and path.is_relative_to(root),
            "Unsafe evidence path",
        )
        _require(
            path.stat().st_size and digest(path) == expected,
            f"Invalid evidence: {name}",
        )


def _live(row: dict, spec: dict, catalog: dict, parent: dict | None) -> None:
    case = row["case"]
    variant = row.get("variant", "original")
    expected = spec if variant == "original" else spec["variants"][variant]
    messages = expected["messages"]
    if case == "02":
        supplement = _text(row, "supplement")
        _require(Path(supplement).is_absolute(), "Missing absolute supplement path")
        messages = [msg.replace("{supplement}", supplement) for msg in messages]
    _require(row["messages"] == messages, "Prompt drift")
    _require(row["permission_profile"] == expected["permission"], "Permission drift")
    for field in ("model", "effort"):
        _require(row[field] == catalog[field], f"Unexpected {field}")
    _require(row.get("controller") == spec.get("controller"), "Unexpected controller")
    if case in {"03", "04"}:
        profile = expected["permission"]
        policy = dict(
            mode=profile,
            requires_gate=True,
            allowed_write_paths=catalog["main_write_paths"][profile],
        )
        _require(row["write_policy"] == policy, "Write policy drift")
        _text(row, "sandbox_policy")
    if "controller" in spec:
        for field in ("workflow_version", "branch"):
            _require(row[field] == catalog[field], f"Unexpected {field}")
    if case in {"05", "06", "07"}:
        _require(
            row["worker_model"] == catalog["worker_model"], "Unexpected worker model"
        )
    if case in PULSE:
        _require(row["input_tree"] == catalog["app_tree"], "Input tree drift")
    for field in IDENTITY:
        _text(row, field)
    if parent:
        _require(
            parent["case"] == case and parent.get("variant", "original") == "original",
            "Wrong intervention source",
        )
        _require(
            parent["kind"] == "live" and not parent.get("blocker"), "Invalid source"
        )
        if variant == "full":
            _require(
                all(row[k] == parent[k] for k in IDENTITY[:3]),
                "Different conversation",
            )
        else:
            _require(
                all(row[k] != parent[k] for k in IDENTITY), "Reuse on clarified trial"
            )
        _require(row["turn_id"] != parent["turn_id"], "Reused turn")


def _read(path: Path, catalog: dict) -> tuple[dict, list[dict]]:
    batch = json.loads(path.read_text())
    _require(batch["protocol"] == catalog["protocol"], "Different protocol")
    _require(re.fullmatch("[0-9a-f]{40}", batch["revision"]), "Expected full revision")
    _text(batch, "environment")
    seen = {}
    interventions = set()
    results = []
    used = set()
    for row in batch["runs"]:
        key = _text(row, "id")
        _require(key not in seen, "Duplicate run id")
        spec = catalog["cases"][row["case"]]
        variant = row.get("variant", "original")
        replay = row["kind"] == "replay"
        _require(replay or row["kind"] == spec["mode"], "Unexpected run kind")
        _text(row, "input_tree")
        _evidence(path.resolve().parent, row)
        if variant == "original":
            _require("after" not in row, "Intervention mislabeled as original")
        else:
            _require(
                row["kind"] == "live" and variant in spec.get("variants", {}),
                "Unknown intervention",
            )
        if row["kind"] == "live":
            parent = seen[row["after"]] if variant != "original" else None
            _live(row, spec, catalog, parent)
            if parent:
                link = (parent["id"], variant)
                _require(link not in interventions, "Repeated intervention")
                interventions.add(link)

        if not replay:
            fields = IDENTITY if row["kind"] == "live" else ()
            if variant == "full":
                fields = ("turn_id",)
            ids = {(row["case"], k, row[k]) for k in fields}
            ids.add((row["case"], "evidence", tuple(sorted(row["evidence"].values()))))
            _require(not ids & used, f"{key}: reused evidence or session")
            used.update(ids)

        checks = row["checks"]
        fixed, extra = spec["checks"], spec.get("explore", {})
        _require(
            isinstance(checks, dict) and checks.keys() <= (fixed | extra).keys(),
            "Unknown assertion",
        )
        _require(
            all(type(v) is bool for v in checks.values()), "Expected boolean assertions"
        )
        missing = sorted(fixed.keys() - checks.keys())
        if row.get("no_delivery"):
            _require(
                row["kind"] == "live"
                and row["case"] in {"03", "04"}
                and not checks
                and "blocker" not in row,
                "Invalid no-delivery record",
            )
            status = "no_delivery"
        elif "blocker" in row:
            _require(
                _text(row, "blocker") and not checks,
                "Blocked runs cannot claim results",
            )
            status = "blocked"
        elif any(checks.get(k) is False for k in fixed):
            status = "failed"
        else:
            status = "incomplete" if missing else "passed"
        results.append(
            dict(
                id=key,
                case=row["case"],
                kind=row["kind"],
                variant=variant,
                status=status,
                blocker=row.get("blocker"),
                missing=missing,
                fixed={k: checks[k] for k in fixed if k in checks},
                explore={k: checks[k] for k in extra if k in checks},
            )
        )
        seen[key] = row
    return batch, results


def _change(values: set[bool], value: bool, exploratory: bool) -> str:
    if len(values) > 1:
        return "mixed_history"
    if not values:
        return "new_finding" if exploratory and not value else "no_baseline"
    if values == {True}:
        return "still_passing" if value else "regression"
    return "recovered" if value else "pre_existing"


def score(
    path: Path, previous: Path | None = None, cases: list[str] | None = None
) -> dict:
    catalog = plan()
    batch, results = _read(path, catalog)
    history: dict[tuple, list[bool]] = {}
    different_environment = False
    if previous:
        old, prior = _read(previous, catalog)
        _require(old["revision"] != batch["revision"], "Same revision")
        prior_turns = {r["turn_id"] for r in old["runs"] if r["kind"] == "live"}
        _require(
            not any(
                r["turn_id"] in prior_turns
                for r in batch["runs"]
                if r["kind"] == "live"
            ),
            "A previous live turn cannot be reused for a new revision",
        )
        different_environment = old["environment"] != batch["environment"]
        if not different_environment:
            for run, verdict in zip(old["runs"], prior, strict=True):
                if verdict["missing"] and run["kind"] != "replay":
                    continue
                for check, value in run["checks"].items():
                    history.setdefault(_key(run, check), []).append(value)
    for run, result in zip(batch["runs"], results, strict=True):
        result["comparison"] = {}
        result["prior_samples"] = {}
        for name, value in run["checks"].items():
            values = history.get(_key(run, name), [])
            result["prior_samples"][name] = len(values)
            label = _change(set(values), value, name in result["explore"])
            if different_environment:
                label = "environment_changed"
            elif label in {"regression", "recovered"} and run["kind"] == "live":
                if len(values) < catalog["repetitions"] or result["missing"]:
                    label = "possible_" + label
            result["comparison"][name] = label

    summary = {}
    for case in cases or catalog["cases"]:
        spec = catalog["cases"][case]
        required = catalog["repetitions"] if spec["mode"] == "live" else 1
        attempts = []
        assisted = {}
        trees = set()
        assisted_trees = {}
        for run, result in zip(batch["runs"], results, strict=True):
            if result["case"] != case or result["kind"] != spec["mode"]:
                continue
            setup = (run["input_tree"], run.get("sandbox_policy"))
            if result["variant"] != "original":
                assisted_trees.setdefault(result["variant"], set()).add(setup)
                group = assisted.setdefault(
                    result["variant"], {"attempted": 0, "passed": 0}
                )
                group["attempted"] += 1
                group["passed"] += int(result["status"] == "passed")
                continue
            trees.add(setup)
            attempts.append(result)
        for variant, group in assisted.items():
            group["met"] = (
                group["passed"] == group["attempted"] >= required
                and len(assisted_trees[variant]) == 1
            )
        passed = sum(r["status"] == "passed" for r in attempts)
        summary[case] = dict(
            required=required,
            assisted=assisted,
            attempted=len(attempts),
            passed=passed,
            blocked=sum(r["status"] == "blocked" for r in attempts),
            met=passed == len(attempts) >= required and len(trees) == 1,
        )

    selected = [r for r in results if r["case"] in summary]
    findings = [
        (r["id"], k) for r in selected for k, v in r["explore"].items() if not v
    ]
    return dict(
        protocol=catalog["protocol"],
        revision=batch["revision"],
        environment=batch["environment"],
        cases=summary,
        runs=selected,
        findings=findings,
        fixed_met=all(c["met"] for c in summary.values()),
    )


def _key(run: dict, check: str) -> tuple:
    return (
        run["case"],
        run["kind"],
        run.get("variant", "original"),
        run["input_tree"],
        run.get("sandbox_policy"),
        check,
    )
