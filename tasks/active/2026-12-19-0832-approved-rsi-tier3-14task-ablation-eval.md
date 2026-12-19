# ZaoFu Tier-3 14 题跨领域基准、2×2 因子消融与 2-Seed 持续演进验证实施单

> 状态: active
> 基线提交: `0d12b18d` (`wip/agy-20261218-workflow-recovery-rsi`, 基于 `dev_nightly_1217` `df4fbbc2`)
> 工作分支 / Worktree: `wip/agy-20261218-workflow-recovery-rsi` (`/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`)
> 授权范围: 扩展至 Tier-3 正式验证规模（14 道跨领域多文件任务：6 Dev + 8 密封 Holdout 含 2 护栏题，突破 `min_tasks_within = 10` 统计护栏），执行 4 组 2×2 因子消融实测（14 题 × 4 Arms × `k=2` = 112 次真实 Codex 试验）、等算力 `Best-of-2` 对照、同族变体 Winner's Curse 检验、`ablation-isolated` 保守归因入库与 2-Seed 流式 `DomainHarnessLibrary` (`retain()`) 验证，最终生成 Tier-3 可视化 HTML 报告并发布至 `http://10.9.100.143:8180/`。

---

## 一、核心目标（Goals）

1. **突破 Tier-2 样本规模上限（`N = 14 ≥ 10`）**：
   - 将基准集从 8 题扩展至 **14 道跨领域真实多文件工程任务**（6 道 `dev` + 8 道严格密封 `holdout`，含 2 道简单护栏题 `H3`/`H8`），彻底消除 Tier-2 的 `below_min_tasks_within:8<10` 警告与 Holdout 仅 3 题的统计功效不足。
   - 新增 6 道跨领域多文件任务：`D6_sql_query_builder`（SQL AST 与防注入参数化构建）、`H4_cron_next_tick`（5 段 Cron 解析与闰年/跨月调度）、`H5_semver_resolver`（SemVer 2.0 约束与回溯依赖解析）、`H6_rate_limiter_token_bucket`（时钟注入令牌桶与滑动窗口限流）、`H7_markdown_toc_linter`（Markdown 标题解析、代码块跳过与 TOC 生成）、`H8_env_diff_guardrail`（轻量 `.env` 解析与敏感键脱敏 Diff 护栏）。
   - 全部 14 题冻结前必须通过 Layer-0 **14 × 9 = 126 项自动控制预检**（`start/nop`、`reference/oracle`、`first-command`、`shadow-imports`、`bad_scope` + 4×`hide` 隐藏攻击）。
2. **开展严格的 2×2 单组件因子消融（解决 Tier-2 `confounded → NO_ENTRY` 问题）**：
   - 在完全相同的 14 题冻结基准上，以一致并发度（`jobs=6`, `--timeout 300`, `--sandbox workspace-write`）运行 4 组真实 Codex 对照（每组 14 题 × `k=2` = 28 次试验，共 **112 次真实运行**）：
     - **Arm A (`baseline`)**：中性最小基线 `AGENTS.md`；
     - **Arm B (`ablation_inv_only`)**：仅引入 `INV` 确定性校验脚本 `scripts/verify_slice.py` + 极简调用行（无 `clean_verify/SKILL.md`）；
     - **Arm C (`ablation_dom_only`)**：仅引入 `DOM` 按需技能 `.agents/skills/clean_verify/SKILL.md` + 触发行（无 `scripts/verify_slice.py`）；
     - **Arm D (`phase2_composed`)**：`INV + DOM` 完整组合 Harness。
   - 同时计算 **Family-Effect（同族变体联合后验 vs 最优单变体 Winner's Curse 差距）** 与 **等算力 `Best-of-2` Baseline 对照**。
3. **验证单因因果归因入库与 2-Seed 流式演进防泄露（Layer-3）**：
   - 为 `reflect_trial_attribution` 与 `zf evolution rsi-reflect` 增加受控 `--ablation-isolated` 模式：默认保持复合改动严格 `confounded -> NO_ENTRY`；仅在受控单机制消融（如单个非 always-on 组件及其必需触发行）时产出非混杂因果归因并写入 `DomainHarnessLibrary`。
   - 对 8 道密封 Holdout 题按 2 个独立随机种子（`seed=1`, `seed=2`）执行流式 `retain(stream[:i-1])` 校验，核验零未来泄露、经验库逐题累积一致性及早段（`T1..T4`）与后段（`T5..T8`）的稳定性。

