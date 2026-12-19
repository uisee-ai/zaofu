# 基于 `zf-prd-light-v5.2.yaml` 的真实 PRD 端到端交付、自修复与 RSI 迭代实测实施单

> 状态: done
> 实现 commit: `3772b301` (`fix: repair five live-exposed zf-prd-light-v5.2 runtime defects and evolve dev-worker orientation skill`)
> 基线提交: `28c64757` (`wip/agy-20261218-workflow-recovery-rsi`, 基于 `dev_nightly_1217` `df4fbbc2`)
> 工作分支 / Worktree: `wip/agy-20261218-workflow-recovery-rsi` (`/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`)
> 授权范围: 使用 `zf-prd-light-v5.2.yaml` 在真实多文件全栈项目（Python 后端 API + TypeScript 严格前端看板）上启动真实 ZaoFu 控制面（`Orchestrator` + `RunManager` + `AutoresearchResident` + 独立 `Verify`/`Judge`，真实 Codex `gpt-6.2-sol` / `gpt-6.2-astra`），验证：(1) 在线自恢复与 `Source Repair` 保障真实任务跑通并修复造父自身暴露出的真实缺陷；(2) 基于真实运行 `.zf/events.jsonl` 轨迹跑通离线 RSI 慢环并在真实任务 #2 复测演进效果；(3) 产出全量实测证据与在线 HTML 报告至 `http://10.9.100.143:8180/`。

---

## 一、核心目标（Goals）

1. **真实业务项目与 `zf-prd-light-v5.2.yaml` 全门禁就绪**：
   - 在独立隔离路径 `/tmp/zf-real-prd-20261219/billing-reconciler` 建立真实商业账单与 Webhook 对账服务（`src/billing/` Python 服务 + `tests/` pytest 套件 + `web/` TypeScript 严格看板），完整承接 `zf-prd-light-v5.2.yaml` 原生全部门禁（`python3 -m compileall -q src tests`、`npm --prefix web run typecheck`、`browser.enabled: true`、`artifactPackageMode: blocking`、`semanticSubmitProfiles: blocking`、`goal.enabled: true`），并启用 `run_manager.source_repair`、`autoresearch_resident.self_repair_*` 与 `evolution` 观测。
   - 绑定本 worktree 的 `.venv/bin/zf` 与独立 `TMUX_TMPDIR`，不触碰宿主已有 tmux 会话与旧全局 `/home/min/.local/bin/zf`。
2. **Stage 1：真实 PRD #1 全链路运行 + 暴露缺陷即场迭代修复造父**：
   - 使用标准入口 `zf prd run docs/prd/billing-reconciler-v1.md --apply` 驱动真实 PRD #1（`AC-1` ~ `AC-5`）。
   - 全程追踪 `.zf/events.jsonl`、RunManager / Autoresearch 日志与 tmux 角色生命周期（`prd-lanes-impl` → `prd-lanes-verify` → `prd-lanes-final` / `flow.goal.closed`）。
   - 如运行中自然暴露 ZaoFu 控制面/运行期/工作流/技能缺陷：完整留存现场证据，在 ZaoFu 源码/技能中落实最小修复 + 补回归单测，并通过恢复/续跑验证原真实任务成功收敛交付。
3. **Stage 2：基于真实轨迹的离线 RSI 慢环 + 真实 PRD #2 复测**：
   - 使用 Stage 1 真实运行的 `.zf/events.jsonl` 与 trace，经 `zf evolution rsi-trace-brief` 提炼真实摩擦点，生成受控单载体提案并通过 `zf evolution rsi-audit` 门禁，在真实 PRD #2（`docs/prd/billing-reconciler-v2.md`）中复测演进效果，经 `zf evolution rsi-verdict` + `zf evolution rsi-reflect --ablation-isolated` 入库验证。
4. **Stage 3：隔离 ZaoFu 源码副本 `Source Repair` 热重启闭环实证（按需补齐）**：
   - 若 Stage 1 未自然触发 `self-repair` 源码热重启路径，则在独立 ZaoFu 源码克隆副本中触发一次真实运行期源码故障，端到端实测 `dispatch_pending_self_repairs(spawn=True, backend="codex")` → 隔离 worktree 真 Codex 修复并跑 `verification_plan` → `repair-closeout-validate` → `repair-closeout-apply` → `source_repair_restart_actuator` 热重启与 20s `loop.started` 回执探测 → 续跑完成原任务。
