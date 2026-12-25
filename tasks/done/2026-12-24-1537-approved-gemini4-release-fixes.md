# Gemini 4 发布前 Batch 1 + Batch 2 缺陷修复与实景复测

> 状态: done
> 实现 commit: 1548c69d fix: resolve Gemini 4 release blockers across Task Pipeline, Channel, tmux reaper, Ship, and EventLog
> 分支: `wip/agy-20261224-gemini4-release-fixes`（基于 `dev_nightly_1220` @ `a63e978c`）
> 授权范围: 用户明确授权执行发布评估报告中建议的 Batch 1 与 Batch 2 全部修复，并在修复完成后重跑真实 Gemini 4 任务场景验证。

## 验收步骤

### Batch 1：P0 + 核心 P1 阻断项
1. **Task Pipeline v4 `waiting_for_worker_exit` 死锁（#1 P0）**
   - `step`: 在 [src/zf/runtime/task_workspace_handoff.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/task_workspace_handoff.py) 中，对 `supports_hooks=False`（如 `antigravity`）且已完成 `call_result_admitted` 结算、无活跃 attempt/operation 且 worker 状态已为 `idle` 的前序阶段，允许可控挂起释放工作区；同时保留有 hook/session-tailer 的 provider（如 Codex/Claude）等待 `provider.turn.closed` 的既有约束。
   - `verify: check`: 单元测试验证 `antigravity` 前序结算后自动挂起并解除 `waiting_for_worker_exit` 阻塞，Codex/Claude 在未收到 `provider.turn.closed` 时仍保持等待；真实 Gemini 4 2-lane PRD Fanout v5.2 (`case6-prd-fanout`) 成功跨过 `impl → verify`。
