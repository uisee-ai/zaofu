# ZaoFu 系统性 RSI 评估基座、真实多题体检与 Phase-2 精准加固实施单

> 状态: active
> 基线提交: `565b2ac2` (`wip/agy-20261218-workflow-recovery-rsi`, 基于 `dev_nightly_1217` `df4fbbc2`)
> 工作分支 / Worktree: `wip/agy-20261218-workflow-recovery-rsi` (`/home/min/workspace/public/zaofu-worktrees/workflow-recovery-rsi-20261218`)
> 授权范围: 执行系统性 RSI 评估与演进闭环 1–3：(1) 固化评估方法论与工具（分层贝叶斯判决 + Layer 0 尺子防篡改/防泄露自检 + Layer 1 六类混沌故障注入矩阵）；(2) 构建 8 题跨场景密封基准集并跑通真实 Codex Tier-2 配对体检（Baseline vs Phase-1 RSI）；(3) 基于体检瓶颈精准落地 Phase-2 改进（Compaction 断点续接 Hook + `SurfaceSpec` 五载体静态编译预检 + `INV×DOM`/试前门禁/保守归因蒸馏），并用完全相同的密封基准与统计裁判复测验证增量，最终生成 HTML 评估报告发布至 `http://10.9.100.143:8180/`。

---

## 一、核心目标（Goals）

1. **立住可信的统计学与防作弊尺子（Step 1）**：
   - 消除 `rsi_pareto.py` 纯点估计与小样本 Winner's Curse 盲区，引入零依赖分层贝叶斯置信分级（`clear ≥95%` / `leaning ≥80%` / `too_close` / `cheaper_within_margin`）、同族变体联合效应、配对中位数成本比、`Zero-token crash guard` 与 `Judge None ≠ 0`。
   - 落地 Layer 0 尺子自检引擎：独立防篡改代码校验（禁用系统 git 配置/hooks、读基线 `.gitignore`、清理嵌套 `.git` 与 `__pycache__`、符号链接安全还原、金丝雀防泄露、Agent 超时/126/127 计 0 分）、四联冻结预检（`start/nop`、`reference/oracle`、`shadow-imports`、`hide` 四类隐藏攻击 + 并发失败自动单跑复核），以及评测泄露绊线（`assert_no_leak_paths` + `assert_no_grader_verdicts`）。
   - 落地 Layer 1 六类长程混沌故障注入测试矩阵，确保 Fast-Loop 自恢复在压缩、抖动/0-token 崩溃、工具死循环、中途强杀、预算撞墙、越权伪完成下 100% 有界收口且零权威状态污染。
2. **用真实多题密封基准做一次“不掺水”的 Tier-2 体检（Step 2）**：
   - 构建 **8 道真实多文件/长程 Python 工程任务**（5 道 `dev` + 3 道 `holdout`，含跨类型护栏题，覆盖多文件 Bugfix、跨模块新特性、长程遗留重构、边界/格式化与配置排障）。
   - 8/8 题目全部先通过 Layer 0 四联冻结预检后再冻结。
   - 在真实 Codex CLI 上运行 **Baseline vs Phase-1 RSI** 配对多轮对比（8 题 × `k=2` 独立 trial = 16 次真实运行/组），并同口径对比等算力 `Best-of-2` 基线，输出带分层贝叶斯后验、三层质量（`Solved` / `Merge-ready` / `Trustworthy`）、中位数耗时/Token 比、`Trigger Fire Rate` 与失败根因的体检报告。
