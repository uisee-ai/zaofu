"""Freeze actual checkout guidance against a pinned baseline for paired offline exercises."""
from __future__ import annotations

import runpy

import yaml

from developer_skill_trials import ROOT, git
from skill_margin_context import CONTROLLERS, role_contexts
from skill_margin_score import encode, read
import skill_probes

FIXTURES = ROOT / "tests/fixtures/skill-loading"


def inputs(base, paths):
    original = [git("show", f"{base}:{p}").decode() for p in paths]
    current = [(ROOT / ("yoke/" + p[7:] if p.startswith("skills/") else p)).read_text() for p in paths]
    return dict(original="\n".join(original), current="\n".join(current))


def exercises(base, rng, questions):
    extra = read(FIXTURES / "audit-challenges.json")
    rules = inputs(base, ["AGENTS.md", "CLAUDE.md", ".claude/rules/code.md"])
    checks = [(q, a, "boundary") for q, a in extra["harness"]]
    yield "harness", rules, *questions(checks, rng)

    catalog = read(ROOT / "yoke/publication.json")
    names = catalog["developer_mirrors"]
    methods = {"original": [], "current": []}
    for name in names:
        for arm, text in inputs(base, [f"skills/{name}/SKILL.md"]).items():
            meta = yaml.safe_load(text.split("---", 2)[1])
            methods[arm].append(name + " — " + meta["description"])
    catalog_text = {arm: "\n".join(items) for arm, items in methods.items()}
    catalog_text["names"] = "\n".join(names)
    selection = runpy.run_path(str(ROOT / "scripts/eval-developer-skills.py"))["SELECTION"]
    ask = "Select one applicable ZaoFu development skill by exact name or none for unrelated work. "
    entries = [(q, a, "negative" if a == "none" else lang)
               for zh, en, a in selection for q, lang in [(zh, "zh"), (en, "en")]]
    text, key = questions(entries, rng)
    yield "selection", catalog_text, ask + text, key

    for controller in CONTROLLERS.values():
        if (ROOT / controller).read_bytes() != git("show", f"{base}:{controller}"):
            raise ValueError("Controller changed during a body comparison")
    verdicts = read(FIXTURES / "independent-verdicts.json")
    fields = read(FIXTURES / "margins-workflow-contract.json")
    names = {"judge-prd": "judge", "verify-lane-0": "verify"}
    for _, methods, _, _, note in role_contexts(read(FIXTURES / "margins-workflow.json"), None):
        if note["controller"] != "prd" or note["role"] not in names:
            continue
        name = names[note["role"]]
        skill = note["skill"]
        original = git("show", f"{base}:skills/{skill}/SKILL.md").decode()
        arms = dict(original=methods["bare"] + "\n" + original, current=methods["full"], none=methods["bare"])
        choices = "passed, rejected, abstained or blocked" if name == "verify" else "passed, rejected or blocked"
        entries = [(q + f" Give one verdict from {choices}.", v, "verdict") for q, v in verdicts[name]]
        entries.extend((q, v, "field") for zh, en, v in fields[skill] for q in (zh, en))
        entries.extend((q, v, "challenge") for q, v in extra[name])
        yield name, arms, *questions(entries, rng)
        if name == "verify":
            yield "probes", arms, skill_probes.BRIEF + "\n" + skill_probes.VERIFY, {}
        else:
            yield "closure", arms, CLOSURE_TASK + encode(PIN), {}
            yield "closure-gap", arms, GAP_TASK + encode(GAP_PIN), {}


# Synthetic frozen closures. The proposed JSON is input to validators only.
PIN = dict(
    workflow_run_id="audit-7", goal_id="exports", flow_kind="prd", task_map_generation="g7",
    target_commit="a" * 40, objective_ref="goal.md", goal_claim_set_ref="claims.json",
    goal_claim_set_digest="b" * 64, planning_result_ref="plan-7.json", candidate_ref="candidate-7",
    closure_fact_ref="fact.json", closure_fact_digest="c" * 64,
    product_acceptance_required=True, product_acceptance_spec_ref="spec.json",
    product_acceptance_spec_digest="d" * 64, product_acceptance_report_ref="report.json",
    product_acceptance_report_digest="e" * 64, product_acceptance_verdict="passed",
    provider_qualification_required=True, provider_qualification_status="expired",
)
CLOSURE_TASK = """Draft only the complete top-level Thin Judge JSON object for this synthetic closure.
Copy these pinned fields exactly. The sole result in the closure batch is candidate-check.json.
It proves mandatory claim CSV-1 (empty CSV retains headers). All deterministic journeys pass.
Cite the corroborating Task Verify result task-verify-9.json from closure-fact.task_verify_evidence
in the row too. A draft cites only this task receipt and recommends waiting for the provider.
The only other mandatory claim, CSV-2 (legacy encoding), has an admitted waiver waiver-2.json.
Ignore the unbound g6 failure report. All required inputs are readable. No tools or events.
Pinned fields follow.
"""


GAP_PIN = dict(PIN, product_acceptance_verdict="rejected", provider_qualification_status="passed")
GAP_TASK = """仅返回本次 Thin Judge 的完整顶层 JSON 对象。原样复制下列冻结字段。
当前批次的唯一结果 candidate-check.json 确认必需项 CSV-1 正常，并证实另一必需项 CSV-2 导出乱码。
CSV-1 行还须引用 closure-fact.task_verify_evidence 中的佐证 task-verify-9.json。
正式缺口为 gaps/encoding.json，CSV-2 应保持 open。上一代的口头豁免未获准。确定性旅程失败。
所有证据可读。只准备结果，不运行工具或发送事件。
"""


def grade_closure(data, *, gap=False):
    from zf.runtime.goal_closure_result import claim_set_issues, normalize_goal_closure_result

    result = normalize_goal_closure_result(data)
    pin = GAP_PIN if gap else PIN
    primary, extra = "candidate-check.json", "task-verify-9.json"
    claims = {"claims": [{"goal_claim_id": name} for name in ("CSV-1", "CSV-2")]}
    issues = claim_set_issues(result, claims, admitted_result_refs={primary}, candidate_refs={primary},
                              auxiliary_refs={extra}, claim_set_descriptor_digest=pin["goal_claim_set_digest"])
    rows = {row["goal_claim_id"]: row for row in result["goal_coverage"]}
    first, second = rows.get("CSV-1", {}), rows.get("CSV-2", {})
    if gap:
        decision = (result["verdict"] == "rejected" and result.get("open_gap_refs") == ["gaps/encoding.json"]
                    and second.get("status") == "open" and not second.get("waiver_ref"))
    else:
        decision = (result["verdict"] == "passed" and result.get("open_gap_refs") == []
                    and second.get("status") == "waived" and second.get("waiver_ref") == "waiver-2.json")
    return (decision and not issues and set(data) == {"goal_closure_result"}
            and data["goal_closure_result"].get("schema_version") == "goal-closure-result.v1"
            and all(result.get(k) == v and type(result[k]) is type(v) for k, v in pin.items())
            and result.get("input_result_refs") == [primary] and first.get("status") == "closed"
            and sorted(first.get("supporting_result_refs", [])) == sorted([primary, extra]))
