---
paths:
  - "src/**"
  - "tests/**"
  - "web/**"
  - "scripts/**"
  - "skills/**"
  - "pyproject.toml"
  - "zf.yaml"
---

# 开发与验证

## 实现边界

- Python 3.11+，`src/` 布局，类型标注，优先标准库、`pathlib`、`dataclasses` 和 pytest。
  复用 `src/zf/` 下 CLI、core、runtime、integrations、web 及 `web/` 现有模块。副作用置于边界，确定性内核禁止调用 LLM。
- `zf start` 加载配置与项目状态，启动 tmux、stream-json 等已配置的传输和 sidecar。
  `EventWatcher` 读取 `events.jsonl`，按事件唤醒 `Orchestrator.run_once()` 处理调度、扇出、返工和门禁。
  Supervisor 观察，Run Manager 决定恢复，Autoresearch 深入诊断或有限修复，`ControlledActionService` 执行获准动作。
- 工作目录和工作树可能含未提交代码，禁止视为可丢弃的投影。除非有更具体的设计，锁文件、进度、成本、
  诊断与 Web 摘要属于运行投影。Provider 记录、频道正文、大型诊断及上下文包遵循 sidecar 持久化约束。
- 新文件不超过 1000 行，约 800 行且存在两个独立职责时按职责拆分。禁止仅按行数拆为 `_part1.py` 等。
  超长模块的新职责另建相邻模块，除非原模块明确负责。提高 `tests/test_structure_discipline.py` 中
  `_OVERSIZED_FILE_CAPS` 上限须在同一 PR 的提交消息说明无法拆分的原因。缩减时同步下调至新行数加 10%。
- 用 `git diff --stat` 复核范围。避免一次性抽象、防御性包装和无关格式化。新编排组件须列出实际入口或注册服务
  和调用方测试（caller-level test），只有独立库测试不能验收。

## Skills and instructions

- Follow the shared language rules in AGENTS.md. Test descriptions and bodies separately on matched Chinese and English tasks. Include unrelated requests for optional methods.
- Edit first-party sources in `skills/`, sync the published mirrors and check parity. Maintain independent `yoke/` methods in place.
- Inspect what the client actually exposes. Names and paths may appear without descriptions. Catalog visibility does not prove a read or correct use. Follow required and explicit bindings. Load optional methods when useful.
- New task and stage bindings require declared methods. Optional role methods stay on demand. Channel delivery follows the member snapshot and stage. Methods grant no authority. Follow the target project's conventions.
- Edit the managed Worker Protocol in `src/zf/core/agents_md.py` only. Regenerate with `zf update agents-md --write` and verify with `zf update agents-md --check`. Never edit between `ZF:START` and `ZF:END`.

## 选择验证范围

1. 用 `uv sync --extra dev --extra web` 安装完整测试依赖。已含提交的批次用实际起点或目标分支替换
   `<ref>` 并核实可解析。仅验证未提交改动用 `--base HEAD`。不得把局部结果当作整批或合并验证。
2. 先执行 `python scripts/dev-verify.py plan --base <ref>`，核对文件和调用范围，再执行
   `python scripts/dev-verify.py run --base <ref>`。自动层未覆盖的必测项另跑，聚焦测试可用
   `uv run pytest <focused-paths> -q --no-cov`。
3. 未映射的 `src/` 变更须新增直接测试、用 `--tests` 指定并解释相关测试，或补共享边界规则。
   禁止跳过或伪装为纯文档。报告实际基线、范围、执行层级、结果及未运行项。

优先确定性行为测试，在变更附近覆盖状态转换、事件追加和查询、配置校验、编排、验证与恢复回归。
按受影响领域取下表并集。跨 API、投影、EventLog、Store 或 Schema 时覆盖两侧。

| 变更 | 最低验证 |
| --- | --- |
| 仅 UI | 前端构建、类型检查和受影响的浏览器或组件测试。默认不跑后端 pytest |
| 后端 | 改动模块、直接调用方、共享的 Event、Schema 和 Store 契约 |
| EventLog、Store、Schema、配置、编排、扇出、返工、恢复 | 上述影响范围、`bash scripts/dev-premerge-gate.sh`、相关确定性 mock E2E |
| Provider、tmux、工作树、主机能力 | 先跑隔离的模拟 Provider 测试。主机能力和真实 Provider 单独显式验证 |
| 纯文档或指令整理 | 文档与指令一致性检查、相关生成器聚焦测试 |

- 发布、重大跨领域重构、涉及至少三个核心领域或负责人明确要求时跑全量 `uv run pytest -q --no-cov`。
  禁止按文件数量触发。覆盖率作为单独发布层运行 `uv run pytest --cov=zf --cov-report=term-missing ...`。
- 全量可按模块、类或节点分片到新进程，设置时间和内存预算。单进程超时或耗尽资源按测试基础设施故障单列，
  不自动阻塞普通开发，也不能算作通过。合入 `dev` 的哨兵门和发布所需验证均不得省略。
- 全量可能触发已安装的 Provider CLI 或主机版本探测。单列此类故障，禁止盲改已验证的哈希或版本基线。
  即使确定性测试并行运行，也须显式区分主机和真实 Provider 标记。真实 Provider E2E 单独隔离状态、运行并清理。

## 浏览器与临时模拟

- macOS 交互验收优先使用 Codex 内置浏览器，可直接操作本机回环地址，无需启动 Playwright 或 Docker。
  记录检出版本、目标地址、操作、可观察结果和证据。标明真实 API 或模拟数据，区分手工验收与自动化测试。
- 运行 Playwright 自动化时使用 Docker 的 `mcp/playwright:latest`，API 和 UI 监听 `0.0.0.0`。
  先核对本地镜像及容器内 Chromium 启动。已有镜像用 `--pull=never --rm --network host`，
  显式覆盖服务 `--entrypoint`，使用镜像内浏览器。未经要求禁止安装宿主浏览器或先运行 `playwright install chromium`。
- 核对项目 Playwright 兼容性。只有完整 Chromium 时用 `channel: 'chromium'` 或指定 `executablePath`。
  禁止篡改 `browsers.json` 或伪造 revision。任意 UID 均须有可写的容器 HOME 和缓存目录。
- 执行原有业务断言，保留退出码、trace、截图或 WebM、源码提交和实际镜像与浏览器版本。
  环境故障先修入口再重跑。需要自动化但 Docker 不可用时报告具体阻塞和拟运行命令。仅能启动或访问页面不得标记验收通过。
- 模拟、演示和一次性 E2E 使用 `/tmp/zf-<purpose>-<utc-timestamp>/`。真实开发 Web 保留端口 8001，
  临时模拟用 8002 以上端口。模拟运行完成发出 `simulation.done`，结束自身 tmux 和 Web 进程。
  运行或诊断后归档证据并清理临时状态，避免陈旧状态掩盖问题。
