> 状态: done — `76625287` chore: enforce ruff check in dev premerge sentinel gate

# 实测核验问题批次修复与回归门禁收口

基于 `dev@baa9e1e3` 隔离实测核验确认的 23 项真实代码缺陷（21 项审计确认 + 2 项实测新发现），在独立开发工作树 `/home/test/workspace/zaofu-verified-audit-fixes`（分支 `wip/agy-20261201-verified-audit-fixes`）按领域拆分为 6 个独立可验证子任务（T01–T06），已全部完成「先写回归用例复现 RED → 最小化外科手术修复 GREEN → 影响闭包与预合并哨兵验证 → 分批显式路径提交」。

## 任务拆分与状态台账

| ID | 批次 | 工作项 | 依赖 | 状态 | 验收指标 (`step -> verify`) | 证据 |
| --- | --- | --- | --- | --- | --- | --- |
| T01 | 1 | 修复 `F821` 未定义符号、`workflow_resume_apply` 顶层循环导入、`catalog.py` 顶层硬依赖 `httpx`、重复字典键及路径/意图匹配缺陷 | — | 已完成 | `ruff check src/ tests/` 零错误 -> verify: `event_run_scope`、3 处 `get_type_hints`、独立进程 `import zf.runtime.workflow_resume_apply`、无 `httpx` 环境导入 `catalog`、`_path_owned` 边界与 `infer_operator_intent` 用例先 RED 后 GREEN | `7f79baef`；初始 6 项真实 RED，修复后 `ruff check src/ tests/` 0 错误，8 个测试文件共 56 项通过 |
| T02 | 1 | 加固 `zf.yaml` 环境变量解析后展开、`--state-dir` 默认加载项目配置、`loop.lock` 先加锁再截断、`EventLog` 签名防篡改缓存与熔断器原子存储 | T01 | 已完成 | 配置、锁与账本回归测试 -> verify: 环境变量注入与注释 `${UNSET}` 不破 YAML、`zf emit --state-dir` 保持签名与 Schema 门禁、并发 `zf start` 不清空 PID、同尺寸篡改与畸形签名被拦截、熔断器并发安全 | `98097179`；初始 6 项真实 RED，修复后含全量 `examples/` 配置校验共 11 个测试文件 241 项通过 |
| T03 | 2 | 剥离验证子进程宿主敏感密钥、增强引号/JSON/Bearer 与流式事件脱敏、拦截 `MemoryStore` 与 `completion_honesty` 路径穿越 | T01 | 已完成 | 安全边界回归测试 -> verify: `ArchitectureRulesD` 与 `_quality_gate_env` 不泄露 `*_API_KEY`/`*_SECRET`/`*_TOKEN`、`redact_text` + `StreamJsonTransport` + `LarkCliRunner` 全覆盖脱敏、越界路径被拒绝 | `083db8f1`；初始 3 项真实 RED，修复后 8 个安全与验证测试文件共 131 项通过 |
| T04 | 2 | 修复飞书伪造签名放行与 `ControlHandler` 异常死锁、消除 Orchestrator 40 层 MRO 方法遮蔽、收敛 `run_manager_tick` 重复读盘 | T02 | 已完成 | 飞书/编排/RunManager 定向回归 -> verify: 未设密钥时伪造 `action_token` 拒绝放行、`ControlHandler` 异常后可自愈继续消费、`_is_workflow_bootstrap_task` 命名解耦、空载 tick 单次快照复用 | `275c72e1`；初始 4 项真实 RED（空载 tick `read_all()` 从 13 次收敛至 1 次），修复后 5 个测试文件共 64 项通过 |
| T05 | 3 | 拦截 Web 独立模式跨站 `text/plain` CSRF 与未鉴权路径探测/XSS、收紧任务终态 `done` 更新门禁、补齐 WebChat 待答统计与中断续跑 | T02、T03 | 已完成 | Web API 与 WebChat 集成回归 -> verify: 跨源或 `text/plain` 变更请求返回 403、`/api/profile/detect` 需鉴权且容忍 `PermissionError`、无证据禁止直接改 `done`、>160 交互下精确统计 `pending` 且 `resume_queued` 重试/恢复可续跑 | `438a6ec5`；初始 5 项真实 RED，修复后 `server.py` 保持 9311 行（`<= 9320` 冻结线），共 160 项 Web / WebChat / 受控动作回归通过 |
| T06 | 4 | 将 `ruff check` 接入 `dev-premerge-gate.sh`，运行 `dev-verify.py` 影响闭包与哨兵门禁，回填全部子任务与总任务 `done` 状态 | T01–T05 | 已完成 | 运行预合并哨兵与 `dev-verify` -> verify: `bash scripts/dev-premerge-gate.sh` 与 `dev-verify` 自动层级（串行锁、Web Typecheck/单测、`flow-smoke`、Mock E2E）全绿，`test_structure_discipline.py` 行数/孤儿门禁全绿 | `76625287`；`dev-premerge-gate.sh`（文档校验 + `ruff check` + 53 项合同测试）全绿，`python-serial` 5 项、`web-typecheck`、`web-unit` 63 套、`flow-smoke` 10 项及确定性 Mock E2E 联合集 54 项全部通过 |

