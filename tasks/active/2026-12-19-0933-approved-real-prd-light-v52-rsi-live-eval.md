# 基于 `zf-prd-light-v5.2.yaml` 的真实 PRD 端到端交付、自修复与 RSI 迭代实测实施单

> 状态: active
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
