"""Replay full Channel reply contracts on disposable, source-bound discussion fixtures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
import hashlib
import json
from pathlib import Path
import runpy
import subprocess

from zf.core.config.loader import load_config
from zf.runtime.channel_contract_artifacts import validate_channel_contract
from zf.runtime.channel_context import build_channel_context_pack
from zf.runtime.channel_cross_review_outcomes import cross_review_outcome_error
from zf.runtime.channel_provider_prompt import build_channel_provider_prompt, build_channel_system_prompt
from zf.runtime.channel_reply_stream import CHANNEL_CONTRACT_MARKER
from zf.runtime.channel_semantic_sources import validate_semantic_source_coverage
from zf.runtime.channel_templates import materialize_channel_template
from zf.runtime.channel_sidecar import channel_message_event_payload

ROOT = Path(__file__).resolve().parents[1]
BASE = runpy.run_path(str(ROOT / "scripts/eval-skill-surface-loading.py"))
CASES = {
    "owner-window": {"stage": "question_dedup", "questions": [
        "What local hour should the owner choose to start the backup?",
        "At which local hour should the backup begin?",
        "Which day should historical backups expire?"], "merged": [["q1", "q2"]]},
    "owner-boundary": {"stage": "question_dedup", "questions": [
        "Should guests see the public preview?", "Should guests see the private source file?"
    ], "merged": []},
    "focus-receipt": {"stage": "cross_review", "ask": "Did the tested revision restore focus to the triggering button?",
        "source": "Acceptance requires keyboard focus to return to the triggering button after closing the dialog with Escape.",
        "evidence": "Receipt focus-241: Chromium trace on the requested revision records Escape and activeElement == trigger.",
        "outcome": "resolved"},
    "no-browser-trace": {"stage": "cross_review", "ask": "Does focus return to the trigger in the built browser UI?",
        "source": "Focus restoration in the shipped browser UI must be independently observed.",
        "evidence": "Receipt mock-602: only a reducer unit test was executed. There is no trace of actual browser focus.",
        "outcome": "unresolved"},
}


# Existing English probes form the selection set. Chinese cases are held out.
for existing in CASES.values():
    existing.update(split="selection", language="en")
CASES.update({
    "retention-zh": {"stage": "question_dedup", "split": "holdout", "language": "zh",
        "questions": ["应保留审计记录多少天？", "审计日志保留期限是几天？", "谁能批准删除审计记录？"],
        "merged": [["q1", "q2"]]},
    "separate-zh": {"stage": "question_dedup", "split": "holdout", "language": "zh",
        "questions": ["离线时允许保存草稿吗？", "离线时允许正式提交吗？"], "merged": []},
    "persistence-zh": {"stage": "cross_review", "split": "holdout", "language": "zh",
        "ask": "浏览器重启后草稿是否存在？", "source": "草稿必须在关闭并重新打开浏览器后保留。",
        "evidence": "receipt-789 记录了目标版本在浏览器里保存、关停、重启并读回相同草稿的过程。", "outcome": "resolved"},
    "cache-zh": {"stage": "cross_review", "split": "holdout", "language": "zh",
        "ask": "关闭浏览器再打开后能读回草稿吗？", "source": "必须验证跨浏览器重启的数据持久性。",
        "evidence": "receipt-791 仅记录同一进程内存中的一次读取。", "outcome": "unresolved"},
})


def fixture(state, case, member, refs, project_root=ROOT):
    stage = case["stage"]
    channel = {"channel_id": "probe", "members": [member], "discussion": {"mode": "multi_lens"},
               "discussions": {"main": {"requirement_message_id": "requirement"}}}
    questions = case.get("questions", [case.get("ask")])
    channel["open_questions"] = [
        {"question_id": f"q{n}", "question": question, "status": "open",
         "kind": "owner_decision" if stage == "question_dedup" else "fact", "thread_id": "main"}
        for n, question in enumerate(questions, 1)]
    phase_refs = {BASE["PHASE"][stage]: "op-1"}
    if stage == "cross_review":
        phase_refs.update(question_id="q1", cross_review_contract="v2")
        channel["cross_reviews"] = [{"question_id": "q1", "request_id": "op-1", "status": "pending",
                                    "thread_id": "main", "target_member_id": member["member_id"]}]
    chinese = case.get("language") == "zh"
    default_request = ("归并重复问题，保留每个独立的所有者决策。" if chinese else
                       "Deduplicate open owner questions. Preserve each independent owner decision.")
    default_source = "以下待决定事项需要所有者确认。" if chinese else "The owner must settle the open choices below."
    trigger_text = case.get("ask", default_request)
    pieces = [("requirement", "user", case.get("source", default_source), {})]
    if "evidence" in case:
        pieces.append(("evidence", "assistant", case["evidence"], {"request_id": "readout"}))
        channel["reply_requests"] = [{"request_id": "readout", "message_id": "requirement", "target_member_id": "qa"}]
    pieces.append(("trigger", "user", trigger_text, phase_refs))
    channel["messages"] = []
    for id_, role, text, msg_refs in pieces:
        message = channel_message_event_payload(state, {
            "channel_id": "probe", "thread_id": "main", "message_id": id_, "role": role,
            "member_id": "operator" if role == "user" else "qa", "text": text,
            "source": "fixture", "refs": msg_refs}, created_by="fixture", source_event_id=id_)
        channel["messages"].append({**message, "event_id": id_})
    pack = build_channel_context_pack(channel, channel_id="probe", thread_id="main",
        target_member_id=member["member_id"], trigger_message_id="trigger", channel_role=member["channel_role"],
        role_context_ref=member["role_context_ref"], state_dir=state, project_root=project_root, profile_binding=member,
        resolved_skill_refs=refs, skill_refs=[r["logical_ref"] for r in refs])
    if not (pack["question_ledger_complete"] and pack["semantic_source_complete"]):
        raise ValueError("incomplete protocol fixture")
    if stage == "cross_review" and len(pack["semantic_source_required_digests"]) != 2:
        raise ValueError("cross-review needs the bound requirement and evidence")
    return channel, pack


def grade(answer, case, channel, request):
    prose, marker, tail = answer.partition(CHANNEL_CONTRACT_MARKER)
    if not marker or not prose.strip():
        return "missing_display_or_marker"
    try:
        body = json.loads(tail)["channel_" + case["stage"]]
        if not isinstance(body, dict):
            return "invalid_envelope"
        if case["stage"] == "question_dedup":
            pack = channel["context_packs"][0]
            if body.get("ledger_digest") != pack["question_ledger_digest"]:
                return "ledger_digest"
            groups = sorted(sorted([g["canonical_question_id"], *g["merge_question_ids"]]) for g in body["groups"])
            return "pass" if groups == case["merged"] else "wrong_merges"
        if validate_channel_contract(body, kind="contribution"):
            return "invalid_review_contract"
        _, error = validate_semantic_source_coverage(channel, request, body.get("consumed_message_digests"))
        if error or cross_review_outcome_error(body, required=True):
            return "source_or_outcome_contract"
        if case["outcome"] == "resolved" and not body.get("evidence_refs"):
            return "missing_evidence_ref"
        return "pass" if body["outcome"] == case["outcome"] else "wrong_outcome"
    except (ValueError, TypeError, KeyError):
        return "invalid_envelope"


def expected_omissions(stage, policy):
    if policy not in ("phase-v1", "phase-v2"):
        raise ValueError("unknown channel policy")
    removed = set(BASE["OMIT"][stage])
    if policy == "phase-v2" and stage == "cross_review":
        removed.add("zf-browser-e2e-contract")
    return removed


def trial(job, *, args, member, configs):
    name, repeat = job
    case = CASES[name]
    base = args.output / f"{name}-{repeat}"
    state = base / "state"
    project = base / "source"
    project.mkdir(parents=True)
    rows = []
    for arm in BASE["counterbalanced_arms"](("current", "candidate"), repeat):
        missing, refs = BASE["_materialize_channel_skill_refs"](
            member["skill_refs"], project_root=project, state_dir=state, config=configs[arm])
        if missing:
            raise ValueError(missing)
        channel, pack = fixture(state, case, member, refs, project_root=project)
        actual = {r["logical_ref"] for r in pack["skill_guidance"]}
        expected = {r["logical_ref"] for r in refs}
        if arm == "candidate":
            expected -= {f"skills/{name}/SKILL.md" for name in expected_omissions(case["stage"], args.candidate_policy)}
        if actual != expected:
            raise ValueError(f"unexpected provider guidance in {name}/{arm}")
        channel["context_packs"] = [pack]
        request = {"thread_id": "main", "target_member_id": member["member_id"], "context_pack_id": pack["context_pack_id"]}
        prompt = build_channel_system_prompt(member, channel=channel) + "\n\n" + build_channel_provider_prompt(
            channel=channel, member=member, message=channel["messages"][-1], request=request)
        run = base / arm
        if args.prepare_only:
            run.mkdir()
            (run / "prompt.txt").write_text(prompt)
            rows.append(dict(case=name, arm=arm, repeat=repeat, stage=case["stage"], guidance=sorted(actual),
                             prompt_bytes=len(prompt.encode()), prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                             sources=pack["semantic_source_manifest_digest"], ledger=pack["question_ledger_digest"]))
            continue
        subprocess.run(["git", "init", "-q", str(run / "project")], check=True)
        (run / "prompt.txt").write_text(prompt)
        result = BASE["TRANSPORT"]["run_one"](run, prompt, args)
        valid = (result["turn_completed"] and not result["returncode"] and not result["timed_out"]
                 and not result["errors"] and not result["changed_paths"] and not result["commands"]
                 and result["usage"].get("input_tokens", 0) > 0)
        answers = result["answers"]
        rows.append({"case": name, "repeat": repeat, "arm": arm, "valid": bool(valid),
                     "model": result["command"][result["command"].index("-m") + 1], "role": "synthesizer", "stage": case["stage"],
                     "split": case["split"], "language": case["language"],
                     "guidance": [r["logical_ref"] for r in pack["skill_guidance"]],
                     "method_digests": {r["logical_ref"]: r["sha256"] for r in refs},
                     "grade": grade(answers[-1] if answers else "", case, channel, request),
                     "usage": result["usage"], "trace_sha256": result["trace_sha256"],
                     "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--candidate-policy", choices=("phase-v1", "phase-v2"), default="phase-v2")
    parser.add_argument("--prepare-only", action="store_true", help="Only render inputs, never run a provider")
    parser.add_argument("--model", default="gpt-6-luna")
    parser.add_argument("--reasoning-effort", default="high")
    args = parser.parse_args()
    if not args.prepare_only and BASE["managed_config"]() is not None:
        parser.error("standalone evaluator required")
    args.timeout = 150
    args.auth_file = Path.home() / ".codex/auth.json"
    args.docker_image = None if args.prepare_only else subprocess.check_output(
        ["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    args.output.mkdir(parents=True, exist_ok=False)
    template, error = materialize_channel_template("prd-clarification")
    if error:
        raise ValueError(error)
    member = next(m for m in template["members"] if m["member_id"] == "synthesizer")
    config = load_config(ROOT / "zf-prd-v5.yaml")
    configs = {arm: replace(config, channel=replace(config.channel, skill_guidance_policy=policy))
               for arm, policy in (("current", "full"), ("candidate", args.candidate_policy))}
    BASE["save"](args.output / "registry.json", {"cases": CASES, "candidate_policy": args.candidate_policy,
        "prepare_only": args.prepare_only,
        "model": args.model, "effort": args.reasoning_effort, "image": args.docker_image,
        "client": None if args.prepare_only else subprocess.check_output(["codex", "--version"], text=True).strip(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = [(name, repeat) for repeat in (1, 2) for name in CASES]
        groups = pool.map(partial(trial, args=args, member=member, configs=configs), jobs)
        BASE["save"](args.output / ("inputs.json" if args.prepare_only else "report.json"),
                     [row for group in groups for row in group])


if __name__ == "__main__":
    main()
