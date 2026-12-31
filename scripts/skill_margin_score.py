"""Replay paired skill decisions, preserving missing observations and per-case reversals."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
from pathlib import Path
import runpy
from statistics import median

from developer_skill_trials import ROOT

BASE = runpy.run_path(str(ROOT / "scripts/eval-skill-ablation.py"))
read, digest, encode = (BASE[k] for k in ("read", "digest", "encode"))
ARMS = ("bare", "full")


def decode(job, result, native):
    tools = set(result.get("other_tools", []))
    if native and result.get("steps"):
        tools.discard("tool_call:exec")
    if (not result.get("completed") or result.get("exit") != 0 or result.get("timed_out")
            or result.get("errors") or tools or (result.get("steps") and not native)):
        return {}, "timeout" if result.get("timed_out") else result.get("failure", "transport_or_tool")
    try:
        answers = json.loads(result["answer"], object_pairs_hook=BASE["unique"])
    except (KeyError, TypeError, ValueError):
        return {}, "invalid_json"
    if (not isinstance(answers, dict) or answers.keys() != job["key"].keys()
            or any(not isinstance(a, str) or not a.strip() for a in answers.values())):
        return {}, "invalid_schema"
    return answers, None


def verified(folder, plan, signature):
    if digest(encode(plan)) != signature:
        raise ValueError("Plan digest mismatch")
    client = read(folder / "client.json")
    paths = list((folder / "calls").glob("*.json"))
    if client["plan"] != signature or any(p.is_symlink() for p in paths) or {p.stem for p in paths} != set(plan["jobs"]):
        raise ValueError("Missing, linked or extra receipt")
    traces = set()
    native = plan["scope"] == "discovery"
    for code, job in plan["jobs"].items():
        envelope = read(folder / "calls" / (code + ".json"))
        row = envelope["record"]
        expected = dict(code=code, cli=client["cli"], prompt_sha=job["prompt_sha"], plan=signature)
        if any(row[k] != v for k, v in expected.items()) or digest(encode(row)) != envelope["sha256"]:
            raise ValueError("Receipt does not match the enrolled job")
        result = row["result"]
        if result.get("completed"):
            trace = result.get("trace_sha")
            if not trace or trace in traces:
                raise ValueError("Missing or duplicate trace")
            traces.add(trace)
            visible = set(plan["methods"]) if native else set()
            if native and job["arm"] == "bare":
                visible.remove(job["topic"])
            if result["visible"] != sorted(visible):
                raise ValueError("Unexpected catalog treatment")
        answers, failure = decode(job, result, native)
        yield job, result, answers, failure


def totals(rows):
    usage = [row.get("usage", {}) for row in rows]
    result = {}
    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
        values = [r.get(key) for r in usage]
        result[key] = sum(values) if values and all(type(v) is int and v >= 0 for v in values) else None
    total, cached = result["input_tokens"], result["cached_input_tokens"]
    result["uncached_input_tokens"] = total - cached if total is not None and cached is not None and cached <= total else None
    times = [r.get("seconds") for r in rows]
    result["median_seconds"] = median(times) if times and None not in times else None
    return dict(result, calls=len(rows), cost_usd=None)


def pairs(rows):
    result = dict(total=len(rows), bare=0, full=0, gains=0, losses=0, unknown=0, both_missed=0)
    result.update(bare_abstained=0, full_abstained=0, abstention_resolved=0, wrong_corrected=0)
    for row in rows:
        verdicts = [row[a]["pass"] for a in ARMS]
        if None in verdicts:
            result["unknown"] += 1
            continue
        for a in ARMS:
            result[a] += int(row[a]["pass"] is True)
            result[a + "_abstained"] += int(row[a]["answer"] == "unknown")
        if verdicts == [False, True]:
            result["gains"] += 1
            result["abstention_resolved" if row["bare"]["answer"] == "unknown" else "wrong_corrected"] += 1
        elif verdicts == [True, False]:
            result["losses"] += 1
        elif verdicts == [False, False]:
            result["both_missed"] += 1
    return result


def summary(rows):
    return dict(
        decisions=pairs([r for r in rows if r["split"] in {"apply", "boundary"}]),
        unrelated=pairs([r for r in rows if r["split"] == "unrelated"]),
        contract=pairs([r for r in rows if r["split"] == "contract"]),
        legacy_yes_no=pairs([r for r in rows if r["split"] == "legacy_yes_no"]),
        legacy_short=pairs([r for r in rows if r["split"] == "legacy_short"]),
        by_language={lang: pairs([r for r in rows if r["lang"] == lang]) for lang in ("zh", "en")},
    )


def score(folder: Path, plan: dict, signature: str) -> dict:
    calls, pairs_by_key, failures = defaultdict(dict), {}, []
    wrapper_answers = {}
    for job, result, answers, failure in verified(folder, plan, signature):
        topic, repeat, arm = job["topic"], job["repeat"], job["arm"]
        calls[topic, repeat][arm] = (result, failure)
        if failure:
            failures.append(dict(topic=topic, repeat=repeat, arm=arm, error=failure))
            # Earlier CLI traces recorded the outer tool_call type but omitted the tool name.
            # Keep those calls unknown in the primary score. Report a separate sensitivity check.
            if (plan["scope"] == "discovery" and result.get("steps")
                    and result.get("other_tools") == ["tool_call"]):
                alt, err = decode(job, dict(result, other_tools=["tool_call:exec"]), True)
                if not err:
                    wrapper_answers[topic, repeat, arm] = alt
        for key, entry in job["key"].items():
            answer = answers.get(key)
            row = pairs_by_key.setdefault((topic, repeat, entry["case"]), dict(topic=topic, repeat=repeat, **entry))
            if arm in row:
                raise ValueError("Duplicated paired observation")
            row[arm] = {"answer": answer, "pass": None if failure else answer == entry["target"],
                        "read": topic in result.get("witnessed_headers", [])}
            if (topic, repeat, arm) in wrapper_answers:
                row[arm]["if_exec"] = wrapper_answers[topic, repeat, arm][key]
    rows = list(pairs_by_key.values())
    if any(a not in r for r in rows for a in ARMS):
        raise ValueError("Unpaired results")
    info = {}
    for topic, methods in plan["methods"].items():
        subset = [r for r in rows if r["topic"] == topic]
        seen = [v for (t, _), v in calls.items() if topic == t]
        matched = [v for v in seen if all(v[a][1] is None for a in ARMS)]
        info[topic] = dict(**summary(subset), **plan["notes"][topic],
                           bytes_added=len(methods["full"].encode()) - len(methods["bare"].encode()),
                           matched_usage={a: totals([v[a][0] for v in matched]) for a in ARMS},
                           reads={a: Counter(n for v in seen for n in v[a][0].get("witnessed_headers", [])) for a in ARMS})
    alternative = []
    if wrapper_answers:
        for row in rows:
            copy = row.copy()
            for arm in ARMS:
                if "if_exec" in row[arm]:
                    answer = row[arm]["if_exec"]
                    copy[arm] = {"answer": answer, "pass": answer == row["target"]}
            alternative.append(copy)
    return dict(scope=plan["scope"], best_choice=plan.get("best_choice", False),
                if_untyped_wrappers_are_exec=summary(alternative) if alternative else None,
                base=plan["base"], plan=signature, model=plan["model"], effort=plan["effort"],
                client=read(folder / "client.json")["cli"], repeats=plan["repeats"], failures=failures, topics=info,
                usage={a: totals([v[a][0] for v in calls.values()]) for a in ARMS},
                matched_usage={a: totals([v[a][0] for v in calls.values() if all(v[b][1] is None for b in ARMS)])
                               for a in ARMS}, **summary(rows), observations=rows)