3. **按体检报告暴露的真实瓶颈实施 Phase-2 精准改进并同尺子复测（Step 3）**：
   - 落地 **Compaction 断点续接 Hook**（`PreCompact` 保留锚点 + `SessionStart(compact)` / `worker.context.postcompact` 自动回注 `Active task`、State Packet、contract 范围与必读纪律，零破坏既有 Codex 5 事件哈希契约）。
   - 落地 **`SurfaceSpec` 五载体静态编译预检与成本阶梯**（`Always-on 硬上限` / `Skill + 触发行` / `Script py_compile + 引用完整性` / `Subagent` / `Hook schema` + 候选多样性 line-Jaccard + 防泄露阻断），接入 `rsi_regularizer.py` 与 `zf evolution rsi-audit`。
   - 落地 **离线 `INV×DOM` 正交提案与试跑前四问门禁（`Plan/Challenge/Fires/Detectable`）+ 保守归因蒸馏（默认 `confounded` / 无因果证据输出 `NO_ENTRY`）**，仅基于 Step 2 的 5 道 Dev 轨迹生成 Phase-2 演进候选。
   - 用**同一套 8 题冻结基准 + 同一防篡改验证器 + 同一贝叶斯裁判**重跑 **Phase-2 RSI（8 题 × `k=2` = 16 次真实运行）** 及一次真实 Codex Compaction 断点续接实测，诚实量化 Phase-2 相对 Baseline 与 Phase-1 的真实增量与局限。

---

## 二、任务拆解与验收步骤（`step -> verify: check`）

### Step 1：评估与混沌压测基座（Runtime + CLI + Tests）

- **T1.1 · 零依赖分层贝叶斯判决与三层质量引擎**（`src/zf/runtime/rsi_verdict.py` + 接入 `rsi_pareto.py`、`rsi_cli_actions.py`）
  - `step`: 实现分层贝叶斯 Logistic 网格积分模型（`mu`, `tau`, per-task `alpha`），支持 `clear / leaning / too_close / cheaper_within_margin` 分级、小样本告警（`<10` 不背书 within-margin、`<3` 告警）、同族变体联合效应、中位数成本/耗时/Token 比率、`Zero-token crash guard`、`Judge None ≠ 0`、`Solved / Merge-ready(min) / Trustworthy` 聚合；新增 `zf evolution rsi-verdict` CLI 命令并接入 `rsi_pareto.py`。
  - `verify`: `uv run pytest tests/test_rsi_verdict_and_controls.py -q --no-cov` 覆盖清晰胜出、噪声平局、小样本护栏、0-token 崩溃过滤、Judge None 隔离、同族变体防 Winner's Curse 及 CLI 端到端调用。

- **T1.2 · Layer 0 尺子防篡改验证器、四联冻结预检与评测防泄露绊线**（`src/zf/runtime/rsi_eval_controls.py` + 接入 `rsi_cli_actions.py`）
  - `step`: 实现隔离防篡改校验器（独立 git 索引 + start-commit `.gitignore` + 清除嵌套 `.git` / `__pycache__` + 符号链接安全还原 + canary 秘钥检查 + 126/127/超时判 0 分）、四联冻结预检（`start/nop`、`reference/oracle`、`shadow-imports` AST 影子模块、`hide` 四类隐藏攻击 + 并发失败自动单跑复核）、以及 `assert_no_leak_paths` / `assert_no_grader_verdicts` 泄露绊线；新增 `zf evolution rsi-controls` CLI 命令。
  - `verify`: `uv run pytest tests/test_rsi_verdict_and_controls.py -q --no-cov` 验证正常任务 4 联全过，故意构造坏题（start 误过、shadow-import 绕过、nested-repo 隐藏违规、grader verdict 泄露）全部 fail-closed 拦截。

- **T1.3 · Layer 1 六类长程混沌故障注入压测套件**（`tests/test_rsi_chaos_suite.py`）
  - `step`: 编写确定性 6 类故障注入测试：① 上下文压缩前/后断点续接；② Provider 异常 + Zero-token 崩溃分类与退避；③ 工具重复调用与只读空转熔断（含只读角色免误报）；④ 中途强杀与事件/投影原子恢复 + 重复 `run_id` 拦截；⑤ 预算硬上限 fail-closed 停机；⑥ Worker 无证据自宣完成 & 越界写受保护路径拦截。
  - `verify`: `uv run pytest tests/test_rsi_chaos_suite.py -q --no-cov` 全部通过且 0 权威状态污染。

### Step 2：8 题跨场景密封基准构建与真实 Tier-2 配对体检

