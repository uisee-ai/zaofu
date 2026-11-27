"""Hash-bound method bodies for self-contained Channel context packs."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from zf.runtime.sidecar_refs import SidecarRefError

# A revised method needs its own behavioral qualification before its body can be omitted.
PHASE_V1_DIGESTS = {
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


def phase_omissions(
    mode: object, role: str, member: dict, trigger_refs: dict, bindings: list[dict],
) -> set[str]:
    if (mode, role, member.get("profile_provenance"), member.get("provider")) != (
        "multi_lens", "synthesizer", "template_inline", "codex",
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