2. **PRD UI 测试脚本 `tests/e2e/prd_ui/run.py` 误杀宿主机 tmux（#2 P0）**
   - `step`: 在 [tests/e2e/prd_ui/run.py](file:///home/min/workspace/public/zaofu/tests/e2e/prd_ui/run.py) `prepare()` 中移除 `TMUX` / `TMUX_PANE`，且清理阶段只对本次 `root / "tmux"` 下的私有 socket 执行 `tmux -S <sock> kill-server`，禁止裸调 `tmux kill-server`。
   - `verify: check`: 单元测试验证即使宿主环境含 `TMUX`/`TMUX_PANE`，`prepare()` 剥离该变量且清理只操作隔离目录内 socket。
3. **隔离 `TMUX_TMPDIR` 崩溃重启自砖（#3 P1）**
   - `step`: 在 [src/zf/runtime/tmux_socket.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/tmux_socket.py) `reap_orphaned_tmux_server()` 中，当 `socket_dir` 等于当前 `TMUX_TMPDIR` 时不调用 `socket_dir.rmdir()`。
   - `verify: check`: `test_batch6_private_tmux_socket.py` 新增断言验证 `TMUX_TMPDIR` 目录保留，随后 `tmux_env()` 可正常启动；真实 Gemini 4 `l3-crash-recovery`（无 `.keep` 规避）重启成功并收敛到 `run.goal.completed`。
4. **无 worktree / `cwd=None` 时 `antigravity` 文件夹信任弹窗阻塞（#4 P1）**
   - `step`: 在 [src/zf/runtime/transport.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/transport.py) 启动 provider 时，当 `cwd is None` 回退传 `self.project_root`（或当前工作目录）给 `prepare_provider_launch_argv()`，使 `agy` 始终注入 `--settings {"trustedWorkspaces":[...]}`。
   - `verify: check`: 单元测试覆盖 `cwd=None` 场景自动注入 `trustedWorkspaces`；真实 Gemini 4 `case3-general`（`workdirs.enabled: false`）与 `case5-research`（`workdirs.enabled: false`）不再触发 `provider_trust_interactive`。
5. **Research Fanout 无限激活重试风暴（#5 P1）与 `needs_rework` 误判失败（#6 P1）**
   - `step`:
     - 在 fanout synth 聚合入口（[src/zf/runtime/orchestrator_fanout.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/orchestrator_fanout.py)）中，若全部 reader 子项失败且无有效报告，直接以失败终结不再无意义派发 synth；
     - 在 [src/zf/runtime/plan_synth_runtime.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/plan_synth_runtime.py)（借助紧凑 helper 保持行数合规）中，对 `interactive_prompt_marker` 延迟派发施加有界重试上限与熔断终结；
     - 对 Research fanout（`research.fanout.completed` / `research.adaptive.completed`），当 synth 报告通过契约校验时，无论 `recommendation` 为 `approve` / `needs_rework` / `reject` / `abstain`，均视为 Research 执行完成（发布 `research.fanout.completed` 与研究报告产物），并在载荷中保留原始 `recommendation`。
   - `verify: check`: 单元测试覆盖上述 3 种场景；真实 Gemini 4 `case5-research`（无 worktree）与 `case5b-research-wt` 均干净完成并发布 `research_report`。
6. **`cost.usage.blackout` 按 `supports_usage_reader_workflow` 豁免（#10 P2）**
   - `step`: 在 [src/zf/runtime/tick_services.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/tick_services.py) `_emit_cost_blackout_if_needed()` 中识别当前活跃派发角色/run 的 provider 能力；若相关 provider 均不支持 `supports_usage_reader_workflow`，跳过误报 `cost.usage.blackout`。
   - `verify: check`: `test_cost_blackout_watchdog.py` 新增 `antigravity` 豁免与 `codex`/`claude-code` 仍报警的双向单测；真实 Gemini 4 复测中 `cost.usage.blackout == 0`。

### Batch 2：Channel 接入、Ship 安全、`EventIndex` 跨进程刷新与安全加固
7. **Channel 接入 `antigravity` / Gemini 4（#7 P1）**
   - `step`: 在 [src/zf/runtime/channel_adapter.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/channel_adapter.py) 与 [src/zf/web/channel_setup_plan.py](file:///home/min/workspace/public/zaofu/src/zf/web/channel_setup_plan.py) 中打通 `antigravity` / `antigravity-headless`（`AcpHeadlessBackend("antigravity")`）模型继承与自动回复派发。
   - `verify: check`: 单元测试验证 `normalize_channel_setup_submit_payload` 继承 `antigravity-headless` 模型且 `dispatch_pending_replies` 正确调用 `antigravity-headless` 适配器；真实 Gemini 4 Channel 回复端到端成功。
8. **`ShipService` 回滚安全与子进程超时（#8 P1）**
   - `step`: 在 [src/zf/runtime/ship.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/ship.py) 中移除对主工作区无差别的 `git clean -fd`（仅清理本次 ship 期间新增的未跟踪文件，绝不删除预存 `.env.local` 等用户文件），并在 [src/zf/runtime/ship.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/ship.py) 与 [src/zf/runtime/ship_worktree.py](file:///home/min/workspace/public/zaofu/src/zf/runtime/ship_worktree.py) 为 `ship_final_command` 子进程添加超时保护；新配置模板/默认值保持与现有测试契约兼容。
   - `verify: check`: `test_ship.py` 全部通过并新增回归测试确认失败回滚保留 `.env.local` 与本地笔记、超时命令被阻断。
9. **`EventIndex` 跨进程陈旧读修复（#9 P1）**
   - `step`: 在 [src/zf/core/events/log.py](file:///home/min/workspace/public/zaofu/src/zf/core/events/log.py) 与 [src/zf/core/events/writer.py](file:///home/min/workspace/public/zaofu/src/zf/core/events/writer.py) 中记录 `EventIndex` 同步时的 `events.jsonl` 文件签名（`st_dev, st_ino, st_size, st_mtime_ns`），当检测到跨进程追加或启用签名验签时绕过陈旧内存索引直接回退至最新事件流。
   - `verify: check`: 单元测试复现跨进程追加后长驻 `EventLog.events_for_task()`、`query(task_id=...)` 与 `EventWriter._latest_task_event()` 均立即可见最新事件。
10. **安全与一致性加固（#11 P2）**
    - `step`:
      - [src/zf/web/server.py](file:///home/min/workspace/public/zaofu/src/zf/web/server.py) & [src/zf/integrations/controller/access.py](file:///home/min/workspace/public/zaofu/src/zf/integrations/controller/access.py)：`create_app(..., read_only=True, local_account=None)` 时对所有受控写接口返回 403；令牌比较改用 `secrets.compare_digest`（保持 `server.py` ≤ 9320 行）。
      - [src/zf/core/events/writer.py](file:///home/min/workspace/public/zaofu/src/zf/core/events/writer.py)：`append(..., expected_offset=...)` 在 `blocking` schema 模式下同样透传 `expected_offset` 校验，不丢失 CAS。
      - [src/zf/core/config/lkg.py](file:///home/min/workspace/public/zaofu/src/zf/core/config/lkg.py)：`infer_state_dir()` 支持 v1 / 多文档 `zf.yaml` 的 `spec.project.state_dir`。
      - [src/zf/web/main_bot_file_preview.py](file:///home/min/workspace/public/zaofu/src/zf/web/main_bot_file_preview.py)：`_check()` 统一 resolve `root` 与 `state` 防止符号链接根路径绕过 `state_dir` 拦截。
      - [src/zf/core/verification/event_schema.py](file:///home/min/workspace/public/zaofu/src/zf/core/verification/event_schema.py)：`non_empty` 同时拦截纯空白字符串与空 `dict`。
      - Feishu 侧 `EventLog` 读取入口统一走签名感知辅助函数（按项目 `zf.yaml` 加载 `EventSigner`），不接受伪造未签名事件。
    - `verify: check`: 针对每项补齐单测，执行 `scripts/dev-verify.py`、`tests/test_structure_discipline.py`、`bash scripts/workflow-release-gate.sh` 与 `bash scripts/dev-premerge-gate.sh`。
11. **真实 Gemini 4 实景复测与收尾（按用户聚焦范围）**
    - `step`: 按用户明确指示跳过即将废弃的 `refactor` / `general` / `research` 真实运行，聚焦在隔离 `/tmp/zf-qual-g4-retest-*`（`env -u TMUX -u TMUX_PANE` + 私有 socket）验证核心上线面：
      1. **Main Agent + Channel**（真实 `antigravity-headless` ACP + `gemini-4-neon-high` 多轮续聊 + Channel 模型继承与真实回复）；
      2. **PRD Full (`zf-prd-v5.2.yaml` / 2-lane Task Pipeline v4)**（重点复测原 100% 死锁点 `impl → verify` 交接并跑完端到端黑盒验收）；
      3. **PRD Lite (`zf-prd-light-v5.2.yaml`)**（`ship_candidate` 自动合入 + 保留未跟踪 `.env.local` + 黑盒验收）；
      4. **Issue (`zf-issue-v5.2.yaml`)**（正常全链路 + 无 `.keep` 规避的 SIGKILL 崩溃自动重启恢复演练）；
      验收后彻底清理 `/tmp` 并核验宿主机 tmux 与 git 状态。
    - `verify: check`: 所有聚焦复测场景通过独立黑盒与事件契约校验，0 死锁、0 信任弹窗、0 `cost.usage.blackout`、崩溃重启不删 `TMUX_TMPDIR`；完成实现提交与任务归档提交。

## 验证证据

### 确定性门禁与回归测试（基线 `dev_nightly_1220` @ `a63e978c`）
- `ruff check src/ tests/e2e/prd_ui/run.py tests/test_gemini4_release_batch_fixes.py`：All checks passed
- `.venv/bin/pytest -q --no-cov tests/test_gemini4_release_batch_fixes.py tests/test_structure_discipline.py`：`37 passed, 1 skipped`（19 条新增回归测试 + 全部结构/行数上限门禁通过）
- 受影响 18 组模块全跑（含 `tmux_socket`、`cost_blackout`、`synth_interactive_deferral`、`research_fanout`、`ship`、`landing_pipeline`、`event_signing`、`event_schema`、`channel_*`、`task_pipeline*`、`feishu*`）：`1,113 passed`（零回归）
- `bash scripts/workflow-release-gate.sh`：`205 passed` + `manual-docs.py check` ok + `ruff check` ok + `55 sentinel passed, 1 skipped`
- `bash scripts/dev-premerge-gate.sh`：`manual-docs.py check` ok + `ruff check` ok + `55 sentinel passed, 1 skipped`

### 真实 Gemini 4 聚焦复测（`antigravity` / `antigravity-headless` + `gemini-4-neon-high`，`agy` v1.6.4，隔离 `/tmp/zf-qual-g4-retest-20261224`，已彻底清理）
1. **Main Agent + Channel**：
   - Main Agent ACP Turn 1（12.7s）+ Turn 2 原生续聊（15.5s，同 session ID `02240b10-…`）均精准定位并给出 1 行修复；
   - Channel 模型继承自动覆盖全部 6 角色为 `backend: antigravity, model: gemini-4-neon-high`；真实 `AcpHeadlessBackend("antigravity")` 22.3s 完成代码核查并回写频道回复（`completed=['reply-c86abc464b459e00']`, `failed=[]`）。
2. **PRD Full (`zf-prd-v5.2.yaml` / 2-lane Task Pipeline v4)**：
   - 3 个任务（`TASK-STORE`、`TASK-RENDER`、Wave 2 `TASK-INTEGRATE`）全部完成 `dev.build.done` 与 `impl.self_check.completed`；`impl → verify` 移交 **3/3 全部畅通（0 次 `waiting_for_worker_exit` 死锁）**，`role.lifecycle.suspended: 7`，`integration.queue.integrated: 2`；
   - 自动产出候选分支 `candidate/PRD-WORKFLOW-60295A4CA567DB92`，独立黑盒验证 **`BLACKBOX_PASSED: OK`**；`cost.usage.blackout == 0`、0 schema 违规、0 silent stall（在 Wave 2 `TASK-INTEGRATE` `verify` 阶段达 1200s 压测限时）。
3. **PRD Lite (`zf-prd-light-v5.2.yaml` + `ship_candidate`)**（`8m 45s`）：
   - 全链路通关：`run.goal.completed` + `ship.completed` + `run.delivery.settled` + `judge.passed` + `test.passed` + tag `pdd/workflow-e6f1c4d11668da4b-final` 落入 `dev`；
   - 独立黑盒（`checked_ref: dev`）**`BLACKBOX_PASSED: OK`**；预存未跟踪 `.env.local` 完好保留（`ENV_LOCAL_EXISTS=YES`）；`cost.usage.blackout == 0`、0 schema 违规、0 silent stall。
4. **Issue + 无 `.keep` 规避的 SIGKILL 崩溃重启演练 (`zf-issue-v5.2.yaml`)**（`7m 32s`）：
   - 派发 `fix-lane-0` 后硬杀 `zf start`（SIGKILL）并摧毁私有 tmux，不放 `.keep` 直接二次重启：`tmux_tmpdir_preserved_without_keep: true`、`loop_started_count: 2`、`invoke_count: 1`；
   - 自动执行 `zf_start_boot_reconcile` 重跑 `fix-lane-0 → verify-lane-0 → judge-issue` 至 **`run.goal.completed` + `judge.passed` + `test.passed`**，候选分支 `candidate/workflow-c26337988b13bcc0` 独立黑盒 **`BLACKBOX_PASSED: OK`**，`cost.usage.blackout == 0`。

### 第二轮：真实多模块生产级项目端到端验证（100% Gemini 4，隔离 `/tmp/zf-realcase-g4-20261224`，已安全清理）
1. **Real Case A2 — `TaskHub` Analytics `/stats` + Structured Export CLI（`zf-prd-v5.2.yaml`，双 lane Task Pipeline v4 + 停机断点恢复 + `ship_candidate`）**（`40m 17s` + 断点恢复 `8m 13s`）：
   - 4/4 任务（`T1-PRIORITY-SCHEMA` → Wave 2 并行 `T2-EXPORT-CLI || T3-STATS-API` → `T4-PRODUCT-ASSEMBLY`）全量完成 `dev.build.done → task.handoff.prepared → verify → integrated → task.done → candidate.ready`（`waiting_for_worker_exit == 0`），随后双路 `prd-lanes-verify` 全通过（`verify.child.completed: 2` → `test.passed: 1`）；
   - 在 `flow-discovery` 阶段优雅停机后重新拉起 `zf start`，内核自动检出 `fanout.child.dispatch_lost` 重派 `flow-discovery` → `judge-prd` → **`ship.completed` + `run.delivery.settled` + `judge.passed` + `run.goal.completed`**，自动落盘至 `dev`（`0ffdbef`）+ tag `pdd/PRD-WORKFLOW-3E909D73B40BE4D7-final`（15 files, `+1811/-14`）；
   - 落地 `dev` 独立黑盒（stdlib AST 审计、全量 pytest、SQLite `priority` 兼容迁移、含逗号/引号 CSV & JSONL 导出、CLI `--output`/`--status`、真实 loopback HTTP `/health` & `/stats`）**`BLACKBOX_PASSED: OK`**；`.env.local` 完好保留，`cost.usage.blackout == 0`、`schema_violation == 0`。
2. **Real Case A1 — `TaskHub` Webhook Outbox + HMAC-SHA256 + 死信重试（`zf-prd-v5.2.yaml`，5 任务 4 Wave + 墙钟预算熔断）**（`40m 25s`）：
   - 5/5 任务（Wave 3 并行 `TASK-HTTP-API || TASK-CLI-WEBHOOKS`）全部交付集成至 `candidate.ready`（每次 `impl → verify` 交接仅 `6.5–7.6s`，0 死锁；全程 816 条事件跨 UTC 午夜轮转零错误），产物分支 `candidate/PRD-WORKFLOW-02458BFB428D3585` 独立黑盒（loopback Webhook + HMAC-SHA256 验签 + 500 重试死信 + secret 脱敏 + CLI + 38 pytest）**`BLACKBOX_PASSED: OK`**；
   - 第 `2400.491s` 验证显式配置的墙钟预算精准熔断（`workflow.budget.exceeded → workflow.operation.cancelled x2 → run.goal.blocked → fanout.cancelled → owner.visible_message.requested`）。
3. **Real Case B — `Ledger` SQLite 复式记账并发透支 / 幂等键 / Decimal 精度修复（`zf-issue-v5.2.yaml` + `ship_candidate`）**（`10m 27s`）：
   - `fix-lane-0 → verify-lane-0 → judge-issue → ship_candidate` 一次通关达 **`run.goal.completed` + `judge.passed` + `ship.completed` + `run.delivery.settled`**，自动落盘至 `dev`（`122e403`）+ tag `pdd/workflow-9d45797bf7b8f1c0-final`（4 files, `+464/-33`）；
   - 落地 `dev` 独立黑盒压测（16 线程并发转账零透支、8 线程幂等键并发仅扣一次、冲突载荷拒绝、`100 × 0.10` 精确 `Decimal` 试算平衡）**`BLACKBOX_PASSED: OK`**；`.env.local` 完好保留，`cost.usage.blackout == 0`。
4. **Real Case C — Web API + Main Agent + 权限降级防护 + Preview + HTTP Channel**（`1m 10s`）：
   - `REAL_WEB_MAIN_AGENT_CHANNEL_PASSED: OK`：`bad_tok -> 403`、独立 `read_only=True -> 403`；Main Agent Turn 1 真实修改 `src/tax.py` 与 `public/report.html`（`27.5s`）、Turn 2 原生 resume（`resumed=True`，`9.1s`）、Turn 3 `workspace_writer -> read_only` 触发 `permission_drift=warning` 隔离新会话（`12.3s`）；`PreviewFiles` `css_inlined=True`；HTTP Channel `@arch` 真实 Gemini 4 回复（`17.9s`）；`create-task -> 201`。

### 明确未覆盖项（与用户范围及宿主环境一致）
- 按用户明确要求，跳过已废弃/待废弃的 `refactor` / `general` / `research` 真实运行（对应修复仍由确定性单测覆盖）；
- 宿主机无 `/usr/bin/bwrap` 与 `herdr`，沙箱隔离与 `herdr` 传输未做真实宿主运行。
