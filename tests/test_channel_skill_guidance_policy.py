from pathlib import Path

import pytest

from zf.core.config.loader import ConfigError, _build_channel
from zf.core.config.schema import ProjectConfig, ZfConfig
from zf.core.skills.provenance import resolve_builtin_skill_source
from zf.runtime.channel_context import build_channel_context_pack
from zf.runtime.channel_sidecar import channel_context_pack_event_payload, hydrate_channel_context_pack_payload
from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
from zf.runtime.sidecar_refs import SidecarRefError


DOC = "skills/zf-document-reading/SKILL.md"
SYNTH = "skills/zf-channel-discussion-synthesizer/SKILL.md"


def materialize(root, policy):
    config = ZfConfig(project=ProjectConfig(name="test"), channel=_build_channel({"skill_guidance_policy": policy}))
    missing, refs = _materialize_channel_skill_refs(["skills/zf-channel-discussion-participant/SKILL.md", SYNTH], project_root=root, state_dir=root / "state", config=config)
    assert not missing
    return refs


def build(root, refs, *, stage="question_dedup_request_id", mode="multi_lens", role="synthesizer",
          provider="codex", provenance="template_inline", extra=None):
    trigger = {stage: "r8", **(extra or {})}
    channel = {"discussion": {"mode": mode}, "messages": [
        {"message_id": "msg1", "thread_id": "main", "role": "user", "text": "Decide", "refs": trigger}
    ]}
    return build_channel_context_pack(channel, channel_id="ch", thread_id="main", target_member_id="synthesizer",
        trigger_message_id="msg1", state_dir=root / "state", project_root=root, channel_role=role,
        role_context_ref="channel_roles/synthesizer.md", resolved_skill_refs=refs, skill_refs=[b["logical_ref"] for b in refs],
        profile_binding={"profile_provenance": provenance, "provider": provider})


def methods(pack):
    return {r["logical_ref"] for r in pack["skill_guidance"]}


def test_versioned_config_and_unchanged_evidence_on_replay(tmp_path):
    assert _build_channel({}).skill_guidance_policy == "full"
    with pytest.raises(ConfigError, match="skill_guidance_policy"):
        _build_channel({"skill_guidance_policy": "typo"})
    legacy = materialize(tmp_path, "full")
    opted = materialize(tmp_path, "phase-v1")
    before, after = build(tmp_path, legacy), build(tmp_path, opted)
    assert methods(before) - methods(after) == {DOC, "skills/zf-browser-e2e-contract/SKILL.md"}
    for field in ("skill_refs", "question_ledger_digest", "semantic_source_required_digests", "semantic_source_manifest_digest"):
        assert before[field] == after[field]
    assert methods(build(tmp_path, opted, stage="cross_review_request_id")) == methods(before) - {SYNTH}
    state = tmp_path / "state"
    envelope = channel_context_pack_event_payload(state, after, created_by="test")
    entry = next(r for r in opted if r["logical_ref"] == DOC)
    Path(entry["resolved_path"]).write_text("drift")
    replay = hydrate_channel_context_pack_payload(state, envelope, strict=True)
    assert replay["skill_guidance"] == after["skill_guidance"]
    with pytest.raises(SidecarRefError) as error:
        build(tmp_path, opted)
    assert error.value.code == "hash_mismatch"


@pytest.mark.parametrize("kwargs", [
    {"stage": "synthesis_request_id"}, {"stage": "consensus_review_id"}, {"role": "critic"},
    {"provenance": "project_catalog"}, {"mode": "clarification"}, {"provider": "claude-code"},
    {"extra": {"cross_review_request_id": "r9"}}, {"extra": {"evaluation_request_id": "r9"}},
])
def test_other_turns_keep_complete_methods(tmp_path, kwargs):
    refs = materialize(tmp_path, "phase-v1")
    assert methods(build(tmp_path, refs, **kwargs)) == {b["logical_ref"] for b in refs}


def test_project_copy_preserves_full_method_even_for_studied_bytes(tmp_path):
    dest = tmp_path / DOC
    dest.parent.mkdir(parents=True)
    dest.write_bytes(resolve_builtin_skill_source("zf-document-reading").read_bytes())
    refs = materialize(tmp_path, "phase-v1")
    project_entry = next(b for b in refs if b["logical_ref"] == DOC)
    assert project_entry["source"] == "project" and "guidance_policy" not in project_entry
    assert methods(build(tmp_path, refs)) == {r["logical_ref"] for r in refs}


def test_project_role_definition_keeps_full_companions(tmp_path):
    role = tmp_path / "channel_roles/synthesizer.md"
    role.parent.mkdir()
    role.write_text("Consult the full document method for every handoff.")
    refs = materialize(tmp_path, "phase-v1")
    assert methods(build(tmp_path, refs)) == {r["logical_ref"] for r in refs}

