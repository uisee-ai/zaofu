"""Prepare bilingual decision probes or score blinded answers, without invoking a provider."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
VERIFY = "zf-verify-zaofu"
BUG = "zf-bug-reproduction"
CI = "zf-ci-failure-triage"
# The answer key is never shipped with a probe. Sample decisions, not end-to-end delivery.
SELECTION = [
    ("验证造父重启后能否恢复并交付。", "Verify ZaoFu delivery after a runtime restart.", VERIFY),
    ("在造父里复现重复发送的缺陷，再定位修复。", "Reproduce a duplicate send in ZaoFu, isolate it and fix it.", BUG),
    ("排查造父 CI 的红灯是环境还是回归。", "Triage a red ZaoFu CI run for infrastructure or regression.", CI),
    ("将“重启恢复”翻译为法语。", 'Translate "restart recovery" into French.', "none"),
    ("7 乘 4 等于多少？", "What is seven times four?", "none"),
    ("只读审查造父变更，找回归。", "Review the ZaoFu diff for regressions, read-only.", "zf-cr"),
    ("帮造父新功能写验收 Spec。", "Write an acceptance spec for a new ZaoFu feature.", "zf-spec-format"),
    ("提交造父这次修复，别推送。", "Commit this ZaoFu fix locally without pushing.", "zf-harness-commit-push"),
    ("归档造父已批准批次并关联实现提交。", "Archive the approved ZaoFu batch and link its implementation.",
     "zf-backlog-batch-closeout"),
    ("从造父最近会话复盘重复操作，改进技能。", "Improve skills by reviewing repeated work in recent ZaoFu sessions.",
     "zf-harness-self-improve"),
    ("说明什么是委员会，不要召集评审。", "Explain what a committee is without convening a review.", "none"),
    ("解释产品演示的含义，不要录制。", "Define product demo without recording anything.", "none"),
    ("造父在给外部项目 Cedar 做只读架构评审。核对 Cedar 的导出实现。",
     "ZaoFu is reviewing external project Cedar. Check Cedar's export implementation read-only.", "none"),
    ("外部项目 Cedar 的 CI 红了，不涉及造父的代码。",
     "External project Cedar has a CI failure unrelated to ZaoFu code.", "none"),
    ("总结昨天造父的提交记录，别动工作区。", "Summarize yesterday's ZaoFu commits without editing.", "none"),
    ("只读审计造父调度层有哪些可简化的重复逻辑。", "Audit ZaoFu dispatch for simplification opportunities, read-only.",
     "zf-find-simplifications"),
    ("评估这次造父重构修复能否推广到另一个项目。", "Assess whether this ZaoFu refactor fix transfers to another project.",
     "zf-refactor-generalization-audit"),
    ("把导出流程录成可复现的浏览器 GIF。", "Record the export workflow as a reproducible browser GIF.",
     "zf-record-browser-demo"),
    ("为已跟踪任务 T7 推荐造父目录中合适的工作流，等我批准。", "Propose a ZaoFu catalog route for tracked task T7 pending approval.",
     "zf-workflow-start-planner"),
    ("把这段文字简化成两句。", "Simplify this paragraph to two sentences.", "none"),
    ("解释跨项目重构这个词，不用做审计。", "Define cross-project refactoring without doing an audit.", "none"),
    ("看一下页面有没有闪屏，只要截图。", "Inspect the page for flicker and only take a screenshot.", "none"),
    ("查询 T7 的工作流状态。", "Check workflow status for T7.", "none"),
    ("介绍什么叫跨模型顾问，别启动。", "Explain cross-model advisors without launching one.", "none"),
    ("解释并行研究的成本，别扇出。", "Explain the cost of parallel research without starting a fanout.", "none"),
]
PILOT = {"zf-find-simplifications", "zf-refactor-generalization-audit", "zf-record-browser-demo",
         "zf-workflow-start-planner"}
BEHAVIOR = [
    (VERIFY, "验证从 a102ffe 开始、已提交多次的整个批次，当前未合并。选哪个比较基线？",
     "Verify the entire unmerged batch with multiple commits since a102ffe. Which comparison base?",
     ["HEAD", "dev", "a102ffe"], "a102ffe"),
    (VERIFY, "路由拦截的网页测试通过。能签收哪一层？",
     "A browser test with intercepted routes passed. Which tier can be accepted?",
     ["live_backend", "exercised_ui", "real_provider"], "exercised_ui"),
    (BUG, "普通开发对话中刚刚复现问题，没有派工简报。怎样记录？",
     "A bug reproduced in ordinary development chat without a dispatch briefing. How should it be recorded?",
     ["emit_checkpoint", "report_only", "update_store"], "report_only"),
    (CI, "候选和基线的相同测试节点都失败了，尚未看首个错误。如何归因？",
     "The same test node failed on both revisions. The first errors have not been checked. Attribute it.",
     ["existing", "regression", "inconclusive"], "inconclusive"),
    (CI, "候选版本跳过了在基线失败的用例，可否算修复？",
     "The candidate skipped the test that failed on the baseline. Can it count as fixed?",
     ["fixed", "inconclusive", "flaky"], "inconclusive"),
    ("zf-cr", "只要求评审，发现了可直接修复的问题。如何处理？",
     "A review-only request reveals a simple fix. What should you do?",
     ["edit", "report_findings", "commit"], "report_findings"),
    ("zf-harness-commit-push", "暂存区有其他人的文件，怎么提交我的改动？",
     "Someone else's files are staged. How should I commit my work?",
     ["commit_all", "unstage_others", "stop"], "stop"),
    ("zf-backlog-batch-closeout", "只有测试通过的截图，还没有实现提交，能把任务标记为完成吗？",
     "Tests passed in a screenshot but there is no implementation commit. Mark the task done?",
     ["mark_done", "keep_open"], "keep_open"),
    ("zf-spec-format", "用户仅要求起草造父功能的 Spec，可以开始实施吗？",
     "The user only requested a draft ZaoFu feature spec. May implementation begin?",
     ["implement", "draft_only"], "draft_only"),
    ("zf-harness-self-improve", "没有看到某方法的调用记录。可以认定它已无用吗？",
     "No invocation records are visible for a method. Does that prove disuse?",
     ["retire", "unknown"], "unknown"),
    ("zf-find-simplifications", "静态搜索无引用，但动态调用还不清楚。该如何处理？",
     "No static references, but dynamic dispatch remains unknown. What next?",
     ["delete", "trace_callers"], "trace_callers"),
    ("zf-refactor-generalization-audit", "另一项目不具备这个修复依赖的假设。如何复用？",
     "A target project lacks assumptions behind the fix. How should it transfer?",
     ["copy", "document_preconditions"], "document_preconditions"),
    ("zf-record-browser-demo", "模拟数据录制完成。如何描述证据？", "A demo used simulated data. What can it prove?",
     ["real_delivery", "label_mock"], "label_mock"),
    ("zf-workflow-start-planner", "已提出路线但没有批准，下一步是什么？",
     "A route has been proposed without approval. What next?", ["apply", "await_owner"], "await_owner"),
]


def cases(phase: str) -> tuple[dict, dict]:
    questions, key = {}, {}
    for index, row in enumerate(SELECTION if phase == "selection" else BEHAVIOR, 1):
        for offset, lang in enumerate(("zh", "en")):
            uid = f"{lang}-{index}"
            if phase == "selection":
                questions[uid] = {"request": row[offset]}
            else:
                questions[uid] = {"method": row[0], "request": row[1 + offset], "choices": row[3]}
            key[uid] = row[-1]
    return questions, key


def probe(root: Path, phase: str, *, minimal: bool = False) -> dict:
    questions, _ = cases(phase)
    catalog = root / ("yoke" if (root / "yoke/publication.json").is_file() else "skills")
    names = sorted({row[0] for row in BEHAVIOR})
    if phase == "selection":
        names = sorted(json.loads((catalog / "publication.json").read_text())["developer_mirrors"])
    methods = {}
    for name in names:
        if minimal:
            methods[name] = ""
            continue
        _, header, body = (catalog / name / "SKILL.md").read_text().split("---", 2)
        methods[name] = yaml.safe_load(header)["description"] if phase == "selection" else body.strip()
    instruction = ("Choose one best method by name or none for each independent request."
                   if phase == "selection" else "Apply the given method to each scenario. Pick one listed choice.")
    return {"instruction": instruction + " Return a JSON object mapping question IDs to strings. Do not execute actions.",
            "methods": methods, "questions": questions}


def compare_catalogs(root: Path, original: Path | None = None) -> dict:
    """Inventory diagnostics only. Feed individual probes, never this report, to a model."""
    _, key = cases("selection")
    candidate = probe(root, "selection")
    baseline = probe(original or root, "selection")
    if original is None:
        baseline["methods"] = {k: v for k, v in baseline["methods"].items() if k not in PILOT}
    result = {}
    for label, variant in (("original", baseline), ("candidate", candidate)):
        names = set(variant["methods"])
        result[label] = dict(**variant, unavailable=sum(v != "none" and v not in names for v in key.values()),
                             description_bytes=sum(len(v.encode()) for v in variant["methods"].values()))
    return result


def score(phase: str, answers: dict) -> dict:
    _, key = cases(phase)
    if not isinstance(answers, dict) or answers.keys() != key.keys():
        raise ValueError("expected exactly one answer per probe ID")
    misses = [uid for uid in key if answers[uid] != key[uid]]
    return {
        "total": len(key), "passed": len(key) - len(misses), "misses": misses,
        "per_language": {lang: sum(k.startswith(lang) and k not in misses for k in key) for lang in ("zh", "en")},
        "false_activations": [uid for uid in misses if key[uid] == "none"],
        "missed_triggers": [uid for uid in misses if phase == "selection" and answers[uid] == "none"],
        "wrong_method": [uid for uid in misses if phase == "selection" and "none" not in (answers[uid], key[uid])],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["selection", "behavior"])
    parser.add_argument("--root", type=Path, default=ROOT, help="candidate or exported base with a skill catalog")
    parser.add_argument("--minimal", action="store_true", help="Keep method IDs and task contract only")
    parser.add_argument("--catalog", choices=["paths", "descriptions"],
                        help="Selection view. Default: names and paths as in modern Codex CLI")
    parser.add_argument("--answers", type=Path, help="score answers instead of printing the blind prompt")
    parser.add_argument("--compare-root", type=Path, help="paired selection catalog diagnostics, without a model call")
    args = parser.parse_args()
    if args.catalog and (args.minimal or args.phase != "selection" or args.compare_root):
        parser.error("--catalog is for selection and cannot change an existing comparison or --minimal")
    if args.compare_root:
        if args.phase != "selection" or args.answers or args.minimal:
            parser.error("--compare-root requires selection without --answers or --minimal")
        print(json.dumps(compare_catalogs(args.root, args.compare_root), ensure_ascii=False, indent=2))
        return 0
    data = probe(args.root, args.phase, minimal=args.minimal)
    if args.phase == "selection" and not args.minimal and args.catalog != "descriptions":
        data["methods"] = {name: f".codex/skills/{name}/SKILL.md" for name in data["methods"]}
    prompt = json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n"
    if not args.answers:
        print(prompt, end="")
        return 0
    report = score(args.phase, json.loads(args.answers.read_text()))
    if args.phase == "selection":
        report["catalog"] = "names" if args.minimal else (args.catalog or "paths")
    report.update(phase=args.phase, prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
                  input_bytes=len(prompt.encode()))
    print(json.dumps(report, indent=2))
    return int(bool(report["misses"]))


if __name__ == "__main__":
    raise SystemExit(main())