## 验收清单

- [x] T01: 消除全部 `F821`/`F601`、循环导入、基础包 `httpx` 硬依赖及 `_path_owned` / `infer_operator_intent` 逻辑错误 -> verify: 专项复现测试先 RED 后 GREEN，`.venv/bin/ruff check src/ tests/` 退出码 0（提交 `7f79baef`）。
- [x] T02: 修复配置预展开 YAML 注入、`--state-dir` 漏读配置、`loop.lock` 截断竞态、`EventLog` 签名缓存漏检及熔断器落盘安全 -> verify: 新增单元回归测试全绿且既有配置/事件测试无退化（提交 `98097179`）。
- [x] T03: 剥离验证命令宿主密钥、补齐引号/Bearer/流式传输/飞书动态 Token 脱敏并封堵路径穿越 -> verify: 专项安全回归测试全绿（提交 `083db8f1`）。
- [x] T04: 修复飞书签名校验与队列死锁、解除 `_is_workflow_bootstrap_task` MRO 遮蔽并减少 `run_manager_tick` 重复全量读盘 -> verify: 飞书、Orchestrator 与 RunManager 回归测试全绿（提交 `275c72e1`）。
- [x] T05: 拦截 Web 跨站 `text/plain` CSRF、加固 `/api/profile/*` 与 `/profile-bootstrap`、限制无证据直接标 `done` 并修复 WebChat 待答计数与续跑 -> verify: FastAPI `TestClient` 端到端回归全绿（提交 `438a6ec5`）。
- [x] T06: 接入 Ruff 至预合并哨兵门禁，完成 `dev-verify` 分层校验并更新本任务单及拆分表为 `done` -> verify: `scripts/dev-premerge-gate.sh`、分片定向回归、前端 `typecheck`/`test:unit`、`flow-smoke` 及确定性 Mock E2E 全部通过（提交 `76625287`）。

## 验证与收尾边界记录

- **已执行验证层级**：
  1. 分批初始真实 RED 验证：T01（6 失败）→ T02（6 失败）→ T03（3 失败）→ T04（4 失败）→ T05（5 失败），共 24 个专项回归测试先复现失败再修复转绿；
  2. 模块与调用方影响闭包定向 `pytest`：累计 56 + 241 + 131 + 64 + 160 = 652 项通过；
  3. 确定性 Mock E2E 与全链路集成（`test_verified_audit_t01..t05.py` + `test_full_stack_validation.py` + `test_sim1_control_plane_mock_e2e.py` + `test_lifecycle_full_chain.py` + `test_feishu_flow.py`）：54 项通过；
  4. `dev-verify.py` 自动层级：`plan --base dev` 零未映射源码错误；`python-serial`（5 项）、`web-typecheck`（`tsc --noEmit` 0 错误）、`web-unit`（63 套单测）、`flow-smoke`（10 项）及 `premerge-sentinels`（`manual-docs.py check` + `ruff check src/ tests/` + 53 项哨兵）全部通过；单次 `pytest -n 16` 收集 1551 个测试文件触发 `AGENTS.md` 所述的 `xdist` 大集合节点初始化停滞，按规范改用独立进程分片闭环验证；
  5. **未执行层级声明**：未执行全仓单进程全量 `pytest` 与真实 Provider / Docker 浏览器 E2E（本次未改动前端 `web/src/` UI 组件，且未获显式授权触发真实外部 Provider）。
- **落地模式（`commit_only`）**：全部 6 批代码与本任务单均已提交在隔离工作树 `/home/test/workspace/zaofu-verified-audit-fixes`（分支 `wip/agy-20261201-verified-audit-fixes`），主工作区 `/home/test/workspace/zaofu`（`dev@baa9e1e3`）保持零改动，未执行未授权的 `dev` 合并或 `git push`。
