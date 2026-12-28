"""Offer path owners for an explicit aggregate replan decision on one frozen Plan."""

from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from zf.runtime.plan_artifact_package import hydrate_plan_artifact_package
from zf.runtime.sidecar_refs import hydrate_sidecar_ref


def _concrete(path: object) -> bool:
    return (isinstance(path, str) and bool(path) and PurePosixPath(path).as_posix() == path
            and not path.startswith("/") and ".." not in PurePosixPath(path).parts
            and path != "." and not any(c in path for c in "*?[]:\\\x00"))


def _owners(tasks: dict, path: str) -> list[str]:
    return [task_id for task_id, patterns in tasks.items()
            if any(isinstance(pattern, str) and pattern.strip("/") and
                   (fnmatchcase(path, pattern) or path.startswith(pattern.rstrip("/") + "/"))
                   for pattern in patterns)]


def scope_review_options(state: Path, candidate: dict, run: str, package_ref: str) -> dict:
    """Only admitted, completed rejections with file-level evidence can nominate owners."""
    findings = [row for row in candidate["findings"] if row["product_repair_eligible"]
                and row["pointer"].startswith("/rework_items/") and row["evidence"].get("allowed_scope")]
    if not findings:
        return {}
    package = hydrate_plan_artifact_package(state, {
        "ref": package_ref, "sha256": candidate["plan_artifact_package_digest"]})
    if package["workflow_run_id"] != run or package["task_map_generation"] != candidate["task_map_generation"]:
        raise ValueError("candidate scope review Plan binding changed")
    ports = [port for port in [*package["produced"], *package["inherited"]]
             if port.get("logical_name") in {"task_map", "task-map", "task_map_json"}]
    if len(ports) != 1:
        return {}
    rows = hydrate_sidecar_ref(state, ports[0]).payload.get("tasks", [])
    owners = {row["task_id"]: row.get("allowed_paths") or [] for row in rows
              if row.get("task_id") and not row.get("write_free")}
    options = {}
    for finding in findings:
        paths = finding["evidence"]["allowed_scope"]
        if not isinstance(paths, list) or not set(finding["task_ids"]) <= owners.keys():
            continue
        matches = {}
        for path in paths:
            if not _concrete(path):
                continue
            tasks = _owners(owners, path)
            if len(tasks) == 1:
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
