"""Check Workflow and Channel method delivery without calling providers or writing project state."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace

from zf.core.config.loader import load_config
from zf.core.skills.materialize import materialize_role_skills
from zf.core.task.schema import Task
from zf.runtime.channel_context import build_channel_context_pack
from zf.runtime.channel_contracts import active_channel_resolved_skill_refs, active_channel_skill_refs
from zf.runtime.channel_provider_prompt import build_channel_provider_prompt, build_channel_system_prompt
from zf.runtime.channel_skill_materialization import _materialize_channel_skill_refs
from zf.runtime.channel_templates import CHANNEL_TEMPLATES, materialize_channel_template
from zf.runtime.skill_briefing import render_skill_briefing_section
from zf.runtime.task_pipeline_runtime import _effective_pipeline_role

ROOT = Path(__file__).resolve().parents[1]
PHASES = ("initial", "adaptive_next_round_id", "question_dedup_request_id",
          "cross_review_request_id", "synthesis_request_id", "consensus_review_id")
BLIND = PHASES[:2]


def workflow(config, state):
    roles = {r.instance_id: r for r in config.roles}
    runtime = SimpleNamespace(config=config, project_root=ROOT, state_dir=state)
    methods = {"impl": "tdd-evidence", "verify": "zf-browser-e2e-contract"}
    for arm in ("shared", "scoped"):
        task = Task(id=f"fixture-{arm}", skills_required=list(methods.values()) if arm == "shared" else [],
                    stage_skills_required={k: [v] for k, v in methods.items()} if arm == "scoped" else {})
        for stage, lane in (("impl", "dev-lane-0"), ("verify", "verify-lane-0")):
            role = _effective_pipeline_role(runtime, roles[lane], workflow_run_id="fixture",
                                            task_map_generation="v1", policy={}, task=task, stage=stage)
            package = materialize_role_skills(config=config, role=role, project_root=ROOT,
                                             state_dir=state / arm / stage,
                                             provider_skill_root=state / arm / stage / "methods")
            entries = list(package.skills)
            required = {s.name for s in entries if s.auto_inject and s.status == "resolved"}
            expected = set(methods.values()) if arm == "shared" else {methods[stage]}
            enabled = {s.name for s in entries}
            prompt = "\n".join(render_skill_briefing_section(role, entries))
            yield dict(arm=arm, stage=stage, role=lane, enabled=sorted(enabled), required=sorted(required),
                       missing=sorted(expected - required), extra=sorted((enabled & set(methods.values())) - expected),
                       unbound=[s.name for s in entries if s.status != "resolved"], index_bytes=len(prompt.encode()))


def turn(root, state, member, refs, phase):
    role = member["channel_role"]
    message = dict(message_id=phase, thread_id="main", role="user", text="Review the export requirement",
                   refs={} if phase == "initial" else {phase: "fixture"})
    channel = dict(discussion={"mode": "multi_lens"},
                   discussions={"main": {"product_mode": "multi_lens", "requirement_message_id": "initial"}},
                   messages=[dict(message_id="prior", thread_id="main", role="assistant", text="PRIVATE_PEER_VIEW"),
                             message])
    pack = build_channel_context_pack(
        channel, channel_id="study", thread_id="main", target_member_id=member["member_id"],
        trigger_message_id=phase, channel_role=role, role_context_ref=member["role_context_ref"],
        profile_binding=member, state_dir=state, project_root=root,
        skill_refs=active_channel_skill_refs(member["skill_refs"], discussion_mode="multi_lens"),
        resolved_skill_refs=active_channel_resolved_skill_refs(refs, discussion_mode="multi_lens"),
    )
    channel["context_packs"] = {pack["context_pack_id"]: pack}
    prompt = build_channel_system_prompt(member, channel=channel) + build_channel_provider_prompt(
        channel=channel, member=member, request={"context_pack_id": pack["context_pack_id"]}, message=message,
    )
    methods = pack["skill_guidance"]
    return dict(methods=[m["logical_ref"].split("/")[1] for m in methods],
                bytes=sum(len(m["content"].encode()) for m in methods),
                prompt_bytes=len(prompt.encode()), tools_blocked="Do not call tools" in prompt,
                peer_leak=phase in BLIND and "PRIVATE_PEER_VIEW" in prompt,
                ledger=pack.get("question_ledger_digest"), sources=pack.get("semantic_source_manifest_digest"))


def channels(config, directory):
    root = directory / "external"
    root.mkdir()
    for template_id in CHANNEL_TEMPLATES:
        template, error = materialize_channel_template(
            template_id, overrides={"backend": "codex", "discussion_mode": "multi_lens"},
        )
        if error:
            raise ValueError(error)
        for original in template["members"]:
            role = original["channel_role"]
            bindings = {}
            for policy in ("full", "phase-v2"):
                cfg = replace(config, channel=replace(config.channel, skill_guidance_policy=policy))
                state = directory / policy
                missing, refs = _materialize_channel_skill_refs(
                    original["skill_refs"], project_root=root, state_dir=state, config=cfg,
                )
                if missing:
                    raise ValueError(f"{template_id}/{role}: unresolved {missing}")
                member = dict(original, profile_provenance="template_inline", provider="codex",
                              resolved_skill_refs=refs)
                bindings[policy] = (root, state, member, refs)
            for phase in PHASES:
                before, after = (turn(*bindings[policy], phase) for policy in ("full", "phase-v2"))
                issues = []
                if after["peer_leak"] or not after["tools_blocked"]:
                    issues.append("isolation")
                if any(after[key] != before[key] for key in ("ledger", "sources")):
                    issues.append("evidence_changed")
                if phase in BLIND and not after["methods"]:
                    issues.append("missing_lens")
                if phase == "synthesis_request_id" and before["methods"] != after["methods"]:
                    issues.append("incomplete_synthesis")
                if phase not in BLIND and not set(after["methods"]).issubset(before["methods"]):
                    issues.append("unbound_method")
                yield dict(template=template_id, role=role, phase=phase, full=before, candidate=after, issues=issues)


def evaluate(config):
    with tempfile.TemporaryDirectory(prefix="zf-stage-study-") as tmp:
        path = Path(tmp)
        tasks = list(workflow(config, path / "workflow"))
        turns = list(channels(config, path))
    failures = sum(bool(t["missing"] or t["extra"] or t["unbound"]) for t in tasks)
    failures += sum(bool(t["issues"]) for t in turns)
    return dict(schema="skill-stage-delivery.v1", provider_calls=0, failures=failures,
                workflow=tasks, channels=turns, outcomes=None)


def reviewed_outcomes(path: Path):
    """Aggregate human labels only for paired tasks with locally verifiable receipts."""
    import hashlib

    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("expected paired reviews")
    ids = set()
    rows = []
    for case in cases:
        if not case["id"] or case["id"] in ids:
            raise ValueError("duplicate or empty case")
        ids.add(case["id"])
        goals = set(case["points"])
        conflicts = set(case["conflicts"])
        if not goals or not case.get("reviewer") or set(case["arms"]) != {"original", "candidate"}:
            raise ValueError("missing rubric, reviewer or arm")
        digests = set()
        for arm, result in case["arms"].items():
            receipt = (path.parent / result["receipt"]).resolve()
            if not receipt.is_relative_to(path.parent.resolve()) or not receipt.is_file():
                raise ValueError("missing local receipt")
            digest = hashlib.sha256(receipt.read_bytes()).hexdigest()
            if digest != result["sha256"] or digest in digests or not receipt.stat().st_size:
                raise ValueError("mismatched or reused receipt")
            digests.add(digest)
            first, rework = result["first_pass"], result["rework"]
            if type(first) is not bool or type(rework) is not int or rework < 0:
                raise ValueError("invalid delivery outcome")
            found, detected, kept = result["independent"], set(result["detected"]), set(result["retained"])
            if not isinstance(found, list) or (set(found) | kept) - goals or detected - conflicts:
                raise ValueError("labels outside the task rubric")
            rows.append(dict(case=case["id"], arm=arm, first_pass=first, rework=rework,
                             independent_coverage=len(set(found)) / len(goals),
                             duplicate_rate=1 - len(set(found)) / len(found) if found else None,
                             conflict_recall=len(detected) / len(conflicts) if conflicts else None,
                             synthesis_omission=len(goals - kept) / len(goals)))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "zf-prd-v5.yaml")
    parser.add_argument("--reviews", type=Path, help="paired human assessments with receipt digests")
    args = parser.parse_args()
    result = evaluate(load_config(args.config.resolve()))
    if args.reviews:
        result["outcomes"] = reviewed_outcomes(args.reviews)
    print(json.dumps(result, indent=2))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
