"""Hash-bound method bodies for self-contained Channel context packs."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from zf.core.skills.provenance import resolve_builtin_skill_source
from zf.runtime.sidecar_refs import SidecarRefError

# A revised method needs its own behavioral qualification before its body can be omitted.
PHASE_V1_DIGESTS = {
    "skills/zf-channel-discussion-participant/SKILL.md": "25bfa2d9e9437ffd1376479c72ac3084a9feec31700abd1e1406ab0b12b36870",
    "skills/zf-requirement-reconciliation/SKILL.md": "a3c82eabca4a2d58f352b1431fe9336fd6d490c2058b72691a4b180e3e2d092f",
    "skills/zf-document-reading/SKILL.md": "1f5637d95e668ebef2da1e28f4a68f4b0726556c6b2e785845b0e2d8497d74a8",
    "skills/zf-browser-e2e-contract/SKILL.md": "9c03cf4c50571f22d42f1a22277cf27088fc5688796179214f681ab33e0281ea",
    "skills/zf-channel-discussion-synthesizer/SKILL.md": "1b38805d952a94451dc6cfbb370c627789c98ffb3b3fd6b4c716b260d09623c9",
}
_PHASE_OMISSIONS = {
    "question_dedup_request_id": {"skills/zf-document-reading/SKILL.md", "skills/zf-browser-e2e-contract/SKILL.md"},
    "cross_review_request_id": {"skills/zf-channel-discussion-synthesizer/SKILL.md"},
    "synthesis_request_id": set(),
    "consensus_review_id": set(),
    "evaluation_request_id": set(),
}


def qualify_phase_bindings(bindings: list[dict[str, str]]) -> None:
    # A project companion can require a built-in document even when the latter is unmodified.
    if {r["logical_ref"]: r["sha256"] for r in bindings} != PHASE_V1_DIGESTS:
        return
    if any(str(resolve_builtin_skill_source(r["logical_ref"].split("/")[1])) != r["source"] for r in bindings):
        return
    for row in bindings:
        if any(row["logical_ref"] in omitted for omitted in _PHASE_OMISSIONS.values()):
            row["guidance_policy"] = "phase-v1"


def phase_omissions(
    mode: object, role: str, member: dict, definition: dict, trigger_refs: dict, bindings: list[dict],
) -> set[str]:
    if (mode, role, member.get("profile_provenance"), member.get("provider")) != (
        "multi_lens", "synthesizer", "template_inline", "codex",
    ):
        return set()
    if (definition.get("source"), definition.get("role_context_ref"), definition.get("sha256")) != (
        "package", "channel_roles/synthesizer.md", "d13b0db9a62f28ab108ee0a0313622f2f097e9aadfd1fe3285c7c93d6470105c",
    ):
        return set()
    stages = [key for key in _PHASE_OMISSIONS if trigger_refs.get(key)]
    if len(stages) != 1:
        return set()
    return {
        row["logical_ref"] for row in bindings
        if row.get("guidance_policy") == "phase-v1"
        and row.get("logical_ref") in _PHASE_OMISSIONS[stages[0]]
        and row.get("sha256") == PHASE_V1_DIGESTS[row["logical_ref"]]
    }


def load_channel_skill_guidance(
    refs: list[dict[str, Any]], *, state_dir: Path,
    project_root: Path | None, max_bytes: int = 98304,
) -> list[dict[str, str]]:
    roots = [(state_dir / "runtime-skills").resolve()]
    if project_root is not None:
        for folder in ("skills", "yoke"):
            root = (project_root / folder).resolve()
            if root.is_relative_to(project_root.resolve()):
                roots.append(root)
    result = []
    remaining = max_bytes
    for item in refs:
        logical = str(item.get("logical_ref") or "")
        path = Path(str(item.get("resolved_path") or "")).resolve()
        if not any(path.is_relative_to(root) for root in roots):
            raise SidecarRefError("ref_invalid", "channel skill is outside its materialized roots", ref=logical)
        try:
            with path.open("rb") as file:
                raw = file.read(remaining + 1)
        except OSError as exc:
            raise SidecarRefError("ref_missing", "channel skill body is unavailable", ref=logical) from exc
        if len(raw) > remaining:
            raise SidecarRefError("budget_exceeded", "channel skill guidance exceeds the context budget", ref=logical)
        digest = hashlib.sha256(raw).hexdigest()
        if digest != str(item.get("sha256") or ""):
            raise SidecarRefError("hash_mismatch", "channel skill body differs from its member binding", ref=logical)
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SidecarRefError("schema_unsupported", "channel skill body must be UTF-8", ref=logical) from exc
        result.append({"logical_ref": logical, "sha256": digest, "content": content})
        remaining -= len(raw)
    return result
