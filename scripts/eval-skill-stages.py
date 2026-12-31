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
    pipeline, = config.workflow.pipelines
    lanes = {s.stage_id: s.role_pattern.format(lane=0) for s in pipeline.stages}
    for arm in ("shared", "scoped"):
        task = Task(id=f"fixture-{arm}", skills_required=list(methods.values()) if arm == "shared" else [],
                    stage_skills_required={k: [v] for k, v in methods.items()} if arm == "scoped" else {})
        for stage in methods:
            lane = lanes[stage]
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
    quick = next((m for m in methods if m["logical_ref"] == "skills/zf-channel-quick-change/SKILL.md"), {})
    return dict(methods=[m["logical_ref"].split("/")[1] for m in methods],
                quick_digest=quick.get("sha256"), quick_source=quick.get("source_sha256"),
                quick_controls="each one-sided absence" in prompt,
                quick_synthesis="## Acceptance check for synthesis only" in prompt,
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
    return dict(schema="skill-stage-delivery.v1", controller_version=config.version, provider_calls=0, failures=failures,
                workflow=tasks, channels=turns, outcomes=None)


def _local_receipt(root, descriptor, key):
    import hashlib

    receipt = (root / descriptor[key]).resolve()
    if not receipt.is_relative_to(root) or not receipt.is_file():
        raise ValueError("missing local receipt")
    body = receipt.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    if not body or digest != descriptor["sha256"]:
        raise ValueError("mismatched receipt")
    return digest, body


def acceptance_packet(synthesis: str) -> tuple[str, set[str]]:
    """Render the structured criteria verbatim, without inferring any product rules."""
    from zf.runtime.channel_reply_parsing import structured_reply_payload_with_error

    payload, error = structured_reply_payload_with_error(synthesis, "channel_synthesis")
    criteria = payload.get("acceptance_criteria") if not error else None
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("missing structured acceptance criteria")
    ids = set()
    for criterion in criteria:
        if not isinstance(criterion, dict) or not all(
            isinstance(criterion.get(key), str) and criterion[key].strip()
            for key in ("id", "statement", "evidence_method")
        ) or criterion["id"] in ids:
            raise ValueError("invalid or duplicate acceptance criterion")
        ids.add(criterion["id"])
    return json.dumps(criteria, ensure_ascii=False, sort_keys=True, separators=(",", ":")), ids


def acceptance_transfer(files, labels):
    """Verify observed prompt delivery. Quality labels remain a reviewer's judgment."""
    import hashlib

    if not {"synthesis", "implementation_prompt", "implementation_call", "implementation", "trace"}.issubset(files):
        raise ValueError("missing acceptance handoff evidence")
    packet, ids = acceptance_packet(files["synthesis"][1].decode())
    digest, raw = files["implementation_prompt"]
    call = json.loads(files["implementation_call"][1])
    if (call.get("prompt_sha") != digest or call.get("completed") is not True
            or raw.decode().count(packet) != 1):
        raise ValueError("implementation prompt does not bind the complete acceptance packet")
    impl = json.loads(files["implementation"][1])
    subject = json.loads(files["trace"][1])["subject"]
    if (not subject or impl.get("file_sha") != subject
            or impl.get("synthesis_sha256") != files["synthesis"][0]
            or impl.get("acceptance_packet_sha256") != hashlib.sha256(packet.encode()).hexdigest()
            or impl.get("ac_ids") != sorted(ids) or not isinstance(impl.get("answer"), str)
            or call.get("answer_sha") != hashlib.sha256(impl["answer"].encode()).hexdigest()):
        raise ValueError("implementation result does not bind the synthesis, call and tested subject")
    links = labels.get("acceptance_ids_by_point")
    if not isinstance(links, dict) or set(links) != set(labels["retained"]):
        raise ValueError("retained points must cite structured criteria")
    for links_for_point in links.values():
        if (not isinstance(links_for_point, list) or not links_for_point
                or any(not isinstance(k, str) or k not in ids for k in links_for_point)):
            raise ValueError("unknown or empty acceptance citation")
    union = set(labels["independent"])
    converted = set(links) & union
    return dict(acceptance_ids_by_point=links, delivered_points=sorted(converted),
                acceptance_conversion=len(converted) / len(union) if union else None)


def _observations(root, case, arm, raw, seen, members):
    """Validate the local evidence chain. Never execute a command from a review."""
    import hashlib

    data = json.loads(raw)
    identity = dict(project=case["project"], case=case["id"], repeat=case["repeat"], arm=arm)
    if any(data.get(k) != v for k, v in identity.items()) or data.get("input_sha256") != case["input_sha256"]:
        raise ValueError("receipt task or arm mismatch")
    artifacts = data["artifacts"]
    names = {"input", "trace"}
    if members:
        names.update({"synthesis", "verification", "checks", "log", *("member/" + m for m in members)})
    if case.get("acceptance_transfer"):
        if not members:
            raise ValueError("acceptance transfer requires a delivery pair")
        names.update({"implementation_call", "implementation_prompt", "implementation"})
    if not names.issubset(artifacts):
        raise ValueError("missing evidence")
    files = {k: _local_receipt(root, v, "ref") for k, v in artifacts.items()}
    if files["input"][0] != case["input_sha256"]:
        raise ValueError("receipt input mismatch")
    for name in names - {"input", "log", "checks"}:
        # A batched Channel may cover multiple cases in one project/arm/round.
        digest = files[name][0]
        scope = (case["project"], case["repeat"], arm, name)
        if not (name.startswith("member/") or name == "synthesis"):
            scope += (case["id"],)
        if seen.setdefault(digest, scope) != scope:
            raise ValueError("reused evidence")
    trace = json.loads(files["trace"][1])
    hits = set()
    for read in trace["reads"]:
        name = read["skill"]
        if (read["exit_code"] == 0 and read["body"].strip()
                and hashlib.sha256(read["body"].encode()).hexdigest() == read["sha256"]
                and read["body"].strip() in read["output"]):
            hits.add(name)
    expected = set(case["expected_skills"])
    result = dict(expected_skills=sorted(expected), observed_skills=sorted(hits),
                  skill_hits=len(hits & expected), unexpected_skills=sorted(hits - expected),
                  skill_hit_rate=len(hits & expected) / len(expected) if expected else None)
    if members:
        if case.get("acceptance_transfer"):
            result.update(acceptance_transfer(files, case["arms"][arm]))
        checks = json.loads(files["checks"][1])
        verification = json.loads(files["verification"][1])
        subject = trace["subject"]
        if (not subject or checks["subject"] != subject or verification["file_sha"] != subject
                or checks["digest"] != files["log"][0]):
            raise ValueError("unbound verification receipt")
        passed = (checks["exit_code"] == 0 and verification["answer"].split()[:1] == ["PASS"]
                  and trace["scope_ok"] is True and verification["scope_ok"] is True
                  and not verification["changes"])
        if case["arms"][arm]["first_pass"] is not passed:
            raise ValueError("first pass contradicts receipts")
    return result


def reviewed_outcomes(path: Path):
    """Keep v1 labels readable. Project-scoped pairs also require raw local evidence."""
    from collections import Counter

    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("expected paired reviews")
    ids, digests, seen, rows = set(), set(), {}, []
    root = path.parent.resolve()
    for case in cases:
        scoped = "project" in case or "repeat" in case
        identity = (case.get("project"), case["id"], case.get("repeat"))
        if not case["id"] or identity in ids:
            raise ValueError("duplicate or empty case")
        ids.add(identity)
        if scoped and (not identity[0] or type(identity[2]) is not int or identity[2] < 1):
            raise ValueError("invalid project or repeat")
        discovery = scoped and case.get("kind") == "discovery"
        if not case.get("reviewer") or set(case["arms"]) != {"original", "candidate"}:
            raise ValueError("missing reviewer or arm")
        roster = None
        for arm, result in case["arms"].items():
            digest, body = _local_receipt(root, result, "receipt")
            if digest in digests:
                raise ValueError("reused receipt")
            digests.add(digest)
            row = dict(case=case["id"], arm=arm)
            if scoped:
                members = result.get("independent_by_member", {})
                if not discovery and (not isinstance(members, dict) or len(members) < 2):
                    raise ValueError("missing independent members")
                if roster is not None and set(members) != roster:
                    raise ValueError("different member rosters")
                roster = set(members)
                row.update(project=case["project"], repeat=case["repeat"])
                row.update(_observations(root, case, arm, body, seen, members))
                if discovery:
                    rows.append(row)
                    continue
            goals, conflicts = set(case["points"]), set(case["conflicts"])
            if not goals or len(goals) != len(case["points"]):
                raise ValueError("invalid rubric")
            first, rework = result["first_pass"], result["rework"]
            if type(first) is not bool or type(rework) is not int or rework < 0 or (first and rework):
                raise ValueError("invalid delivery outcome")
            found, detected, kept = result["independent"], set(result["detected"]), set(result["retained"])
            if not isinstance(found, list) or (set(found) | kept) - goals or detected - conflicts:
                raise ValueError("labels outside the task rubric")
            if scoped:
                if any(not name or not isinstance(v, list) or len(set(v)) != len(v) for name, v in members.items()):
                    raise ValueError("duplicate labels within a member")
                counts = Counter(p for labels in members.values() for p in labels)
                if Counter(found) != counts:
                    raise ValueError("member labels disagree with union")
                row["unique_by_member"] = {m: sorted(p for p in labels if counts[p] == 1)
                                           for m, labels in members.items()}
            union = set(found)
            row.update(first_pass=first, rework=rework,
                       independent_coverage=len(union) / len(goals),
                       duplicate_rate=1 - len(union) / len(found) if found else None,
                       conflict_recall=len(detected) / len(conflicts) if conflicts else None,
                       lost_after_synthesis=sorted(union - kept),
                       loss_rate=len(union - kept) / len(union) if union else None,
                       final_missing=sorted(goals - kept),
                       final_coverage_gap=len(goals - kept) / len(goals),
                       synthesis_omission=len(goals - kept) / len(goals))
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "zf-prd-v5.2.yaml")
    parser.add_argument("--reviews", type=Path, help="paired human assessments with receipt digests")
    args = parser.parse_args()
    result = evaluate(load_config(args.config.resolve()))
    if args.reviews:
        result["outcomes"] = reviewed_outcomes(args.reviews)
    print(json.dumps(result, indent=2))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
