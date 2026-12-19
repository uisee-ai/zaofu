"""Offline, arm-blind review packets and paired historical delivery scorecards."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import runpy
import secrets

from developer_skill_trials import ROOT, save, sha
from skill_margin_score import digest, encode, read, totals

HISTORY = runpy.run_path(str(ROOT / "scripts/report-developer-history.py"))
ARMS = ("original", "lean", "none")


def verify_source(case, result):
    evidence = result.get("acceptance", {})
    if not evidence.get("check"):
        if result.get("sources"):
            raise ValueError("Unexpected source without acceptance evidence")
        return
    hashes = evidence.get("source_sha256", {})
    sources = result.get("sources", {})
    if not sources or {k: digest(v) for k, v in sources.items()} != hashes:
        raise ValueError("Submitted source differs from acceptance snapshot")
    for name in hashes:
        if not name.startswith("src/zf/") or ".." in Path(name).parts or not name.endswith(".py"):
            raise ValueError("Unexpected source path")
    if case["test_sha"] != evidence["check"]["oracle_sha256"]:
        raise ValueError("Unexpected test digest")


def module_evidence(folder, case, arm, data, receipt, signature, image):
    """Keep broader regression evidence separate from the predeclared target."""
    directory = folder / "module-results"
    if not directory.exists() or not data.get("sources"):
        return None
    path = directory / f"{case['id']}.{arm}.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError("Missing module evidence")
    report = read(path)
    binding = dict(plan=signature, receipt=receipt,
                   runner=sha(Path(__file__).with_name("skill_delivery_recheck.py").read_bytes()))
    check = report["check"]
    if (report["binding"] != binding or check["image"] != image or check["revision"] != case["before"]
            or check["module"] != case["oracle"].split("::")[0] or check["oracle_sha256"] != case["test_sha"]
            or check["sources"] != data["acceptance"]["source_sha256"]):
        raise ValueError("Wrong module evidence")
    return dict(exit=check["exit"], summary=check["output"].strip().splitlines()[-1:],
                sha256=digest(encode(report)))


def verified(folder: Path, plan, signature):
    if digest(encode(plan)) != signature:
        raise ValueError("Plan mismatch")
    client = read(folder / "client.json")
    if (client["plan"] != signature or
            (plan["image"].startswith("sha256:") and client["image"] != plan["image"])):
        raise ValueError("Wrong client enrollment")
    files = {p.name for p in (folder / "calls").glob("*.json")}
    expected = {f"{key}.{arm}.json" for key in plan["cases"] for arm in ARMS}
    jobs = {(j["case"], j["arm"]) for j in plan["jobs"]}
    if files != expected or len(plan["jobs"]) != len(files) or len(jobs) != len(files):
        raise ValueError("Incomplete or unexpected trials")
    traces = set()
    for job in plan["jobs"]:
        case = plan["cases"][job["case"]]
        path = folder / "calls" / (job["case"] + "." + job["arm"] + ".json")
        if path.is_symlink():
            raise ValueError("Linked receipt")
        envelope = read(path)
        row = envelope["record"]
        if row["job"] != job or row["client"] != client or digest(encode(row)) != envelope["sha256"]:
            raise ValueError("Wrong job, client or receipt digest")
        data = row["result"]
        obs = data.get("provider", {})
        valid = bool(obs.get("completed") and obs.get("exit") == 0 and obs.get("answer", "").strip()
                     and not obs.get("timed_out") and not obs.get("errors"))
        if valid:
            trace = obs.get("trace_sha")
            if not trace or trace in traces:
                raise ValueError("Missing or duplicate provider trace")
            traces.add(trace)
            if "oracle" in case:
                verify_source(case, data)
        yield case, job["arm"], dict(data, valid=valid), envelope["sha256"]


def packet(folder, signature, records):
    mapping = folder / "mapping.json"
    hashes = {f"{c['id']}.{a}": h for c, a, _, h in records}
    if mapping.exists():
        binding = read(mapping)
        if binding["plan"] != signature or binding["hashes"] != hashes:
            raise ValueError("Changed evidence after review")
        ids = binding["ids"]
    else:
        ids = {f"{c['id']}.{a}": secrets.token_hex(8) for c, a, row, _ in records
               if row["valid"] and "rubric" in c}
        save(mapping, dict(plan=signature, hashes=hashes, ids=ids))
    blinded = {ids[f"{c['id']}.{a}"]: dict(task=c["task"], rubric=c["rubric"], id=c["id"],
                                           answer=row["provider"]["answer"])
               for c, a, row, _ in records if row["valid"] and "rubric" in c}
    if len(blinded) != len(ids) or len(set(ids.values())) != len(ids):
        raise ValueError("Inconsistent blind ids")
    return ids, dict(items=dict(sorted(blinded.items())), packet_sha=digest(encode(blinded)))


def summarize(rows):
    excluded = {r["id"] for r in rows if r["passed"] is None}
    groups = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        pairs = [r for r in group if r["id"] not in excluded]
        counts = Counter(r["passed"] for r in group)
        groups[arm] = dict(passed=counts[True], failed=counts[False], unknown=counts[None],
                           matched_passed=sum(r["passed"] for r in pairs), matched_usage=totals(pairs),
                           matched_commands=sum(r["commands"] for r in pairs), all_usage=totals(group))
    lookup = {(r["id"], r["arm"]): r["passed"] for r in rows}
    complete = sorted({r["id"] for r in rows} - excluded)
    changes = {}
    for arm in ARMS[1:]:
        changes[arm] = dict(gains=[k for k in complete if lookup[k, arm] and not lookup[k, "original"]],
                            losses=[k for k in complete if not lookup[k, arm] and lookup[k, "original"]])
    return dict(arms=groups, complete=complete, excluded=sorted(excluded), vs_original=changes)


def report(folder, plan, signature, action, grade_path):
    records = list(verified(folder, plan, signature))
    mapping, review = packet(folder, signature, records)
    if action == "review":
        return review
    if review["items"] and not grade_path:
        raise ValueError("Supply the grades and packet_sha from review")
    grades = read(grade_path) if grade_path else review
    if grades["packet_sha"] != review["packet_sha"] or grades["items"].keys() != review["items"].keys():
        raise ValueError("Missing or unrelated review decisions")
    rows = []
    image = read(folder / "client.json")["image"]
    for case, arm, data, receipt in records:
        key = case["id"]
        grade = grades["items"].get(mapping.get(f"{key}.{arm}"))
        if data.get("gate_error") or data.get("failure"):
            passed, reason = None, data.get("gate_error") or data["failure"]
        else:
            passed, reason = HISTORY["adjudicate"](case, data, grade)
        obs = data.get("provider", {})
        rows.append(dict(id=key, arm=arm, passed=passed, reason=reason, receipt=receipt,
                         module=module_evidence(folder, case, arm, data, receipt, signature, image),
                         seconds=obs.get("seconds"), usage=obs.get("usage") or {},
                         commands=len(obs.get("steps", [])), transfer=case["transfer"]))
    groups = {key: summarize([r for r in rows if r["id"].startswith(key + "-")])
              for key in ("feature", "bug", "review")}
    groups["implementation"] = summarize([r for r in rows if not r["id"].startswith("review-")])
    groups["transfer"] = summarize([r for r in rows if r["transfer"]])
    return dict(plan=signature, grades=sha(grade_path.read_bytes()) if grade_path else None,
                overall=summarize(rows), groups=groups,
                rows=sorted(rows, key=lambda r: (r["id"], r["arm"])))
