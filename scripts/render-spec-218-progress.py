"""Project the approved Spec 218 sprint register into its two review documents."""

from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import re
import tempfile


ROOT = Path(__file__).resolve().parents[1]
REGISTER = Path("tasks/2026-11-29-1210-218-run-workflows.md")
SPEC = Path("docs/spec/218-oa-authored-run-workflows.md")
PAGE = Path("docs/spec/assets/218-workflow-before-after.html")
VALIDATION = Path("docs/impl/218-workflow-task-validation.md")
TRIAL = Path("docs/impl/218-stage-method-results.json")
DELIVERIES = Path("docs/impl/218-real-program-results.json")
PRD_TRIAL = Path("docs/impl/218-parcel-prd-trial.json")
SUDOKU_TRIAL = Path("docs/impl/218-sudoku-prd-trial.json")
MATRIX = Path("docs/impl/218-prd-qualification-matrix.json")
PLAN_REPLAY = Path("docs/impl/218-milestone-plan-replay.json")
ACK_PROOF = Path("docs/impl/218-integration-ack-proof.json")
UNATTENDED = Path("docs/impl/218-sudoku-unattended-trial.json")
SCOPE_BLOCK = Path("docs/impl/218-sudoku-final-runtime-trial.json")
STAGE_SCOPE = Path("docs/impl/218-sudoku-stage-scope-trial.json")
JUDGE_HANDOFF = Path("docs/impl/218-judge-milestone-handoff.json")
JUDGE_TRIAL = Path("docs/impl/218-sudoku-judge-handoff-trial.json")
OA_TEAM_TRIAL = Path("docs/impl/218-oa-verify-team-trial.json")
STATES = ("待执行", "进行中", "待实测", "阻塞", "已完成")


def bounds(body: str, name: str) -> tuple[int, int]:
    start, end = (f"<!-- {name}:{tag} -->" for tag in ("start", "end"))
    if body.count(start) != 1 or body.count(end) != 1:
        raise ValueError(f"expected one {name} block")
    i, j = body.index(start) + len(start), body.index(end)
    if j < i:
        raise ValueError(f"reversed {name} block")
    return i, j


def task_rows(body: str) -> list[list[str]]:
    i, j = bounds(body, "218-task-register")
    lines = body[i:j].strip().splitlines()
    rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines[2:]]
    statuses: dict[str, str] = {}
    for cells in rows:
        if len(cells) != 7:
            raise ValueError(f"task needs seven columns: {cells!r}")
        key, _, _, dependencies, status, gate, proof = cells
        if not re.fullmatch(r"T[0-9]{2}", key) or key in statuses or status not in STATES:
            raise ValueError(f"invalid or duplicate task: {key} {status}")
        deps = [] if dependencies == "—" else dependencies.split("、")
        if not gate or any(dep not in statuses for dep in deps):
            raise ValueError(f"{key}: missing gate or preceding dependency")
        if status == "已完成" and (not re.search(r"`[0-9a-f]{7,40}`", proof)
                                or any(statuses[dep] != "已完成" for dep in deps)):
            raise ValueError(f"{key}: completion requires a commit, evidence and completed dependencies")
        statuses[key] = status
    if not rows:
        raise ValueError("empty task register")
    return rows


def judge_reads(receipt: dict) -> str:
    sources = receipt.get("originals", [])
    if not sources:
        return "—"
    return f"{sum(bool(s.get('complete_root')) for s in sources)}/{len(sources)}"


