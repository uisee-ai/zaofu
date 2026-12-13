"""Pinned Channel method selection. Unstudied member bundles keep legacy behavior."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from zf.core.skills.provenance import resolve_builtin_skill_source


def _fingerprint(role_ref, role_digest, bindings):
    methods = sorted((item["logical_ref"], item["sha256"]) for item in bindings)
    return hashlib.sha256(json.dumps([role_ref, role_digest, methods]).encode()).hexdigest()


# Pin whole member contracts, including the role, entry points and transitive dependencies.
# A changed method must pass the template/phase regression suite before requalification.
_QUALIFIED = {
    # Quick change with separate blind controls and structured synthesis.
    "d549780cbfc42da052333e75089c1e03a3d13f83cbc7c779e3fe9cb7525cd1c0",  # tech_leader
    "84cacac1da6606da84ba254df8250d517a20d1d7a65e854bfed4701dfacc3ece",  # dev_reviewer
    "baa299d1e68ccba1f12f932cb3ec732aaf89af279f2dc18f34ac6333bb8432e7",  # qa_analyst
    # Quick-change synthesis with structured acceptance checks.
    "40fea69e1cc9d7b839ca6431bcdd3b75dc29ccfc54edb326f5b2cc08bc211b37",  # tech_leader
    "2c40b4b6cf257daa1500c21cf26a2d81951416ac09666148a361f0acfbba9aeb",  # dev_reviewer
    "160403f54716e7a0d3dd700c1e8f600a3782e8967942c1ebc72a682ed2818a60",  # qa_analyst
    # Quick-change counterexample lenses. Preserve previously frozen contracts.
    "886c48210cea7180f6fbfdf0078c310fdfdc1f8aca593b4c0d4d2ca5db25b566",  # tech_leader
    "b2047664d4ac5608b9f4bda0a07344e08fdb067d6e4df07e930894ae782a2acf",  # dev_reviewer
    "e23a74ed1e9988eb7d429c0df74a3cc86d862bca9844c97125a85e6d0ef7109b",  # qa_analyst
    "564751b34dd74ab356e0e9e742d1370f162928eb76eec65c7bff638325f8619b",  # prd-clarification/product_pm
    "0088cc34d3a2ea46f013ec4348d98d02cf66061699470cc1335047c88e26ba5c",  # prd-clarification/arch
    "3922513ae7879c0ac974dba57b228d9304b40b9958e2ceebec3219c6e69eb1cf",  # prd-clarification/critic
    "ee7c677a2a73ad7f8343983a01877fa6a537fa184f27b953bcc25214c6c62bac",  # prd-clarification/synthesizer
    "773dabeb78cf26874ebb83ed746d06b39454d5f1480b69bb817d67b814f4ede6",  # prd-clarification/security_reviewer
    "469776227c5091269221f2823ae53f8e9a1f6bb166bacd438fc0b7633225376e",  # prd-clarification/dev_reviewer
    "f3a76fd7f7b8cae40dd7bfcb88b89f6557ae48e0fdc750e58ed43247d4671947",  # research-review/researcher
    "6ee4e0be993407316e77c3ad0c25c1576144e1276d821b413074d4041f0d8179",  # research-review/arch
    "b7e2f6e0fd1ae289974ee1200d48c7243af05bc5da4f93efb4aac9a588d8b611",  # research-review/critic
    "34bffce8a96b1009905de5df06fc44391f9753ec0f64dc560b54a8f70c3537f9",  # research-review/synthesizer
    "30a6c26ed9f78d3bac4fca37684722dfd06a81dcdd5de9922de22e00ee3ce73a",  # architecture-review/arch
    "e6725673e0347c7ae8175d18907cde321e3365e4ec508802707722c2d23a2b6a",  # architecture-review/security_reviewer
    "9a365dbb4081034bac4a54ab29f4def5b441b429bcfe856fbe6df35eeeabb723",  # architecture-review/dev_reviewer
    "fdda870091d5f4ab1ee2e30440d598983b82e1f8d223b27c066efa341a236fef",  # architecture-review/critic
    "a548d92475d95b3190426f757c96c2997be5ea8b7cd401468518fdcd9b6e1544",  # quick-change/tech_leader
    "635f37d296b5f1d1ab5e107f4e53cf75fa87d4c3899f02a690ca74774e7b035d",  # quick-change/dev_reviewer
    "cdbd46112a077e19cf33c84e9cd53c5519fa4123663cc10f7ff08f628eb63d1e",  # quick-change/qa_analyst
    "0dd48ca24834e16967b8b6c6317a968d51affe213f62ff311166c91cba02033f",  # incident-triage/tech_leader
    "0febbc07f54ebb4a0477a652d5ddc9531cf8cdd8f1aebc923c8f1344ac626a95",  # incident-triage/qa_analyst
    "7d9374dcf833867b82a168db14f6753246eb0d767c0840fa20b142f22f27980c",  # incident-triage/security_reviewer
}


def mark_builtin_bindings(bindings: list[dict[str, str]]) -> None:
    """Opt in only newly materialized built-ins. Never mark a project copy."""
    for item in bindings:
        name = item["logical_ref"].split("/")[1]
        source = resolve_builtin_skill_source(name)
        if name == "source-verification":
            anchor = resolve_builtin_skill_source("zf-channel-research-participant")
            source = anchor.parents[2] / "yoke" / name / "SKILL.md" if anchor else None
        if source is None:
            return
        origin = item["resolved_path"] if item["source"] == "project" else item["source"]
        if str(source.resolve()) != origin:
            return
    for item in bindings:
        item["guidance_policy"] = "phase-v2"


def stage_selection(
    *, mode: object, role: str, member: dict, definition: dict, bindings: list[dict],
    blind: bool, triggers: dict, project_root: Path | None,
) -> set[str] | None:
    """Return allowed method refs, or None to preserve the original full/isolated behavior."""
    if (mode != "multi_lens" or member.get("profile_provenance") != "template_inline"
            or not bindings or any(row.get("guidance_policy") != "phase-v2" for row in bindings)):
        return None
    ref = definition.get("role_context_ref")
    if ref != f"channel_roles/{role.replace('_', '-')}.md":
        return None
    if definition.get("source") != "package":
        anchor = resolve_builtin_skill_source("zf-channel-discussion-participant")
        if not project_root or not anchor or project_root.resolve() != anchor.parents[2].resolve():
            return None
    if _fingerprint(ref, definition.get("sha256"), bindings) not in _QUALIFIED:
        return None
    stages = [key for key in ("question_dedup_request_id", "synthesis_request_id", "cross_review_request_id",
                              "consensus_review_id", "evaluation_request_id") if triggers.get(key)]
    names = {row["logical_ref"].split("/")[1]: row["logical_ref"] for row in bindings}
    if blind and not stages:
        # Independent turns cannot fetch files. Supply the lens without deliberation or writing methods.
        selected = set(names) - {
            "zf-channel-discussion-participant", "zf-channel-discussion-synthesizer",
            "zf-document-reading", "zf-browser-e2e-contract", "zf-requirement-reconciliation",
            "zf-channel-research-synthesizer",
        }
        if not selected:
            selected = {"zf-channel-discussion-participant"} & names.keys()
    elif not blind and stages == ["question_dedup_request_id"]:
        selected = names.keys() - {"zf-document-reading", "zf-browser-e2e-contract"}
    elif not blind and stages == ["cross_review_request_id"]:
        selected = names.keys() - {"zf-channel-discussion-synthesizer", "zf-browser-e2e-contract"}
    elif not blind and stages == ["consensus_review_id"]:
        selected = names.keys() - {"zf-channel-discussion-synthesizer"}
    else:
        return None
    return {names[name] for name in selected}


# Older snapshots have no standalone compatibility controls. Replay them in full.
_QUICK_BLIND_SHA256 = "38448feaf8c784b1d6ea6849af4b27c794f29c7b3fd5b23f138052c30dc59810"


def project_selected_guidance(
    rows: list[dict[str, str]], selected: set[str], *, blind: bool, triggers: dict,
) -> list[dict[str, str]]:
    """Project only qualified, hash-verified participant sections. Keep both digests for replay."""
    result = []
    for row in rows:
        if row["logical_ref"] not in selected:
            continue
        text = row["content"]
        if (blind and row["logical_ref"] == "skills/zf-channel-quick-change/SKILL.md"
                and row["sha256"] == _QUICK_BLIND_SHA256):
            text = text[:text.index("## Acceptance check for synthesis only")] + text[text.index("## Boundary"):]
        elif row["logical_ref"] == "skills/zf-channel-discussion-participant/SKILL.md":
            # Exact section boundaries are part of the pinned bundle, never inferred from project prose.
            if blind:
                text = (text[:text.index("## Phase 2")] +
                        text[text.index("## 冻结"):text.index("## 签收")] +
                        text[text.index("## 红线"):text.index("## 准确性与完整性复审")])
            elif triggers.get("question_dedup_request_id"):
                text = text[:text.index("## Phase 1")] + text[text.index("## 红线"):]
            elif triggers.get("cross_review_request_id"):
                text = (text[:text.index("## Phase 1")] +
                        text[text.index("## Phase 2"):text.index("## 冻结")] +
                        text[text.index("## 红线"):])
        if text != row["content"]:
            row = dict(row, content=text, source_sha256=row["sha256"],
                       sha256=hashlib.sha256(text.encode()).hexdigest())
        result.append(row)
    return result
