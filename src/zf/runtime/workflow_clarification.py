"""Mechanical question deduplication and revision-bound PRD input confirmation."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zf.runtime.workflow_acceptance_budget import approved_budget_ms, budget_question, is_budget_question, valid_clarification
from zf.runtime.workflow_inputs import hydrate_request_workflow_input_manifest
from zf.runtime.workflow_paths import project_path
from zf.runtime.workflow_request_concurrency import WorkflowRequestConflict
from zf.runtime.workflow_requirement_specs import normalize_clarification_answers

_FAMILIES = {"PrdFlow": "prd", "IssueFlow": "issue", "RefactorFlow": "refactor", "Workflow": "workflow"}
_TARGET_PROMPT = "Please provide target_root for prd."
_INPUT_PROMPT = "Confirm the requirements source for prd."


def prd_questions(
    questions: list[str], requirement: dict[str, Any], *, registered: bool, independent: bool = False,
) -> list[str]:
    """Do not reopen an answered decision when the model repeats its exact wording."""
    answered = {" ".join(row["question"].split()) for row in
                normalize_clarification_answers(requirement.get("clarification_answers"))}
    pending = [q for q in questions if " ".join(q.split()) not in answered]
    if independent and approved_budget_ms(requirement) is None:
        question = budget_question(requirement)
        if question not in pending:
            pending.append(question)
    # A prefilled directory alone cannot satisfy a registered controller's source contract.
    if (registered and not pending and requirement.get("target_root")
            and not requirement.get("source_ref") and not requirement.get("task_input_binding")
            and not requirement.get("task_input_contract_ref")):
        return [_INPUT_PROMPT]
    return pending


def merge_questions(questions: list[str], kind: str, missing: list[str] | None = None) -> list[str]:
    """Keep the first wording and replace only redundant system field prompts."""
    fields = {f"Please provide {field} for {kind}.": field
              for field in ("objective", "source_root", "target_root")}
    unique: dict[str, str] = {}
    for question in questions:
        if not isinstance(question, str):
            continue
        value = question.strip()
        if value:
            unique.setdefault(" ".join(value.split()), value)
    result = [value for key, value in unique.items() if key not in fields]
    for prompt, field in fields.items():
        needed = field in missing if missing is not None else prompt in unique
        if not needed:
            continue
        aliases = {"target_root": r"target[ _]root|(?:目标|落地)根?目录", "source_root": r"source[ _]root|源根?目录"}
        token = aliases.get(field, field)
        if not any(re.search(rf"(?<![a-zA-Z0-9_])(?:{token})(?![a-zA-Z0-9_])", q, re.I) for q in result):
            result.append(prompt)
    return result


def review_questions(request: dict[str, Any]) -> list[str]:
    kind = _FAMILIES.get(str(request.get("selected_flow_family")), request.get("kind", ""))
    return merge_questions(request.get("open_questions") or [], kind)


def review_form_questions(state_dir: Path, root: Path, request: dict[str, Any]) -> list[str]:
    """Leave the target pending for the structured source confirmation on the next revision."""
    questions = review_questions(request)
    if len(questions) > 1 and _TARGET_PROMPT in questions:
        if input_offer(state_dir, root, {**request, "open_questions": [_TARGET_PROMPT]}):
            return [q for q in questions if q != _TARGET_PROMPT]
    return questions


def continue_input_review(
    state_dir: Path, root: Path, prior: dict[str, Any], projection: dict[str, Any],
    answers: list[dict[str, str]],
) -> None:
    """Keep business answers separate from the operator's source authorization."""
    if prior.get("status") != "clarifying":
        return
    previous = review_questions(prior)
    # Explicit PRD requests reach this form without a synthesis-selected family.
    direct_budget = prior.get("kind") == "prd" and any(map(is_budget_question, previous))
    if prior.get("selected_flow_family") != "PrdFlow" and not direct_budget:
        return
    # A partial reply cannot discharge questions omitted from the client-side remainder.
    answered = {row["question"] for row in normalize_clarification_answers(answers) if valid_clarification(row)}
    remaining = [q for q in previous if q not in answered]
    pending = merge_questions([*remaining, *projection["open_questions"]], "prd")
    if pending:
        projection.update(status="clarifying", selected_flow_family="PrdFlow", open_questions=pending)
        return
    if previous == [_INPUT_PROMPT]:
        return
    review = {"status": "clarifying", "selected_flow_family": "PrdFlow", "open_questions": [_INPUT_PROMPT]}
    if input_offer(state_dir, root, {**projection, **review}):
        projection.update(review)