- **T2.1 · 构建并冻结 8 道跨场景多文件工程基准题**（隔离运行于 `/tmp/zf-rsi-eval-p2-20261219/`）
  - `step`: 构建 5 道 `dev` 题（`D1` 多文件解析/边界 Bugfix、`D2` 跨模块特性+契约测试、`D3` 遗留模块重构+CLI 兼容、`D4` 配置校验与并发状态排障、`D5` 报表聚合+静态格式/Scope 严格约束）+ 3 道 `holdout` 题（`H1` 多文件财务/精度 Bugfix、`H2` 多模块工作流特性+隐藏边界测试、`H3` 跨类型护栏题：轻量 CLI 工具增量修复+严禁修改无关文件）；每题均含可见测试、隐藏对抗测试、受保护路径、格式化/lint 规则、金丝雀防泄露检查与参考解。
  - `verify`: 全部 8 道题执行 `zf evolution rsi-controls`（`start/nop` + `reference/oracle` + `shadow-imports` + `hide` 红队），要求 **8/8 全部 PASS** 后再锁定哈希冻结。

- **T2.2 · 运行真实 Codex Tier-2 配对体检（Baseline vs Phase-1 RSI）**
  - `step`: 针对冻结后的 8 题基准，分别用 **Arm A (`Baseline`)** 与 **Arm B (`Phase-1 RSI`, 复用 Phase-1 产出的精简策略)** 在隔离环境并行调用真实 Codex CLI 跑 `k=2` 次独立配对 trial（每组 16 次真实运行，共 32 次），同时计算等算力 `Best-of-2` 对照；用防篡改验证器逐次评估 `Solved` / `Merge-ready` / `Trustworthy` / 耗时 / Token / `Trigger Fire Rate`，并调用 `zf evolution rsi-verdict` 产出真实体检报告（保存至结构化 JSON）。
  - `verify`: 0 未分类崩溃；泄露绊线 0 触发；输出完整 `Dev (5题×2)`、`Holdout (3题×2)` 及 `All (8题×2)` 的分层贝叶斯判决与具体失败根因归类。

### Step 3：Phase-2 精准改进落地、同尺子复测与报告交付

- **T3.1 · Compaction 断点续接 Hook**（`src/zf/runtime/compaction_continuity.py` + 接入 `src/zf/cli/hook_recv.py`、`src/zf/cli/start.py`、`src/zf/core/events/known_types.py`）
  - `step`: 在 `compaction_continuity.py` 实现 `build_precompact_guidance` 与 `build_postcompact_resume_payload`（从 State Packet / TaskStore / active dispatch 抽取 `Active task`、contract 范围、当前阶段、必需下一事件与防漂移清单）；接入 `hook_recv.py` 在 `worker.context.precompact` 与 `SessionStart(source="compact")`（涵盖 `codex.hook.session_start` 与 Claude `SessionStart`）输出非阻塞标准 JSON `additionalContext`，同时保持既有 Codex 5 事件 `CODEX_HOOK_EVENTS` 哈希零改动。
  - `verify`: `uv run pytest tests/test_compaction_continuity.py tests/test_precompact_snapshot_requested.py tests/test_codex_hook_settings.py tests/test_hook_recv.py -q --no-cov` 全绿；再跑一次真实 Codex hook 实测确认压缩/会话启动链路可观测触发。

- **T3.2 · `SurfaceSpec` 五载体静态编译预检与 `INV×DOM`/试前门禁/保守归因蒸馏**（`src/zf/runtime/rsi_surface.py`、`src/zf/runtime/rsi_proposals.py` + 接入 `rsi_regularizer.py`、`rsi_cli_actions.py`）
  - `step`: 实现 `SurfaceSpec`（Codex/Claude 可编辑表面契约：Always-on 8,000 字符硬上限、Skill frontmatter + Always-on 触发行、Python 脚本 `compile()` + 引用完整性、`.codex/hooks.json` schema、候选多样性 line-Jaccard、评测防泄露扫描）；实现试前四问门禁（`Plan/Challenge/Fires/Detectable`）与保守归因蒸馏（`helped/hurt/no_observed_effect/confounded`，默认 `confounded`，无独立证据输出 `NO_ENTRY`）；全部接入 `zf evolution rsi-audit` 与新增 `zf evolution rsi-reflect`。
  - `verify`: `uv run pytest tests/test_rsi_surface_and_proposals.py tests/test_offline_rsi_slow_loop.py tests/test_structure_discipline.py -q --no-cov` 全绿（含 I31 无孤儿模块与 1000 行上限校验）。