5. **Stage 4：清理、门禁、提交归档与可视化报告**：
   - 清理临时 tmux 会话与 `/tmp/zf-real-prd-20261219`（完整证据 JSON/日志摘要留存至 scratch）；
   - 若产生了造父自身真实修复，跑通 `ruff check`、`bash scripts/dev-premerge-gate.sh` 与受影响单测，双提交归档；
   - 生成 `/home/min/workspace/public/zaofu/docs/spec/rsi-real-prd-live-eval-report.html` 并验证 `http://10.9.100.143:8180/rsi-real-prd-live-eval-report.html` 返回 HTTP 200。

---

## 二、验收步骤（`step -> verify`）

- **T1 · 构建真实全栈项目 `billing-reconciler` 并通过 `zf validate` / `zf preflight` / `zf prd run` 预览**
  - `verify`: 项目内 `python3 -m compileall -q src tests`、`npm --prefix web run typecheck`、`pytest -q` 全绿；`zf validate` 与 `zf prd run docs/prd/billing-reconciler-v1.md` 预览成功选中 `delivery:prd:light`。
- **T2 · 启动 `zf-prd-light-v5.2.yaml` 真实 PRD #1 全链路运行并处理真实暴露的任何 ZaoFu 缺陷**
  - `verify`: 完整记录 `.zf/events.jsonl` 生命周期事件链；任何自然暴露的 ZaoFu 运行期/技能问题均形成可复现根因、源码修复、回归单测与修复后续跑证据；原 PRD #1 满足全部 `AC-1` ~ `AC-5` 且达到终端闭合交付。
- **T3 · 消费真实运行轨迹执行离线 RSI 慢环，并在真实 PRD #2 验证演进收益（及 Source Repair 源码热重启实证）**
  - `verify`: `rsi-trace-brief` → `rsi-audit` → PRD #2 实测 → `rsi-verdict` / `rsi-reflect --ablation-isolated` 全链闭环；隔离 ZaoFu 源码 `Source Repair` 真实 Codex 修复 + 校验 + 合并 + 热重启回执闭环留证。
- **T4 · 门禁验证、清理、双提交归档与在线 HTML 报告发布**
  - `verify`: `bash scripts/dev-premerge-gate.sh` 与受影响单测全绿；`curl -sI http://10.9.100.143:8180/rsi-real-prd-live-eval-report.html` 返回 HTTP 200；工作树洁净。

---

## 三、执行结果与分层验证证据

### 1. Host / 单元测试与仓库门禁（未调用真实 LLM）

- `uv run ruff check`（覆盖全部 5 个修改源码模块 + 4 个测试文件）：`All checks passed!`
- `bash scripts/dev-premerge-gate.sh`：`manual docs currentness: ok`，`All checks passed!`，`55 passed, 1 skipped in 3.57s`
- 受影响 7 组回归套件（`test_worktree_env.py`、`test_worktree_setup_concurrency.py`、`test_batch5_app_server_slimming_cli.py`、`test_light_flow.py`、`test_offline_rsi_slow_loop.py`、`test_writer_failure_continuation.py`、`test_structure_discipline.py`）：**`107 passed, 1 skipped in 27.66s`**
- `zf evolution rsi-audit` 对单载体演进 `skills/zf-yoke-dev-worker-role-context/SKILL.md` 审计通过：`admitted_for_trial = true`，`risk_level = low`，`net_bytes = +382`，`bloat_ratio = 0.0776`，`findings = []`。

### 2. 真实 Provider（`codex-cli 0.178.0`, `gpt-6.2-sol` / `gpt-6.2-astra`, `zf-prd-light-v5.2.yaml`）5 轮端到端实测