def team_comparison(trial: dict) -> str:
    proof = trial["proof"]
    baseline = trial["shadow_control"]
    rows = [("影子决策对照", baseline["run"], "影子决策", baseline["extra_readers"],
             baseline["signed_transfers"], "不适用", "已交付" if baseline["completions"] else "待交付")]
    for index, previous in enumerate(trial["failed_admitted_runs"], 1):
        receipt = previous.get("judge_team_evidence", {})
        outcome = "Judge 暂停交付" if receipt.get("verdict") == "blocked" else (
            "汇总回执被拒" if previous["aggregate_rejections"] else "派发取消")
        rows.append((f"正式运行 {index}", previous["run"], "已采用", len(previous["child_dispatches"]),
                     len(previous["verified_transfers"]), judge_reads(receipt), outcome))
    selected = any(c["applied"] for c in proof["checkpoints"])
    qualified = trial["qualification"]["unattended_release_and_oracles"]
    judge = proof.get("judge_team_evidence", {})
    current_outcome = "交付与独立实玩通过" if qualified else ("Judge 暂停交付" if judge.get("verdict") == "blocked" else "等待交付验收")
    rows.append(("当前实测", proof["run"], "已采用" if selected else "待决策",
                 sum(len(o["child_dispatches"]) for o in proof["opinions"]), len(proof["verified_transfers"]),
                 judge_reads(judge), current_outcome))
    cells = "".join("<tr>" + "".join(f"<td>{html.escape(str(value))}</td>" for value in row) + "</tr>" for row in rows)
    return ('<h3 id="oa-team">OA 根据 Plan 证据调整 Task Verify 分工</h3>'
            '<table class="skill-table"><thead><tr><th>样本</th><th>Run</th><th>OA 分工</th>'
            '<th>额外 Reader 派发</th><th>主验证者已签收</th><th>Judge 完整读取的组队原件</th><th>结果</th></tr></thead>'
            f'<tbody>{cells}</tbody></table>')

def sections(rows: list[list[str]], trial: dict) -> tuple[str, str]:
    done = sum(r[4] == "已完成" for r in rows)
    summary = f"共 {len(rows)} 项，已完成 {done} 项。"
    counts = "，".join(f"{status} {sum(r[4] == status for r in rows)}" for status in STATES[:-1])
    real = [r for r in rows if "实测" in r[1]]
    qualification = f"真实运行验收任务已完成 {sum(r[4] == '已完成' for r in real)}/{len(real)}。"
    markdown = [f"**{summary}** {counts}。{qualification}",
                f"任务状态以[实施账本](../../{REGISTER.as_posix()})为准。[逐项验证记录](../impl/218-workflow-task-validation.md) · [HTML 审核视图](assets/218-workflow-before-after.html#tasks)",
                "| 任务 | 批次 | 工作项 | 依赖 | 状态 | 验收指标 | 证据 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
                + "\n".join("| " + " | ".join(r) + " |" for r in rows)]
    cards = []
    for key, batch, name, deps, status, gate, proof in rows:
        title = html.escape(f"{key} · {name} · {status}")
        info = html.escape(f"批次 {batch}，依赖 {deps}。{gate}")
        evidence = re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(proof))
        cards.append(f"<details><summary>{title}</summary><p>{info}</p><p>证据　{evidence}</p></details>")
    webpage = (f'<section id="tasks" class="case-review" aria-labelledby="task-status-title">\n'
               f'<h2 id="task-status-title">实施任务与验收</h2><p><strong>{summary}</strong> {counts}。{qualification}</p>\n'
               f'<p><a href="../../impl/{VALIDATION.name}">逐项验证记录</a> · '
               f'<a href="../../impl/{TRIAL.name}">28 次 Skill 评测明细</a> · '
               f'<a href="../../impl/{DELIVERIES.name}">真实执行与工件回执</a> · '
               f'<a href="../../impl/{PRD_TRIAL.name}">Parcel PRD 实测与计量</a> · '
               f'<a href="../../impl/{SUDOKU_TRIAL.name}">数独 Run、模型与独立验收</a> · '
               f'<a href="../../impl/{UNATTENDED.name}">无人值守数独首轮</a> · '
               f'<a href="../../impl/{SCOPE_BLOCK.name}">阶段归属缺陷现场</a> · '
               f'<a href="../../impl/{STAGE_SCOPE.name}">阶段归属修复复验</a> · '
               f'<a href="../../impl/{JUDGE_HANDOFF.name}">Judge 原始阶段证据回放</a> · '
               f'<a href="../../impl/{JUDGE_TRIAL.name}">第四轮无人值守实测</a> · '
               f'<a href="../../impl/{OA_TEAM_TRIAL.name}">OA 动态组队实测</a> · '
               f'<a href="../../impl/{ACK_PROOF.name}">Git 确认丢失恢复实测</a> · '
               f'<a href="../../impl/{PLAN_REPLAY.name}">历史 Plan 回放</a> · '
               f'<a href="../../impl/{MATRIX.name}">整份 PRD 验收矩阵</a></p>\n'
               + team_comparison(trial) + "\n"
               + f'<details open><summary>查看 {len(rows)} 项任务、依赖和验收指标</summary>\n'
               + "\n".join(cards) + "\n</details></section>")
    return "\n\n".join(markdown), webpage