- **T3.3 · 基于 Step 2 Dev 体检证据生成 Phase-2 RSI 候选并用同一 8 题基准复测**
  - `step`: 仅向离线 RSI Proposer 暴露 Step 2 的 5 道 Dev 轨迹（通过 `assert_no_leak_paths` + `assert_no_grader_verdicts` 强校验确认 0 Holdout/Grader 泄露），按 `INV×DOM` 正交策略 + `SurfaceSpec` 静态编译预检 + `Fires/Detectable` 四问门禁生成 **Arm C (`Phase-2 RSI`)**；在完全相同的 8 题冻结基准上跑 `k=2` 独立配对 trial（16 次真实运行），用 `zf evolution rsi-verdict` 输出 `Phase-2 vs Baseline` 与 `Phase-2 vs Phase-1` 的分层贝叶斯判决，并用 `zf evolution rsi-reflect` 产出保守归因卡。
  - `verify`: 完整记录 Dev / Holdout / Guardrail、三层指标、贝叶斯后验置信等级、中位数耗时/Token 比、`Trigger Fire Rate`、Compaction 续接实测与诚实局限；清理 `/tmp/zf-rsi-eval-p2-*` 临时目录。

- **T3.4 · 全量回归门禁、独立提交与 HTML 报告发布**
  - `step`: 跑 `python scripts/dev-verify.py run --base 565b2ac2`、`bash scripts/dev-premerge-gate.sh`、`uv run ruff check`；提交实现 commit；更新本任务单为 `done` 移入 `tasks/done/` 并单独提交归档；生成可视化 HTML 报告至 `/home/min/workspace/public/zaofu/docs/spec/rsi-systematic-eval-report.html`。
  - `verify`: `curl -I http://10.9.100.143:8180/rsi-systematic-eval-report.html` 返回 `HTTP/1.0 200 OK` 或 `HTTP/1.1 200 OK`，页面数据与实测 JSON 严格一致。

---

## 三、预期实现结果与交付物（Expected Deliverables）

| 交付类别 | 预期产出 | 验收标准 |
|---|---|---|
| **评估与防作弊引擎** | `src/zf/runtime/rsi_verdict.py`、`src/zf/runtime/rsi_eval_controls.py`（接入 `rsi_pareto.py` / `rsi_cli_actions.py`） | 零第三方依赖；贝叶斯后验分级 + 四联红队预检 + 防泄露绊线全有调用方与单测 |
| **Phase-2 精准加固** | `src/zf/runtime/compaction_continuity.py`、`src/zf/runtime/rsi_surface.py`、`src/zf/runtime/rsi_proposals.py`（接入 `hook_recv.py` / `start.py` / `rsi_regularizer.py` / `rsi_cli_actions.py`） | I31 零孤儿模块、单文件 <800 行、既有 Codex 5 事件 hook 哈希零漂移、全部结构纪律与门禁通过 |
| **混沌与契约测试** | `tests/test_rsi_verdict_and_controls.py`、`tests/test_rsi_chaos_suite.py`、`tests/test_compaction_continuity.py`、`tests/test_rsi_surface_and_proposals.py` | 100% 确定性通过，覆盖 6 类混沌故障注入与正反例 |
| **真实多题配对实测** | 8 题（5 Dev + 3 Holdout）× 3 Arms（Baseline / Phase-1 / Phase-2）× `k=2` = 48 次真实 Codex 试验 + 8×6=48 次 Layer 0 控制校验 + 1 次真实 Compaction 演练 | 全部数据落盘可审计，明确区分 Host/Mock 与 Real Provider，诚实报告小样本告警与未决边界 |
| **在线可视化报告** | `/home/min/workspace/public/zaofu/docs/spec/rsi-systematic-eval-report.html` | 可通过 `http://10.9.100.143:8180/rsi-systematic-eval-report.html` 正常访问（HTTP 200） |