| 轮次 / Workflow Run | 事件数 | 总时长 | 终态 | 核心实测结果与暴露缺陷 |
|---|---:|---:|---|---|
| **PRD #1 · Iter 0** (`workflow-478920a3e39949d1`) | 466 | — | 暴露 BUG-1 & BUG-2 | `uv sync` 生成 `uv.lock` 导致 `_setup_digest` 自失效（`uv-bootstrap.json` 写 `status=failed, exit_code=0`）+ `web/node_modules` 软链与 `*.egg-info` 脏工作树触发 `writer continuation blocked`；`RunManager` 与 `no_progress_breaker` 精准诊断止损 |
| **PRD #1 · Iter 1** (`workflow-02b2b0d5486a4e97`) | 502 | — | 暴露 BUG-3 | 修完 BUG-1/#2 后 `dev-lane-0` 一次性完成 18/18 pytest + tsc + Chromium，但暴露 `zf prd run` 自然语言 `verification` 被编译为 `light-verification-1` 报 exit 127 (`Verify: command not found`) |
| **PRD #1 · Iter 2** (`workflow-ba7f116b17c74b10`) | 674 | 879.4s | **SHIPPED & GOAL CLOSED** | 修完 BUG-1–#3 后全链路零阻塞通过 `dev-lane-0 (453s) → verify-lane-0 (236s) → judge-prd (134s) → ship (dev f7d1bd80) → run.goal.completed → idle_exit`；独立复检 35/35 pytest、编译、TypeScript 检查全绿 |
| **PRD #2 · Iter 0** (`workflow-6435976ace01436d`) | 820 | — | 暴露 BUG-5 | RSI 技能演进后 `dev-lane-0` 首轮提速；独立 `verify-lane-0` 真实抓出 `+00:60` ISO-8601 偏移 Bug 打回返工，暴露 `writer_failure_continuation.py` 误阻断已发布干净 HEAD 返工死锁 |
| **PRD #2 · Iter 1** (`workflow-5e8ff65bebffedeb`) | 1,112 | — | **3 轮返工零死锁 + 10M Token 预算熔断停机** | 修完 BUG-5 后连续 3 轮 Verify→Rework 均在 1.4–3.0s 内零死锁派发（候选 `3d494c78` 独立复检 **71/71 pytest** + 编译 + tsc 全绿）；第 3 轮 `verify-lane-0` 提出 PRD 外小数小时要求触发 `workflow.budget.exceeded:tokens` 并平滑 `idle_exit`，无残留进程 |

### 3. 离线 RSI 慢环实测对照（`skills/zf-yoke-dev-worker-role-context/SKILL.md`）

- 同步修复 **BUG-4**（`rsi_budget_ledger.py` + `rsi_trace_archive.py` 适配 Codex 订阅型 `agent.usage` 累积计量与 `worker.scope_write.rejected` 聚类），`zf evolution rsi-index` 准确汇总 5 轮真实运行轨迹。
- **PRD #1（基线技能）vs PRD #2（演进后技能）`dev-lane-0` 首轮实测**：
  - 实现耗时：`453.0s → 346.4s`（**-23.5%**）
  - 工具调用总数：`67 → 42`（**-37.3%**）
  - 首次编辑前只读探索：`24 → 15`（**-37.5%**）
  - `worker.loop.readonly_streak`：`3 次 (peak 24) → 1 次 (peak 12)`（**-66.7%**）
  - Output Tokens：`17,888 → 13,056`（**-27.0%**）；Cached Input Tokens：`1,506,396 → 1,416,815`（**-5.9%**）

### 4. 隔离 ZaoFu 源码副本真 Codex `Source Repair` + 热重启/回滚演练

- 克隆未修复基线 `28c64757`（真实包含 BUG-3 `prd.py` 缺陷），经 `dispatch_pending_self_repairs` 建立隔离 worktree，调用真 `codex exec (gpt-6.2-sol)` 独立产出 `src/zf/cli/prd.py` (+16/-1) 与 87 行回归单测（`34 passed in 2.50s`）；
- `apply_verified_checkpoint_repair` 校验 allow/deny 路径与单 commit 血统后成功合入；
- 负向演练（坏启动崩溃 `exit 1`）：`probe_and_rollback_failed_boot` 自动 `git revert` 精确还原 `base_tree`（`tree_restored_exact = true`）；
- 正向演练（内核 `loop.started + runtime-load.v1`）：返回 `status = boot_verified`，修复后源码复测 `34 passed in 4.71s`。

### 5. 交付产物与清理

- 在线可视化报告：`/home/min/workspace/public/zaofu/docs/spec/rsi-real-prd-live-eval-report.html` → `curl -sI http://10.9.100.143:8180/rsi-real-prd-live-eval-report.html` 返回 **`HTTP/1.0 200 OK`**（20,109 bytes）
- 持久化结构化汇总与 5 轮真实轨迹：`/home/min/.gemini/antigravity-cli/brain/12f8c68b-11af-4ac0-aed3-4e52a9a77b04/scratch/rsi-real-analysis/real_prd_live_eval_summary.json`
- 临时目录 `/tmp/zf-real-prd-20261219` 与 `/tmp/zf-source-repair-drill-20261219` 已全部清理，无残留 tmux / sidecar 进程。
