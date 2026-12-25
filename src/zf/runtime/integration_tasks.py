"""Resolve tracker delivery from canonical tasks. A projected link is never a write grant."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from zf.core.task.schema import Task
from zf.core.task.store import TaskStore
from zf.integrations.trackers import require
from zf.runtime.project_integrations import digest
from zf.runtime.task_contract_authority import task_execution_binding
from zf.runtime.workflow_anchor import is_workflow_fanout_anchor_task


def verified(task: Task) -> bool:
    return bool(
        task.status == "done"
        and task.evidence
        and task.evidence.verified_at
        and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", task.evidence.commit)
    )


def scope_version(link: dict, commits: dict[str, str]) -> str:
    return digest([link.get("request_id"), link.get("run_id"), link.get("feature_id"), commits])


def delivery_review_key(binding, item, link, version):
    """A delivery review is valid for exactly one source observation and verified scope."""
    return digest(
        [
            binding["id"],
            binding["revision"],
            binding["account_revision"],
            item["key"],
            item["digest"],
            item["kind"],
            link.get("accepted"),
            link.get("task_id"),
            link.get("agent_id"),
            version,
        ]
    )


@dataclass
class DeliveryScope:
    tasks: list[Task]
    conflict: bool

    def summary(self, link: dict) -> dict:
        commits = {t.id: t.evidence.commit for t in self.tasks if verified(t)}
        return {
            "task_ids": [t.id for t in self.tasks],
            "verified_count": len(commits),
            "scope_version": scope_version(link, commits),
            "scope_conflict": self.conflict,
        }


class DeliveryTasks:
    """Index once per read, including archived members. Active records win during archival."""

    def __init__(self, state: Path):
        self.state = state.resolve()
        self.tasks: dict[str, Task] = {}
        self.runs: dict[str, set[str]] = defaultdict(set)
        self.requests: dict[str, set[str]] = defaultdict(set)
        self.reviews: dict[str, set[str]] = defaultdict(set)
        for task in TaskStore(state / "kanban.json").list_all_with_archive():
            if task.id in self.tasks or is_workflow_fanout_anchor_task(task):
                continue
            self.tasks[task.id] = task
            binding = task_execution_binding(task)
            if binding.workflow_run_id:
                self.runs[binding.workflow_run_id].add(task.id)
            if binding.request_id:
                self.requests[binding.request_id].add(task.id)
            if task.contract.source_ref:
                self.reviews[self._source_ref(task)].add(task.id)

    def _source_ref(self, task: Task) -> str:
        ref = Path(task.contract.source_ref)
        return ref.relative_to(self.state).as_posix() if ref.is_relative_to(self.state) else ref.as_posix()

    def _matches_revision(self, task: Task, key: str, link: dict, review_ref: str) -> bool:
        from zf.runtime.sidecar_refs import hydrate_sidecar_ref
        from zf.runtime.task_doc import compute_task_capsule_revisions
        from zf.runtime.workflow_requests import hydrate_workflow_requirement, load_workflow_request

        contract = task.contract
        expected = link.get("source_revision")
        if contract.tracker_revision and contract.tracker_revision != expected:
            return False
        if not contract.capsule_revision:
            return (contract.source_revision or contract.tracker_revision) == expected
        if contract.source_revision != compute_task_capsule_revisions(task)["source_revision"]:
            return False
        if contract.tracker_revision and (not review_ref or self._source_ref(task) != review_ref):
            return True

        # Plan writers may carry only a review reference and a run binding. Recover
        # the external version from the approved, digest-checked requirement.
        request = link.get("request_id")
        if not request or not link.get("run_id") or self._source_ref(task) != review_ref:
            return False
        try:
            current = load_workflow_request(self.state, request)
            if current.get("revision") != link.get("request_revision") or current.get("run_id") != link["run_id"]:
                return False
            requirement = hydrate_workflow_requirement(self.state, current)
            refs = requirement.get("source_refs")
            if not (
                requirement.get("confirmed") is True
                and isinstance(refs, dict)
                and refs.get("integration_review") == request
                and refs.get("source_key") == key
                and refs.get("source_revision") == expected
                and refs.get("integration_item_digest") == link.get("accepted")
                and refs.get("source_digest")
            ):
                return False
            hydrate_sidecar_ref(self.state, {"ref": review_ref, "sha256": refs["source_digest"]})
        except (OSError, ValueError):
            return False
        return True

    def resolve(self, key: str, link: dict) -> DeliveryScope:
        run = link.get("run_id")
        request = link.get("request_id")
        manual = link.get("task_id")
        review_ref = f"artifacts/integrations/{request}/review.json" if request else ""
        ids = set()
        if run:
            ids.update(self.runs.get(run, ()))
            ids.update(self.requests.get(request, ()))
            ids.update(self.reviews.get(review_ref, ()))
        elif manual:
            ids.add(manual)
        conflict = bool(manual and manual not in ids)
        tasks = []
        for task_id in sorted(ids):
            task = self.tasks.get(task_id)
            if not task:
                conflict = True
                continue
            binding = task_execution_binding(task)
            contract = task.contract
            # Writer tasks can have their own plan/source-index keys and revisions.
            # Only a tracker identity or a direct review ref asserts tracker provenance.
            source = contract.source_key
            ref = self._source_ref(task)
            direct_review = request and ref.startswith("artifacts/integrations/")
            if (
                (run and binding.workflow_run_id and binding.workflow_run_id != run)
                or (request and binding.request_id and binding.request_id != request)
                or (
                    binding.request_revision
                    and link.get("request_revision")
                    and binding.request_revision != link["request_revision"]
                )
                or (direct_review and (ref != review_ref or source != key))
                or (key and re.fullmatch(r"[0-9a-f]{64}", source) and source != key)
                or (
                    source == key
                    and key
                    and (
                        direct_review
                        or contract.tracker_revision
                        or (contract.source_revision and link.get("source_revision"))
                    )
                    and not self._matches_revision(task, key, link, review_ref)
                )
                or (
                    link.get("feature_id")
                    and contract.feature_id
                    and contract.feature_id != link["feature_id"]
                )
            ):
                conflict = True
                continue
            tasks.append(task)
        return DeliveryScope(tasks, conflict)

    def project(self, key: str, link: dict) -> dict:
        projected = dict(link)
        if link.get("run_id") or link.get("task_id") or link.get("request_id"):
            projected.update(self.resolve(key, link).summary(link))
        if link.get("history"):
            projected["history"] = [
                {**old, "task_ids": [t.id for t in self.resolve(key, old).tasks]} for old in link["history"]
            ]
        return projected


def delivery_evidence(service, link: dict, *, key: str = "", close: bool = False) -> dict[str, str]:
    """Rebuild the full scope at the write boundary, independent of board filters."""
    reviewed = link.get("reviewed") or {}
    if link.get("request_id"):
        from zf.runtime.workflow_requests import load_workflow_request

        current = load_workflow_request(service.state, link["request_id"])
        require(
            current
            and current["revision"] == link.get("request_revision")
            and current.get("source_workflow_input_manifest_digest") == link.get("source_manifest_digest")
            and current.get("status") != "rejected"
            and (not current.get("run_id") or current["run_id"] == link.get("run_id"))
            and reviewed.get("source_key") == key
            and reviewed.get("source_digest") == link.get("accepted")
            and reviewed.get("source_revision") == link.get("source_revision")
            and reviewed.get("feature_id") == link.get("feature_id", "")
            and reviewed.get("agent_id", "") == link.get("agent_id", ""),
            "Review the changed delivery scope first",
            409,
        )
    index = DeliveryTasks(service.state)
    scope = index.resolve(key, link)
    require(not scope.conflict, "Task provenance conflicts with this delivery", 409)
    require(
        scope.tasks and all(verified(t) for t in scope.tasks),
        "Every linked Task needs verified commit evidence",
        409,
    )
    if close:
        from zf.runtime.managed_git import run

        branch = service.config.runtime.git.ship_target_branch
        require(
            branch and all(t.contract.acceptance_criteria for t in scope.tasks),
            "Explicit accepted scope and landing branch required",
            409,
        )
        landing = list(scope.tasks)
        feature = link.get("feature_id")
        if feature:
            members = [t for t in index.tasks.values() if t.contract.feature_id == feature]
            require(
                (link.get("run_id") or all(t.contract.feature_id == feature for t in scope.tasks))
                and all(verified(t) for t in members),
                "Incomplete or cancelled feature work",
                409,
            )
            landing.extend(members)
        for commit in sorted({t.evidence.commit for t in landing}):
            require(
                not run(
                    service.root,
                    "merge-base",
                    "--is-ancestor",
                    commit,
                    "refs/heads/" + branch,
                    check=False,
                ).returncode,
                "Target branch landing evidence required",
                409,
            )
    return {t.id: t.evidence.commit for t in scope.tasks}
