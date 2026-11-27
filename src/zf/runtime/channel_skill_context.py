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
    "skills/zf-requirement-reconciliation/SKILL.md": "7c1bfcaeca92eb8ef946801cd537be00a309e94a1d2b46fb64c22c0df798857f",
    "skills/zf-document-reading/SKILL.md": "234220425cb14f9957d56dd7a1e7dd6a69ca546c2431edddb6c35ad688799cd7",
    "skills/zf-browser-e2e-contract/SKILL.md": "3c9d15ff14b7e664e0a5da8ed93c4580043a1247cd930e37c3f6608b7500cc56",
    "skills/zf-channel-discussion-synthesizer/SKILL.md": "c7f6ca54b4a8dacacf0daaf751047eb7a785e697675ff8817d9bc8a360a56a0d",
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
        roots.append((project_root / "skills").resolve())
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
