"""Replay full Channel reply contracts on disposable, source-bound discussion fixtures."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import json
from pathlib import Path
import runpy
import subprocess

from zf.runtime.channel_context import build_channel_context_pack
from zf.runtime.channel_cross_review_outcomes import cross_review_outcome_error
from zf.runtime.channel_provider_prompt import build_channel_provider_prompt, build_channel_system_prompt
from zf.runtime.channel_reply_stream import CHANNEL_CONTRACT_MARKER
from zf.runtime.channel_semantic_sources import validate_semantic_source_coverage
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


def fixture(state, case, member, refs):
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
    trigger_text = case.get("ask", "Deduplicate open owner questions. Preserve each independent owner decision.")
    pieces = [("requirement", "user", case.get("source", "The owner must settle the open choices below."), {})]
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
        role_context_ref=member["role_context_ref"], state_dir=state, project_root=ROOT,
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
        _, error = validate_semantic_source_coverage(channel, request, body.get("consumed_message_digests"))
        if error or cross_review_outcome_error(body, required=True):
            return "source_or_outcome_contract"
        if case["outcome"] == "resolved" and not body.get("evidence_refs"):
            return "missing_evidence_ref"
        return "pass" if body["outcome"] == case["outcome"] else "wrong_outcome"
    except (ValueError, TypeError, KeyError):
        return "invalid_envelope"


def trial(job, *, args, member, refs):
    name, repeat = job
    case = CASES[name]
    base = args.output / f"{name}-{repeat}"
    channel, pack = fixture(base / "state", case, member, refs)
    request = {"thread_id": "main", "target_member_id": member["member_id"], "context_pack_id": pack["context_pack_id"]}
    rows = []
    for arm in BASE["counterbalanced_arms"](("current", "candidate"), repeat):
        omit = BASE["OMIT"][case["stage"]] if arm == "candidate" else set()
        channel["context_packs"] = [{**pack, "skill_guidance": [
            row for row in pack["skill_guidance"] if row["logical_ref"].split("/")[1] not in omit]}]
        prompt = build_channel_system_prompt(member, channel=channel) + "\n\n" + build_channel_provider_prompt(
            channel=channel, member=member, message=channel["messages"][-1], request=request)
        run = base / arm
        subprocess.run(["git", "init", "-q", str(run / "project")], check=True)
        (run / "prompt.txt").write_text(prompt)
        result = BASE["TRANSPORT"]["run_one"](run, prompt, args)
        valid = (result["turn_completed"] and not result["returncode"] and not result["timed_out"]
                 and not result["errors"] and not result["changed_paths"] and not result["commands"]
                 and result["usage"].get("input_tokens", 0) > 0)
        answers = result["answers"]
        rows.append({"case": name, "repeat": repeat, "arm": arm, "valid": bool(valid),
                     "grade": grade(answers[-1] if answers else "", case, channel, request),
                     "usage": result["usage"], "trace_sha256": result["trace_sha256"],
                     "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    if BASE["managed_config"]() is not None:
        parser.error("standalone evaluator required")
    args.model, args.reasoning_effort, args.timeout = "gpt-6-luna", "high", 150
    args.auth_file = Path.home() / ".codex/auth.json"
    args.docker_image = subprocess.check_output(
        ["docker", "image", "inspect", "mcp/playwright:latest", "--format", "{{.Id}}"], text=True).strip()
    args.output.mkdir(parents=True, exist_ok=False)
    member = next(m for m in BASE["CHANNEL_TEMPLATES"]["prd-clarification"]["members"] if m["member_id"] == "synthesizer")
    missing, refs = BASE["_materialize_channel_skill_refs"](
        member["skill_refs"], project_root=ROOT, state_dir=args.output / "state", config=None)
    if missing:
        raise ValueError(missing)
    BASE["save"](args.output / "registry.json", {"cases": CASES, "methods": {r["logical_ref"]: r["sha256"] for r in refs},
        "model": args.model, "effort": args.reasoning_effort, "image": args.docker_image,
        "client": subprocess.check_output(["codex", "--version"], text=True).strip(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()})
    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = [(name, repeat) for repeat in (1, 2) for name in CASES]
        groups = pool.map(partial(trial, args=args, member=member, refs=refs), jobs)
        BASE["save"](args.output / "report.json", [row for group in groups for row in group])


if __name__ == "__main__":
    main()