def input_offer(state_dir: Path, root: Path, request: dict[str, Any]) -> dict[str, str] | None:
    """Offer only a verified, existing intake for a single pending PRD binding."""
    from zf.runtime.workflow_requests import hydrate_workflow_requirement

    if (request.get("status") != "clarifying" or request.get("run_id")
            or request.get("selected_flow_family") != "PrdFlow"):
        return None
    questions = review_questions(request)
    if len(questions) != 1:
        return None
    question = questions[0]
    try:
        spec = hydrate_workflow_requirement(state_dir, request)
        if (spec.get("source_ref") or spec.get("task_input_binding")
                or spec.get("task_input_contract_ref") or not spec.get("objective")):
            return None
        manifest = hydrate_request_workflow_input_manifest(state_dir, request)
        ref = manifest.get("intake_json_ref")
        if (not ref or manifest.get("source_ref") or manifest.get("task_input_binding")
                or ref not in manifest.get("artifact_refs", [])
                or manifest.get("requirement_spec_digest") != request.get("requirement_spec_digest")
                or manifest.get("request_revision") != request.get("revision")):
            return None
        root = root.resolve()
        target = project_path(root, spec.get("target_root") or ".", field="target_root")
        if not target.is_dir():
            return None
        path = project_path(root, ref, field="intake_json_ref")
        if ((root / ref).is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000):
            return None
        source = str(path.resolve().relative_to(root))
        raw = path.read_bytes()
        intake = json.loads(raw)
        if (not isinstance(intake, dict) or intake.get("schema_version") != "workflow.intake.v1"
                or any(intake.get(key) != spec.get(key) for key in ("request_id", "project_id", "objective"))):
            return None
    except (ValueError, TypeError, OSError, RuntimeError):
        return None
    # Only a mechanical binding decision can be replaced with a structured answer.
    # Questions containing extra decisions stay visible in the free-text form.
    if question not in (_TARGET_PROMPT, _INPUT_PROMPT) and not _is_binding_question(question, source):
        return None
    return {"source": source, "digest": hashlib.sha256(raw).hexdigest(),
            "target": str(target.resolve().relative_to(root)), "project": root.name}


def _is_binding_question(question: str, source: str) -> bool:
    if source not in question or len(re.findall(r"[?？]", question)) != 1:
        return False
    filename = re.escape(source)
    text = question.replace("`", "").strip()
    return bool(re.search(
        rf"(?:^|[。!！]\s*)是否(?:将|使用)(?:已有|现有|当前)?(?:需求清单|需求文件)?\s*{filename}"
        r"\s*(?:绑定为|作为)\s*source_ref[，,]?\s*并(?:将|使用)\s*(?:[\w.-]+\s*)?"
        r"项目根目录\s*(?:[（(]\.[）)])?\s*(?:绑定为|作为)\s*target_root[?？]$"
        rf"|(?:^|[.!]\s+)should (?:we|i) (?:bind|use) {filename} as source_ref and "
        r"(?:(?:bind|use) )?(?:the )?project root (?:\(\.\) )?as target_root\?$",
        text, re.I,
    ))


@dataclass(frozen=True)
class InputConfirmation:
    root: Path
    request_id: str
    intake_path: Path
    digest: str

    def resolve(self, state_dir: Path, request: dict[str, Any], target: str) -> tuple[str, str]:
        """Recheck under the mutation lock. Never use a model or client path as source."""
        offer = input_offer(state_dir, self.root, request)
        if (not offer or self.request_id != request["request_id"] or self.digest != offer["digest"]
                or self.intake_path != self.root.resolve() / offer["source"]):
            raise WorkflowRequestConflict("Workflow inputs changed. Refresh and review the current request.")
        if not target.strip() or any(c in target for c in ("\0", "\n", "\r")):
            raise ValueError("A project directory is required.")
        path = project_path(self.root, target.strip(), field="target_root")
        if not path.is_dir():
            raise ValueError("Target must be an existing directory inside the project.")
        return offer["source"], str(path.resolve().relative_to(self.root.resolve()))
