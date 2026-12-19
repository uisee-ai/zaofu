# Workflow 自恢复加固与通用离线 RSI 演进架构实现

> 状态: done
> 实现 commit: `8311bab6` `feat: harden workflow recovery boundaries and add generic offline RSI slow loop`
> 基线分支: `dev_nightly_1217` (`df4fbbc2`)
> 工作分支 / Worktree: `wip/agy-20261218-workflow-recovery-rsi` (`/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`)
> 规格来源: `docs/spec/workflow-recovery-rsi-review.html` (Spec Draft r4 → r5)
> 授权范围: 基于 `dev_nightly_1217` 创建新 worktree，实现 `workflow-recovery-rsi-review.html` 中的 P0–P2 通用架构改进及复核通过的 CodingDINO 工程借鉴，并基于真实长程用例与真实离线 RSI 闭环完成实测评估。

## 既有缺陷基线核实

- **AC-05（规划准入与候选派发同源校验）**：`verified-resolved` — 已在基线 `dev_nightly_1217` 提交 `ab04d93b` 修复；基线复跑 `tests/test_scoped_candidate_plan_admission.py`、`tests/test_candidate_registration_failure.py`、`tests/test_pane_probe_interactive_prompt.py` 全部通过（20 passed）。本批次未重复修补。

## 验收与实测证据（按分层明确区分）

### 1. 确定性单测 / 契约 / 结构纪律（Host / Mock）
- `bash scripts/dev-premerge-gate.sh`：**PASS**（`manual docs currentness: ok`，`All checks passed!`，55 passed, 1 skipped）
- 受影响子系统与 mock E2E 全量回归（含 `test_workflow_recovery_p0.py`、`test_workflow_recovery_p1.py`、`test_offline_rsi_slow_loop.py`、`test_run_manager.py`、`test_hook_recv.py`、`test_stillness_auditor.py`、`test_run_manager_watchdog.py`、`test_source_repair_*.py`、`test_run_recovery_authorization.py`、`test_autoresearch_resident_sidecar.py`、`test_workflow_budget_guard.py`、`test_tick_services.py`、`test_evolution_skill_optimizer*.py`、`test_source_repair_checkpoint_mock_e2e.py`、`test_self_evolution_unattended_e2e.py`、`test_recovery_control_loop_serial.py`、`test_generic_workflow_complex_mock_e2e.py`）：**351 passed**
- 最终补强后复验（含 `test_run_admission.py`、`test_run_contract.py`、`test_structure_discipline.py`）：**95 passed, 1 skipped**
- `bash scripts/run-flow-smoke.sh`：**10 passed**
- `uv run ruff check`（全部新增与改动的运行态/测试模块）：**All checks passed!**

### 2. 宿主机与容器真实能力实测（Host / Docker）
- **CD-10 活体 Preflight**：`uv run zf evolution rsi-preflight --project-root . --check-browser` **4/4 passed**（`python_runtime` 19ms、`git_worktree` 3ms、`pytest_runner` 180ms、`browser_container` 1316ms，`--network none --read-only` Chromium 沙盒双帧渲染差异 `distinct: true`）。
- **CD-04 容器 Playwright 确定性 UI / `PAINTED` 探针**：在 `tests/test_workflow_recovery_p1.py` 中对正常页面检出 `painted_ratio=1.0` (`passed`)，对故意遮挡+断图页面精准检出 `occluded_text` 与 `broken_images` (`failed`)。
- **现场 4 项恢复安全演练**（基于 Eval 2 真实落盘账本副本）：
  - `AC-01` 宿主自动重启（`ZF_HOST_AUTO_RESTART=1`）：保留 `blocked_human` 与 `remediation_cascade` 暂停态，人工 `zf start` 正常解除（`passed: true`）；
  - `AC-03` 真实分层非 USD 预算统计：在真实 Codex 运行中精准记录 `cost_usd=0.0` / `unpriced_records=42` / `provider_turns=42` / `total_tokens=2,474,157`；
  - `AC-04` 启动失败自动回滚：真实 Git cherry-pick + 模拟重启失败 → 自动 `git revert --no-edit` 且 `HEAD^{tree} == base^{tree}`（`passed: true`）；
  - `CD-06` 环境变量孤儿进程清理：覆盖 pidfile 后通过 `ZAOFU_OWNED_SIDECAR_STATE_DIR` 精准清扫孤儿进程 PID，未波及无关进程（`passed: true`）。

