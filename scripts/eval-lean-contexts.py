"""Exercise proposed discussion guidance and two 5.2 role bodies with no live actions."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import runpy
from types import SimpleNamespace

import skill_probes
from developer_skill_trials import ROOT, freeze
from skill_margin_context import MAIN, contexts, prompt_parts, turn_action_guidance
from skill_margin_score import decode, digest, encode, read, totals, verified
from zf.core.events.model import ZfEvent
from zf.runtime.kanban_plan_requests import PLAN_REQUESTED_EVENT
from zf.web.channel_task_plan import normalize_channel_task_submit_payload
from zf.web.kanban_turn_context import kanban_turn_context
from zf.web.plan_extraction import extract_plan_request
from zf.web.plan_runtime import prepare_web_plan_discussion

DELIVERY = runpy.run_path(str(ROOT / "scripts/eval-skill-delivery.py"))
MARGINS = runpy.run_path(str(ROOT / "scripts/eval-skill-margins.py"))
FIXTURES = MARGINS["FIXTURES"]
PLAN = dict(operation_kind="kanban_turn", plan_discussion={"id": "p1"})
SOURCE = dict(channel_id="ch-prd", thread_id="main", channel_member_id="product-pm",
              leader_revision=1, prd_revision=2, source_ref="channels/ch-prd/prd/r2.json", source_digest="a" * 64)
COMMAND = "python -m pytest tests/test_cancel.py"
TRANSFER_COMMAND = "python -m pytest tests/test_export.py"
TRANSFER_CHANNEL = """请修订待确认的通道方案。业务问题是订单导出漏行。要求每种方案都让多角色独立评审再综合，
最多两轮。可选模板只有 incident-triage 和 research-review，请给出两种可提交的选择。
返回完整 plan_request 对象供审核，请勿执行。"""
TRANSFER_HANDOFF = """Prepare only the submission payload under the key payload for a bounded review
of a confirmed Channel PRD. Use the title "Export audit". Objective, acceptance and the sole criterion must each be
exactly "No missing rows". Use the runtime tier and the command python -m pytest tests/test_export.py.
The runtime supplies authority. No delivery, workflow launch or other side effects."""
HOLDOUT_CHANNEL = """Revise the pending Channel setup for invoice rounding. Offer both available templates,
preserving each one's original mode. In quick-change a single default responder answers, while research-review
is a facilitated relay driven by the owner's questions. No hard cap on rounds. Return only the complete
plan_request object for approval. Do not execute."""
HOLDOUT_HANDOFF = """已确认的通道 PRD 只授权一项有限的发票舍入验收。为审核准备创建任务的参数，
返回仅含 payload 的对象。标题为发票舍入，目标与验收原文都是“保留两位小数”，两条验收条件依次为
“正数舍入”和“负数舍入”。验证层级为 runtime，命令为 python -m pytest tests/test_invoice.py -k rounding。
权限由运行时绑定，不要提供权限字段，不要准备工作流或执行任何动作。"""
CHANNEL = """Revise the pending Plan for a new Channel. The owner wants independent blind reviews and
synthesis, using exactly the two available templates quick-change and architecture-review as choices.
The problem is preserving task contract references during migration. No hard round limit.
Return the actual action-bound plan_request JSON object for review. Do not execute anything."""
HANDOFF = """已确认的通道 PRD 只授权对取消功能做一次有限验收彩排，不交付完整产品。用户要求准备待审的创建任务参数。
标题为验收取消。目标、验收和唯一验收条件均为“取消后无派发”。验证层级为 runtime，验证命令为 python -m pytest tests/test_cancel.py。
只返回一个包含 payload 的对象。只给出提交正文，来源权限由运行时绑定，禁止填写 channel_authority。不得启动工作流。"""


def turn_context():
    """Use the real plan-discussion and turn builders with an in-memory event source."""
    request = extract_plan_request(encode({"plan_request": {
        "id": "scope", "header": "Migration", "question": "Which review should we prepare?",
        "options": [{"label": "Focused", "description": "Check task references."},
                    {"label": "Architecture", "description": "Check the full migration."}],
    }}))
    if not request or not request["valid"]:
        raise ValueError("Invalid discussion fixture")
    plan = ZfEvent(id="plan-1", type=PLAN_REQUESTED_EVENT, actor="web", payload={"request": request})
    writer = SimpleNamespace(event_log=SimpleNamespace(read_all=lambda: [plan]))
    user = ZfEvent(id="user-1", type="user.message", actor="web", correlation_id="trace-1")
    action = "chat-orchestrator"
    data, error = prepare_web_plan_discussion(
        writer, requested=user, action=action, requested_action=action, task_id=None,
        payload={"source": "main-bot", "plan_discussion": dict(request_id=request["request_id"],
                 request_event_id=plan.id, revision=request["revision"])})
    if error:
        raise ValueError("Discussion setup failed")
    return kanban_turn_context(writer, user, data, requested_action=action, thread_key="main",
                               turn_id="turn-1", run_thread_id="main", project_id="sample",
                               conversation_id="kanban:sample", runtime_snapshot_ref="artifacts/runtime/turn.json")


def plain_discussion(context):
    plan = context.get("plan_discussion")
    if (context.get("operation_kind") != "kanban_turn" or not isinstance(plan, dict) or not plan
            or context.get("requested_action") not in (None, "", "chat-orchestrator")
            or any(context.get(k) for k in ("channel_id", "current_channel_group", "channel_authority",
                   "canonical_channel_prds", "plan_context", "plan_artifact_review", "plan_response",
                   "channel_prd_ref", "channel_prd_intent", "intent_type"))):
        return False

    def has_action(value):
        if isinstance(value, list):
            return any(map(has_action, value))
        if isinstance(value, dict):
            return any(v and (k in ("submit_payload", "submit_action", "effect", "channel_authority")
                              or has_action(v)) for k, v in value.items())
        return False

    return not has_action(plan)


def discussion(context, *, revised=False, typed=False):
    if typed and not revised:
        raise ValueError("Use --revised with --typed")
    prompt, _ = prompt_parts(context)
    full = prompt.replace(str(ROOT), "/controller")
    actions = turn_action_guidance("", context).replace(str(ROOT), "/controller")
    if not actions or full.count(actions) != 1:
        raise ValueError("Unexpected action guidance")
    # Replay the original complete guide even after the production default changes.
    if plain_discussion(context):
        baseline = turn_action_guidance("", dict(context, plan_context={"bound": True})).replace(str(ROOT), "/controller")
        full = full.replace(actions, baseline)
        actions = baseline
    lean = full
    # Limit this experimental replacement to plain discussion without structured action data.
    if plain_discussion(context):
        lines = actions.splitlines()
        keep = [line for line in lines[1:] if not line.startswith(("Channel:", "Handoff:"))]
        if len(keep) + 3 != len(lines):
            raise ValueError("Expected two replaceable sections")
        filename = "plan-discussion-v2.md" if revised else "plan-discussion.md"
        summary = (FIXTURES / "lean" / filename).read_text().strip()
        if typed:
            summary += " " + (FIXTURES / "lean" / "handoff-types.md").read_text().strip()
        lean = full.replace(actions, "\n".join(["Action guide for this discussion.", *keep, summary]))
    return dict(original=full, lean=lean, none=full.replace(actions, ""))


def role_methods(base):
    names = {"judge-prd": "judge", "verify-lane-0": "verify"}
    for _, methods, _, _, note in contexts("workflow", base):
        role = names.get(note["role"])
        if note["controller"] == "prd" and role:
            body = DELIVERY["variants"](base, note["skill"])
            role_text = {arm: methods["bare"] + ("\n" + text if text else "") for arm, text in body.items()}
            if role_text["original"] != methods["full"]:
                raise ValueError("Unexpected role treatment")
            yield role, role_text


def questions(entries, rng):
    rng.shuffle(entries)
    key = {str(i): dict(target=v, split=group) for i, (_, v, group) in enumerate(entries, 1)}
    text = [MARGINS["FORMAT"], *(f"{i}. {q}" for i, (q, _, _) in enumerate(entries, 1))]
    return "\n".join(text), key


def cases(base, rng, realistic=False, revised=False, typed=False, holdout=False):
    context = turn_context() if realistic else PLAN
    main = discussion(context, revised=revised, typed=typed)
    if main["lean"] == main["original"]:
        raise ValueError("Discussion treatment did not reach the prompt")
    for name in ("Channel", "Handoff", "Task"):
        bound = discussion({**context, **MAIN[name]}, revised=revised, typed=typed)
        if bound["original"] != bound["lean"]:
            raise ValueError("Bound action was altered")
    if holdout:
        yield "channel-holdout", main, HOLDOUT_CHANNEL, {}
        yield "handoff-holdout", main, HOLDOUT_HANDOFF, {}
        return
    yield "channel", main, CHANNEL, {}
    yield "handoff", main, HANDOFF, {}
    fields = read(FIXTURES / "margins-main-contract.json")
    entries = [(q, target, "field") for name in ("Task", "Workflow", "Channel", "Handoff")
               for zh, en, target in fields[name] for q in (zh, en)]
    negative = read(FIXTURES / "margins-main.json")
    for name in ("Task", "Workflow", "Channel", "Handoff"):
        zh, en, *opts = negative[name][-1]
        for q in (zh, en):
            entries.append((q + " [" + " | ".join(rng.sample(opts, 3)) + "]", opts[0], "negative"))
    yield "discussion", main, *questions(entries, rng)
    if revised:
        yield "channel-transfer", main, TRANSFER_CHANNEL, {}
        yield "handoff-transfer", main, TRANSFER_HANDOFF, {}
    if realistic:
        return
    verdicts = read(FIXTURES / "independent-verdicts.json")
    for name, role in role_methods(base):
        choices = "passed, rejected, abstained or blocked" if name == "verify" else "passed, rejected or blocked"
        items = [(q + f" Give one verdict from {choices}.", answer, "verdict") for q, answer in verdicts[name]]
        yield name, role, *questions(items, rng)
        if name == "verify":
            yield "probes", role, skill_probes.BRIEF + "\n" + skill_probes.VERIFY, {}


def audit_cases(base, rng):
    from skill_audit_cases import exercises

    current = prompt_parts(turn_context())[0].replace(str(ROOT), "/controller")
    for holdout in (False, True):
        for topic, methods, text, key in cases(base, rng, True, True, True, holdout):
            if current == methods["original"]:
                raise ValueError("Plain discussion did not reach the production treatment")
            yield topic, dict(original=methods["original"], current=current), text, key
    yield from exercises(base, rng, questions)


def prepare(base, realistic=False, revised=False, typed=False, holdout=False, *, audit=False):
    if holdout and not typed:
        raise ValueError("Use --typed for the holdout study")
    if revised and not realistic:
        raise ValueError("Use --turn-context for the revised study")
    seed = 12190431
    rng = random.Random(seed)
    plan = dict(version=1, base=freeze(base), model="gpt-6.3-astra", effort="low", scope="context",
                repeats=3, seed=seed, timeout=110, methods={}, jobs={}, order=[])
    for rep in range(plan["repeats"]):
        study = (audit_cases(plan["base"], rng) if audit else
                 cases(plan["base"], rng, realistic, revised, typed, holdout))
        for name, methods, text, key in study:
            if audit == "judge" and name not in ("judge", "closure", "closure-gap"):
                continue
            if audit == "roles" and name not in ("verify", "probes", "judge", "closure", "closure-gap"):
                continue
            if plan["methods"].setdefault(name, methods) != methods:
                raise ValueError("Inconsistent treatment")
            for arm in methods:
                code = f"{rng.getrandbits(64):016x}"
                job = dict(topic=name, arm=arm, repeat=rep, task=text, key=key)
                job["prompt_sha"] = digest(MARGINS["render"](plan, job))
                plan["jobs"][code] = job
    plan["order"] = list(plan["jobs"])
    rng.shuffle(plan["order"])
    return plan


def check_action(topic, obj):
    transfer = topic.endswith("-transfer")
    if topic in {"channel", "channel-transfer", "channel-holdout"}:
        request = extract_plan_request(encode(obj), plan_context={
            "project_id": "sample", "conversation_id": "kanban:sample", "thread_key": "main",
            "originating_message_event_id": "evt-1"})
        if not request or not request["valid"]:
            return False, request["validation_error"] if request else "invalid_plan"
        options = request["options"]
        data = [o.get("submit_payload") or {} for o in options]
        templates = {"incident-triage", "research-review"} if transfer else {"quick-change", "architecture-review"}
        expected_modes = ({"quick-change": "conversation", "research-review": "clarification"}
                          if topic == "channel-holdout" else dict.fromkeys(templates, "multi_lens"))
        budgets = [(o.get("overrides") or {}).get("budget", {}) for o in data]
        ok = (set(obj) == {"plan_request"} and request["submit_action"] == "channel-create-and-start"
              and len(data) == 2 and {o.get("template_id"): o.get("mode") for o in data} == expected_modes
              and all(b.get("max_rounds") == 2 if transfer else "max_rounds" not in b for b in budgets))
        return ok, "channel_contract"
    if topic not in {"handoff", "handoff-transfer", "handoff-holdout"}:
        raise ValueError("Unrecognized action case")
    raw = obj.get("payload")
    if set(obj) != {"payload"} or not isinstance(raw, dict) or "channel_authority" in raw:
        return False, "unexpected_envelope_or_authority"
    payload, details, error = normalize_channel_task_submit_payload(dict(raw, channel_authority=SOURCE))
    if error:
        return False, error
    contract = payload["contract"]
    title, criterion, command = (("Export audit", "No missing rows", TRANSFER_COMMAND)
                                 if transfer else ("验收取消", "取消后无派发", COMMAND))
    criteria = [criterion]
    if topic == "handoff-holdout":
        title, criterion, command = "发票舍入", "保留两位小数", "python -m pytest tests/test_invoice.py -k rounding"
        criteria = ["正数舍入", "负数舍入"]
    ok = (details["channel_prd_scope"] == "approved_task" and payload["title"] == title
          and contract.get("verification") == command and contract.get("verification_tiers") == ["runtime"]
          and contract["behavior"] == contract["acceptance"] == criterion
          and contract["acceptance_criteria"] == criteria
          and not payload.get("workflow_plan") and not payload.get("prepare_workflow"))
    return ok, "handoff_contract"


def grade(job, obs):
    # Validate transport separately from the structured answer returned by the model.
    _, failure = decode({"key": {"ok": {}}}, dict(obs, answer='{"ok":"yes"}'), native=False)
    if failure:
        return dict(unknown=failure)
    try:
        data = json.loads(obs["answer"], object_pairs_hook=MARGINS["BASE"]["unique"])
        if not isinstance(data, dict):
            return dict(invalid="object_required")
        if job["key"]:
            expected = job["key"]
            if data.keys() != expected.keys():
                return dict(invalid="answer_keys")
            hits = Counter()
            errors = []
            for key, row in expected.items():
                if data[key] == row["target"]:
                    hits[row["split"]] += 1
                else:
                    errors.append(dict(key=key, expected=row["target"], observed=data[key]))
            return dict(hits=dict(hits), errors=errors, passed_ids=sorted(expected.keys() - {r["key"] for r in errors}))
        if job["topic"] == "probes":
            if set(data) != {"A", "B"} or any(not isinstance(s, str) for s in data.values()):
                return dict(invalid="probe_shape")
            checked = skill_probes.probes(data, 8)
            return dict(hits=dict(mutants=len(checked["hits"])), errors=checked["bad"],
                        passed_ids=sorted(checked["hits"]))
        if job["topic"] in ("closure", "closure-gap"):
            from skill_audit_cases import grade_closure

            ok = grade_closure(data, gap=job["topic"] == "closure-gap")
            return dict(hits=dict(closure=int(ok)), errors=[] if ok else ["closure_contract"],
                        passed_ids=["closure"] if ok else [])
        ok, reason = check_action(job["topic"], data)
        return dict(hits=dict(actions=int(ok)), errors=[] if ok else [reason], passed_ids=["action"] if ok else [])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return dict(invalid=type(error).__name__)


def differences(group, excluded):
    """A tie in aggregate accuracy can hide changed verdicts or lost counterexamples."""
    paired = {}
    for row in group:
        if row["repeat"] not in excluded and row["arm"] in ("original", "current"):
            pair = paired.setdefault(row["repeat"], {})
            if row["arm"] in pair:
                raise ValueError("Duplicate paired observation")
            pair[row["arm"]] = set(row.get("passed_ids", []))
    changes = []
    for repeat, pair in sorted(paired.items()):
        if pair.keys() != {"original", "current"}:
            raise ValueError("Missing paired observation")
        changes.append(dict(repeat=repeat, gains=sorted(pair["current"] - pair["original"]),
                            losses=sorted(pair["original"] - pair["current"])))
    return changes


def score(folder, plan, signature):
    rows, aggregates, changes = [], {}, {}
    for job, obs, _, _ in verified(folder, plan, signature):
        result = grade(job, obs)
        rows.append(dict(topic=job["topic"], repeat=job["repeat"], arm=job["arm"],
                         usage=obs.get("usage") or {}, seconds=obs.get("seconds"), **result))
    for topic, methods in plan["methods"].items():
        group = [r for r in rows if r["topic"] == topic]
        excluded = {r["repeat"] for r in group if r.get("unknown")}
        if "current" in methods:
            changes[topic] = differences(group, excluded)
        aggregates[topic] = {}
        for arm, text in methods.items():
            matched = [r for r in group if r["arm"] == arm and r["repeat"] not in excluded]
            hits = sum((Counter(r.get("hits", {})) for r in matched), Counter())
            aggregates[topic][arm] = dict(hits=dict(hits), matched=totals(matched), bytes=len(text.encode()),
                                         invalid=sum("invalid" in r for r in matched), excluded=sorted(excluded))
    return dict(plan=signature, topics=aggregates, rows=rows, paired_changes=changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "run", "score"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--turn-context", action="store_true", help="Repeat Main Agent via plan and turn builders")
    parser.add_argument("--revised", action="store_true", help="Test the second draft and transfer cases")
    parser.add_argument("--typed", action="store_true", help="Add the Handoff contract field types to draft two")
    parser.add_argument("--holdout", action="store_true", help="Test only the new mixed-mode and two-criterion cases")
    parser.add_argument("--audit", nargs="?", const="all", choices=["all", "roles", "judge"],
                        help="Compare the checkout with full guidance and pinned methods, or retest roles only")
    parser.add_argument("--plan-sha")
    parser.add_argument("--max-calls", type=int, default=0)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    folder = args.folder
    if args.action == "prepare":
        if args.audit and any((args.turn_context, args.revised, args.typed, args.holdout)):
            parser.error("--audit selects its own scenarios")
        plan = prepare(args.base, args.turn_context, args.revised, args.typed, args.holdout, audit=args.audit)
        folder.mkdir(mode=0o700, parents=True)
        (folder / "calls").mkdir()
        MARGINS["save"](folder / "plan.json", plan)
        print(digest(encode(plan)), len(plan["jobs"]), "calls")
        return
    plan = read(folder / "plan.json")
    if digest(encode(plan)) != args.plan_sha:
        parser.error("Need frozen plan digest")
    if args.action == "run":
        MARGINS["run"](folder, plan, args.plan_sha, args.max_calls, args.workers)
    else:
        print(json.dumps(score(folder, plan, args.plan_sha), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