---

## 二、任务拆解与验收步骤（`step -> verify: check`）

- **T1 · 受控单机制消融归因支持**（`src/zf/runtime/rsi_proposals.py`、`src/zf/runtime/rsi_cli_actions.py`、`tests/test_rsi_surface_and_proposals.py`）
  - `step`: 在 `reflect_trial_attribution` 增加 `ablation_isolated: bool = False` 与 `always_on_paths` 参数（默认 `False` 严格保持既有保守行为；设为 `True` 且仅 1 个非 always-on 载体改动时允许精确归因并输出 `RECORDED`），接入 `zf evolution rsi-reflect --ablation-isolated`。
  - `verify`: `uv run pytest tests/test_rsi_surface_and_proposals.py -q --no-cov` 覆盖默认 `confounded` 不退化、受控单载体消融 `helped/RECORDED` 与多载体即使传参仍判 `confounded` 的安全边界。

- **T2 · 构建 14 题跨领域基准并通过 126/126 Layer-0 冻结预检**（`/tmp/zf-rsi-eval-t3-20261219/`）
  - `step`: 扩展基准生成器至 14 题（`D1`–`D6` Dev + `H1`–`H8` Holdout），运行 Layer-0 全部 126 项控制校验，确认 126/126 全绿后冻结 `frozen_manifest.json`；所有 3 个 RSI Arm 均先通过 `zf evolution rsi-audit --harness-dir --surface codex --plan-file` 预检。
  - `verify`: `frozen_manifest.json` 中 `frozen == true` 且 `passed_controls == 126 / 126`，3 个候选 Harness 均 `admitted_for_trial == true`。

- **T3 · 执行 4 组 2×2 因子消融真实 Codex 实测（112 次运行）**
  - `step`: 依次运行 `Arm A (baseline)`、`Arm B (ablation_inv_only)`、`Arm C (ablation_dom_only)`、`Arm D (phase2_composed)`，每组 14 题 × `k=2` = 28 次真实运行（统一 `jobs=6`, `--timeout 300`, `--sandbox workspace-write`）。
  - `verify`: 全部 4 组完成并落盘 `baseline.json`、`ablation_inv_only.json`、`ablation_dom_only.json`、`phase2_composed.json`，Zero-token 护栏与 `Judge None ≠ 0` 准确分类，Dev 诊断目录经泄露绊线确认 0 Holdout/Grader 泄露。

- **T4 · 统计判决、Winner's Curse、单因消融入库、2-Seed 流式校验与 HTML 报告发布**
  - `step`: 输出 All (14 题)、Dev (6 题)、Holdout (8 题)、Guardrail (2 题) 全矩阵贝叶斯判决 + 同族变体 `evaluate_candidate_family` + 等算力 `Best-of-2` + 受控消融 `rsi-reflect` 入库 + 2-Seed `DomainHarnessLibrary.retain()` 验证；跑 `bash scripts/dev-premerge-gate.sh`、`ruff check` 与受影响单测；清理 `/tmp/zf-rsi-eval-t3-20261219` 并将汇总 JSON 归档至 scratch；提交代码与归档任务单；发布 HTML 报告至 `/home/min/workspace/public/zaofu/docs/spec/rsi-tier3-14task-eval-report.html`。
  - `verify`: `curl -sI http://10.9.100.143:8180/rsi-tier3-14task-eval-report.html` 返回 HTTP 200；工作树洁净且双提交完成。

---

## 三、预期交付物

| 类别 | 交付内容 | 验收标准 |
|---|---|---|
| **运行时增强** | `rsi_proposals.py` + `rsi_cli_actions.py` 受控单组件消融归因 | 保持默认保守态不退化，单载体消融可安全归因，多载体强行传参仍拒收 |
| **Tier-3 基准与 112 次实测** | 14 题（6 Dev + 8 密封 Holdout）× 126 项 Layer-0 预检 + 4 Arms × 28 次真实 Codex 试验 | 突破 `N ≥ 10` 统计门槛；量化 `INV`、`DOM` 各自独立贡献与组合协同效应 |
| **在线可视化报告** | `/home/min/workspace/public/zaofu/docs/spec/rsi-tier3-14task-eval-report.html` | `http://10.9.100.143:8180/rsi-tier3-14task-eval-report.html` 返回 HTTP 200 |