@pytest.mark.parametrize("stage", ["question_dedup_request_id", "cross_review_request_id", "synthesis_request_id"])
def test_opted_controller_reduces_only_qualified_method_bytes(tmp_path, stage):
    from zf.core.config.loader import load_config

    controller = load_config(Path(__file__).parents[1] / "zf-prd-v5.yaml")
    baseline = build(tmp_path, materialize(tmp_path, "full"), stage=stage)
    active = build(tmp_path, materialize(tmp_path, controller.channel.skill_guidance_policy), stage=stage)
    for field in ("skill_refs", "question_ledger_digest", "semantic_source_manifest_digest"):
        assert baseline[field] == active[field]

    def size(pack):
        return sum(len(r["content"].encode()) for r in pack["skill_guidance"])

    if stage == "synthesis_request_id":
        assert active["skill_guidance"] == baseline["skill_guidance"]
    else:
        assert 0 < size(active) <= size(baseline) * 0.8


@pytest.mark.parametrize("reviewer", ["arch", "dev_reviewer", "critic"])
def test_architecture_template_follows_target_project(tmp_path, reviewer):
    from zf.runtime.channel_templates import CHANNEL_TEMPLATES

    arch = next(m for m in CHANNEL_TEMPLATES["architecture-review"]["members"] if m["channel_role"] == reviewer)
    missing, refs = _materialize_channel_skill_refs(
        arch["skill_refs"], project_root=tmp_path, state_dir=tmp_path / "state",
        config=ZfConfig(project=ProjectConfig(name="outside")),
    )
    assert not missing
    names = {ref["logical_ref"] for ref in refs}
    assert "skills/zf-project-suggest/SKILL.md" in names
    assert not {"skills/zf-cr/SKILL.md", "skills/zf-harness-design-impl-game-review/SKILL.md"} & names
    source = resolve_builtin_skill_source("zf-project-suggest").read_text()
    assert "selected project" in source and "src/zf" not in source and "docs/design" not in source


@pytest.mark.parametrize("custom", ["skill", "role", "profile", "ambiguous"])
def test_phase_v2_preserves_unqualified_members(tmp_path, custom):
    if custom == "skill":
        dest = tmp_path / DOC
        dest.parent.mkdir(parents=True)
        dest.write_bytes(resolve_builtin_skill_source("zf-document-reading").read_bytes())
    if custom == "role":
        (tmp_path / "channel_roles").mkdir()
        (tmp_path / "channel_roles/synthesizer.md").write_text("Use all methods")
    refs = materialize(tmp_path, "phase-v2")
    opts = dict(provenance="project_catalog") if custom == "profile" else {}
    if custom == "ambiguous":
        opts["extra"] = {"cross_review_request_id": "other"}
    assert len(methods(build(tmp_path, refs, **opts))) == 5
    assert not methods(build(tmp_path, refs, stage="adaptive_next_round_id", **opts))


def test_omission_checks_the_omitted_body_first(tmp_path):
    refs = materialize(tmp_path, "phase-v2")
    assert DOC not in methods(build(tmp_path, refs))
    Path(next(row for row in refs if row["logical_ref"] == DOC)["resolved_path"]).write_text("modified")
    with pytest.raises(SidecarRefError) as error:
        build(tmp_path, refs)
    assert error.value.code == "hash_mismatch"


def test_phase_v2_qualified_excerpts_have_distinct_source_and_delivery_hashes(tmp_path):
    import hashlib

    refs = materialize(tmp_path, "phase-v2")
    participant = "skills/zf-channel-discussion-participant/SKILL.md"
    original = next(row for row in refs if row["logical_ref"] == participant)
    for stage in ("adaptive_next_round_id", "question_dedup_request_id", "cross_review_request_id"):
        pack = build(tmp_path, refs, stage=stage)
        selected = next(r for r in pack["skill_guidance"] if r["logical_ref"] == participant)
        assert selected["source_sha256"] == original["sha256"]
        assert selected["sha256"] == hashlib.sha256(selected["content"].encode()).hexdigest()
        assert selected["sha256"] != original["sha256"]
        assert "## 红线" in selected["content"]
        assert ("## 冻结" in selected["content"]) == (stage == "adaptive_next_round_id")
        assert ("## Phase 2" in selected["content"]) == (stage == "cross_review_request_id")
        envelope = channel_context_pack_event_payload(tmp_path / "state", pack, created_by="probe")
        replay = hydrate_channel_context_pack_payload(tmp_path / "state", envelope, strict=True)
        assert replay["skill_guidance"] == pack["skill_guidance"]
    complete = build(tmp_path, refs, stage="synthesis_request_id")
    assert next(r for r in complete["skill_guidance"] if r["logical_ref"] == participant)["sha256"] == original["sha256"]
