"""Offer path owners for an explicit aggregate replan decision on one frozen Plan."""

from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def concrete_path(path: object) -> bool:
    return (isinstance(path, str) and bool(path) and path == path.strip()
            and not any(c in path for c in ("\r", "\n", "\t")) and PurePosixPath(path).as_posix() == path
            and not path.startswith("/") and ".." not in PurePosixPath(path).parts
            and path != "." and not any(c in path for c in "*?[]:\\\x00"))


def _owners(tasks: dict, path: str) -> list[str]:
    return [task_id for task_id, patterns in tasks.items()
            if any(isinstance(pattern, str) and pattern.strip("/") and
                   (fnmatchcase(path, pattern) or path.startswith(pattern.rstrip("/") + "/"))
                   for pattern in patterns)]


def plan_path_owners(state: Path, candidate: dict, run: str, package_ref: str) -> dict:
    package = hydrate_plan_artifact_package(state, {
        "ref": package_ref, "sha256": candidate["plan_artifact_package_digest"]})
    if package["workflow_run_id"] != run or package["task_map_generation"] != candidate["task_map_generation"]:
        raise ValueError("candidate scope review Plan binding changed")
    ports = [port for port in [*package["produced"], *package["inherited"]]
             if port.get("logical_name") in {"task_map", "task-map", "task_map_json"}]
    if len(ports) != 1:
        return {}
    rows = hydrate_sidecar_ref(state, ports[0]).payload.get("tasks", [])
    return {row["task_id"]: row.get("allowed_paths") or [] for row in rows
              if row.get("task_id") and not row.get("write_free")}


def scope_review_options(state: Path, candidate: dict, run: str, package_ref: str) -> dict:
    """Only admitted, completed rejections with file-level evidence can nominate owners."""
    findings = [row for row in candidate["findings"] if (row["product_repair_eligible"] or row.get("replan_task_ids"))
                and row["pointer"].startswith("/rework_items/") and row["evidence"].get("allowed_scope")]
    if not findings:
        return {}
    owners = plan_path_owners(state, candidate, run, package_ref)
    options = {}
    for finding in findings:
        paths = finding["evidence"]["allowed_scope"]
        if not isinstance(paths, list) or not set(finding["task_ids"]) <= owners.keys():
            continue
        matches = {}
        for path in paths:
            if not concrete_path(path):
                continue
            tasks = _owners(owners, path)
            participants = finding.get("replan_task_ids")
            if len(tasks) == 1 and (not participants or tasks[0] in participants):
                matches[path] = tasks[0]
        if matches:
            options[finding["finding_id"]] = {
                "path_owners": matches,
                "task_ids": sorted(set(matches.values()).union(finding["task_ids"])),
            }
    return options


def reviewed_task_ids(reviews: object, options: dict, obligations: list[dict]) -> set[str]:
    """A requested scope is checked again at application, independent of the prompt."""
    if not isinstance(reviews, list) or not reviews:
        raise ValueError("candidate scope reviews require explicit finding selections")
    eligible = {r["finding_id"] for r in obligations
                if r["disposition"]["classification"] in {"product_defect", "contract_question"}}
    selected, seen = set(), set()
    for review in reviews:
        if not isinstance(review, dict) or set(review) != {"finding_id", "task_ids", "rationale"}:
            raise ValueError("invalid candidate scope review")
        key = review["finding_id"]
        ids = review["task_ids"]
        if (not isinstance(key, str) or key not in eligible or key in seen or key not in options
                or not isinstance(ids, list) or not ids or not all(isinstance(t, str) for t in ids)
                or len(set(ids)) != len(ids) or not set(ids) <= set(options[key]["task_ids"])
                or not isinstance(review["rationale"], str) or not review["rationale"].strip()):
            raise ValueError("candidate scope review requires a unique eligible finding and pinned owners")
        seen.add(key)
        selected.update(ids)
    return selected


def validate_regression_paths(
    tasks: list, paths: list, *, participants: list | None = None, require_writer: bool = False,
) -> None:
    """A path needs an accountable task. This check cannot expand its write scope."""
    if not paths:
        return
    writers, readers = {}, {}
    for task in tasks:
        if not isinstance(task, dict):
            continue
        identity = task.get("task_id") or task.get("id") or task.get("task")
        if not isinstance(identity, str) or not identity:
            continue
        for owners, field in ((writers, "allowed_paths"), (readers, "verification_read_paths")):
            patterns = task.get(field)
            if isinstance(patterns, list) and (owners is readers or not task.get("write_free")):
                owners[identity] = patterns
    missing = []
    for path in paths:
        matches = _owners(writers, path)
        if not matches and not require_writer:
            matches = _owners(readers, path)
        if len(matches) != 1 or participants is not None and matches[0] not in participants:
            missing.append(path)
    if missing:
        ownership = ("an authorized Writer in allowed_paths for requested changes" if require_writer else
                     "one participating task via allowed_paths or explicit verification_read_paths")
        raise ValueError(f"Assign {ownership} to each regression path: " + ", ".join(sorted(set(missing))))


def regression_paths(rows: list) -> tuple[list[str], list[str]]:
    """Separate independent checks from changes requiring an authorized Writer."""
    paths, changes = [], []
    for row in rows:
        if not isinstance(row, dict) or (row.get("disposition") or {}).get("classification") != "contract_question":
            continue
        evidence = row.get("evidence") or {}
        scope = evidence.get("allowed_scope")
        if isinstance(scope, list):
            writes = evidence.get("required_delta") and evidence.get("status") in {"incorrect", "incomplete", "missing"}
            (changes if writes else paths).extend(path for path in scope if concrete_path(path))
    return paths, changes


def unassigned_changes(state: Path, candidate: dict, run: str, package_ref: str, rows: list) -> list[str]:
    _, changes = regression_paths(rows)
    if not changes:
        return []
    owners = plan_path_owners(state, candidate, run, package_ref)
    return sorted({path for path in changes if len(_owners(owners, path)) != 1})


def validate_replan_paths(trigger: dict, task_map: dict) -> None:
    """Carry forward concrete out-of-scope checks from an admitted review."""
    if trigger.get("resume_scope") != "failed_children_only":
        return
    paths, changes = regression_paths((trigger.get("rework_summary") or {}).get("candidate_obligations", []))
    tasks = next((task_map[k] for k in ("tasks", "children", "task_order", "order")
                  if isinstance(task_map.get(k), list)), [])
    validate_regression_paths(tasks, changes, require_writer=True)
    validate_regression_paths(tasks, paths)