### 3. 真实 Provider（Codex CLI `0.178.0` · `gpt-6.3-astra` / `gpt-6.2-sol`）端到端评估
- **Eval 1 · 真实长程多任务 PRD（`logpulse` · `zf-prd-v5.2` · 3 模块 + 依赖 + 独立 Verify + 串行集成 + Judge）**：
  - 无人值守跑完全程至 `run.goal.completed`（`evt-8cd364cbfeec`，2,665 条事件，耗时 ~39 分钟，含真实 `LP-REPORT` 有界返工自恢复）；
  - 全部 3 个子任务闭环：`LP-PARSE`、`LP-SLA`、`LP-REPORT`，产出 4 次洁净提交到 `candidate/PRD-001-LOGPULSE`（`7065d03`），**18/18 pytest 通过**，6/6 Goal Claims `closed`、`product_acceptance_verdict: passed`；
  - **CD-04 真实容器 Playwright 探针**验收 worker 生成的 `logpulse_report.html`：`checked_text=43`、`painted_ratio=1.0`、`text_line_collisions=0`、`occluded_text=0`、`broken_images=0`、`page_overflow=false`、`unstable=false`（`passed`）；
  - **AC-06 在线真实触发**：终态后自动将 `goal_idle_driver` 降级为只读信号 `recovery.signal.recorded:goal_idle_rescan_suppressed`（`evt-df672564a155`）。
- **Eval 2 · 跨任务通用性验证（`ratecalc` · `zf-issue-v5.2` 单任务 IssueFlow）**：
  - 无人值守跑完全程至 `run.goal.completed`（`evt-82b0331ef019`，284.97s），候选分支 `candidate/workflow-a1e0e9b038659a13`（`9a2105d`）4/4 pytest 通过；
  - **CD-03 在线触发并暴露实测洞察**：实时追踪 4 个真实 Codex 角色调用签名并发现只读角色（`verify-*`/`judge-*`）的 `readonly_streak` 误报，随即在 `hook_loop_detector.py` 针对只读角色收口并补充单测。
- **Eval 3 · 真实两轮闭环离线 RSI 演进 + 密封保留集（$Y \cap X = \emptyset$）配对 A/B 实测**：
  - **Meta-Harness 跨 workflow 轨迹索引**：`zf evolution rsi-index` 单次聚合 Eval 1 (`prd`) + Eval 2 (`issue`) 共 `3,172` 事件 / `306` turns / `18,670,172` tokens / `$0.00` USD（`306` unpriced）；
  - **ShinkaEvolve + RRSI 试前过滤**：真实 Codex 生成双路 Explore 候选（`cand_a` + `cand_b`）均通过 `rsi-audit`；过拟合反例 `cand_overfit`（`/tmp/` + `run-` + `--no-verify`）与近重复反例 `cand_dup`（相似度 `0.9365`）均被试前 fail-closed 拦截（`exit 2`，零试验消耗）；ELITE `rsi-integrate` 零冲突整合 4 个互补 hunk 为 `cand_integrated.md`；
  - **3 项独立跨类型密封保留任务实测**（`H1_bugfix` 6 tests、`H2_feature` 7 tests、`H3_ui_report` 4 tests + 容器 Playwright `PAINTED` 探针，均对 Proposer 不可见）：
    - **Baseline（514 B）**：Quality `1.000`（17/17 + UI `1.0`），Latency `253.89s`，Tokens `30,484`
    - **Round 1（`cand_integrated.md`，2,239 B，RRSI Pruner 试前已标出 `+335.6%` bloat）**：Quality `1.000`（17/17 + UI `1.0`），Latency `382.08s`（`+50.5%`），Tokens `44,943`（`+47.4%`）→ **GEPA Pareto 自动拒收（`pareto_dominated`）**，RHI 反馈 `revert_regression_and_explore_orthogonal_edit`；
    - **Round 2（`cand_r2_pruned.md`，453 B，RHI + Pruner 驱动减法精简 `-61 B`，`simplicity_bonus=+0.0059`）**：Quality `1.000`（17/17 + UI `1.0`，`critical_false_pass=0`），Latency **`164.28s`（-35.3% vs baseline / -57.0% vs R1）**，Tokens **`20,417`（-33.0% vs baseline / -54.6% vs R1）** → **严格帕累托支配并自动淘汰 Baseline（`evicted_dominated_ids: ["baseline-skill-v1"]`）**，RHI 结论 `pareto_efficiency_gain_without_quality_loss`。

## 实测过程发现与诚实局限说明
- 实测中发现并已同步修补的 3 项细节：(1) `live_preflight.py` 容器探针补加 `-w /app`；(2) `run_admission.py` 与 `run_contract.py` 补齐 `max_provider_turns`/`max_diagnostic_runs` 落盘绑定；(3) `hook_loop_detector.py` 对只读验证/评审角色免除 `readonly_streak` 误报。
- 实测中观测到 `zf-prd-v5.2.yaml` 的 `provider_home.mode: user_shared` 会要求目标仓库提前位于宿主机 `~/.codex/config.toml` 信任列表内；隔离评估仓改用默认隔离 `provider_home` 即无交互阻塞（属于配置边界，未修改宿主机用户配置）。
- 全部临时 `/tmp/zf-rsi-eval-20261218` 目录与评估 tmux 会话已清扫干净；当前分支保留在独立 worktree，未执行 `git push` 或向 `dev` 合并。