def write_if_changed(path: Path, data: bytes, check: bool) -> None:
    if path.exists() and path.read_bytes() == data:
        return
    if check:
        raise ValueError(f"stale projection: {path}")
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        candidate = Path(f.name)
        f.write(data)
    try:
        candidate.chmod(mode)
        os.replace(candidate, path)
    finally:
        candidate.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--site-dir", type=Path, help="existing local 218 static review directory")
    args = parser.parse_args()
    rows = task_rows((ROOT / REGISTER).read_text(encoding="utf-8"))
    rendered = {}
    trial = json.loads((ROOT / OA_TEAM_TRIAL).read_text(encoding="utf-8"))
    for path, section in zip((SPEC, PAGE), sections(rows, trial), strict=True):
        original = (ROOT / path).read_text(encoding="utf-8")
        i, j = bounds(original, "218-progress")
        rendered[path] = (original[:i] + "\n" + section + "\n" + original[j:]).encode()
        write_if_changed(ROOT / path, rendered[path], args.check)
    if args.site_dir:
        live = args.site_dir / "index.html"
        if not live.is_file() or 'id="architecture-graph"' not in live.read_text(encoding="utf-8"):
            raise ValueError("expected an existing local Spec 218 review site")
        write_if_changed(args.site_dir / SPEC.name, rendered[SPEC], args.check)
        for source, destination in ((VALIDATION, Path("impl") / VALIDATION.name),
                                    (TRIAL, Path("impl") / TRIAL.name),
                                    (DELIVERIES, Path("impl") / DELIVERIES.name),
                                    (PRD_TRIAL, Path("impl") / PRD_TRIAL.name), (MATRIX, Path("impl") / MATRIX.name),
                                    (SUDOKU_TRIAL, Path("impl") / SUDOKU_TRIAL.name),
                                    (PLAN_REPLAY, Path("impl") / PLAN_REPLAY.name),
                                    (ACK_PROOF, Path("impl") / ACK_PROOF.name),
                                    (UNATTENDED, Path("impl") / UNATTENDED.name),
                                    (SCOPE_BLOCK, Path("impl") / SCOPE_BLOCK.name),
                                    (STAGE_SCOPE, Path("impl") / STAGE_SCOPE.name),
                                    (JUDGE_HANDOFF, Path("impl") / JUDGE_HANDOFF.name),
                                    (JUDGE_TRIAL, Path("impl") / JUDGE_TRIAL.name),
                                    (OA_TEAM_TRIAL, Path("impl") / OA_TEAM_TRIAL.name), (REGISTER, REGISTER)):
            target = args.site_dir / destination
            if not args.check:
                target.parent.mkdir(parents=True, exist_ok=True)
            write_if_changed(target, (ROOT / source).read_bytes(), args.check)
        write_if_changed(live, rendered[PAGE], args.check)
    print(f"Spec 218: {sum(row[4] == '已完成' for row in rows)}/{len(rows)} complete")


if __name__ == "__main__":
    main()
