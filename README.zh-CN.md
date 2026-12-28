# ZaoFu / 造父

[English](README.md) · [使用手册](docs/manual/00-index.md) · [操作视频](docs/manual/showcases/README.md) · [安装](#安装) · [命令行示例](#预览工作流) · [执行与检查](#执行与检查) · [工作台](#使用工作台) · [架构](#架构) · [管理安装](#管理安装) · [开发与验证](#开发与验证)

ZaoFu 让多个编程智能体在同一个 Git 项目上协作。你可以提交一份需求、一条缺陷报告或一个迁移目标，先审阅执行方案，再让智能体在独立工作树中实现和验证改动。交付时，可以查到候选提交、针对该版本运行的检查，以及仍需人工处理的问题。

想边讨论边完善需求，可以从**工作台**开始。手里已有需求文件，可以直接用 **`zf` 命令行**预览执行路线。下面的[单词计数示例](#预览工作流)无需登录模型服务就能试跑到预览阶段。

## 安装

以下命令适用于 Linux 和 macOS，示例指定了包含本文功能的源码分支。已有这份源码时，从仓库根目录开始即可。请把 ZaoFu 安装目录和要交给智能体处理的项目分开。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
```

下面两种安装方式任选一种，都能使用 `zf` 命令。

### 本地工作台和命令行

使用普通用户运行。先确认 `PATH` 中有 Bash、Python 3、Git、curl、tar 和 tmux。ZaoFu 的 Python 包要求 **Python 3.11+**。安装器会优先使用本机兼容的 Python，也可以由 uv 准备解释器。

```bash
./install.sh --mode standalone
source .venv/bin/activate
zf --version
curl -fsS http://127.0.0.1:8001/readyz
```

[安装脚本](install.sh)会按需准备 uv、Node.js 22 和 Web 终端所需的 Herdr，安装锁定版本的 Python 依赖，构建 React 前端，再通过 tmux 启动工作台。`/readyz` 应返回 `{"ok":true}`。请保留源码目录。若 `~/.local/bin/zf` 未被占用，安装器会将它链接到该目录的虚拟环境。

打开 [http://127.0.0.1:8001/](http://127.0.0.1:8001/)。全新独立安装的用户名和密码均为 `zaofu`。完成或跳过[首次设置向导](docs/manual/01-quickstart.md)，**立即到「设置 → 安全 → 密码」修改密码。** 建议只监听本机回环地址，拥有写权限的会话可以操作终端。已有安装可能沿用令牌或口令。

### 开发用命令行

如果只想试用命令行，准备好 Git、uv 和 Python 3.11+ 后，在源码目录中执行以下命令。`dev` 可选依赖包含 CLI 启动时会导入的 `httpx`。

```bash
uv sync --locked --extra dev
source .venv/bin/activate
zf --version
```

## 预览工作流

保持虚拟环境激活，在同一个终端依次执行。下面会创建一个临时 Python 项目并生成首次本地 Git 提交。示例通过 `--no-workspace-register` 避免把临时目录加入工作区。

```bash
demo="$(mktemp -d "${TMPDIR:-/tmp}/zf-counter-XXXXXX")"
zf project init --root "${demo:?}" --name counter --create --git-init \
  --stack python --backend codex --no-workspace-register
cd "$demo"
zf validate
zf workflow inspect
```

`zf validate` 校验项目配置，`zf workflow inspect` 列出角色、阶段和诊断信息。启动前请检查 `WARN` 并解决 `STOP`。这两条命令通过后，仍需单独确认模型服务的登录状态。

接着写一份小型产品需求文档（PRD），给出两条可直接检验的验收标准。这个例子要求程序统计标准输入中的单词数，并在空输入时输出 0。

```bash
cat > counter.md <<'PRD'
# Count words on stdin
AC-1: python3 src/counter.py prints the number of whitespace-separated words.
AC-2: Empty input prints 0. Test both cases in tests/test_counter.py.
PRD

zf workflow run --kind prd --from counter.md \
  --scope src/counter.py --scope tests/test_counter.py \
  --verification "python3 -m unittest discover -s tests" --format json
```

在输出中找到 `"status": "preview"`、`"task_id": "PRD-COUNTER"` 和 PRD 的 `route_id`。确认 `acceptance_ids` 包含 `AC-1` 和 `AC-2`，并查看路线中的阶段和角色。对尚未创建的任务，这一步只检查路线选择，尚未创建任务或启动执行。`--from` 指定的文件必须位于项目内。

### 接入已有仓库

先切到有提交记录的具名 Git 分支。在目标仓库根目录运行 `zf profile detect` 查看识别到的技术栈，再按现状选择操作。

| 仓库现状 | 下一步 |
| --- | --- |
| 没有 `zf.yaml` | 运行 `zf project init --name my-app --backend codex --workspace-register`，把 `my-app` 换成项目名。默认的 `multi` 配置包含 Issue、PRD 和重构路线。 |
| 已有 `zf.yaml`，缺少运行状态 | 运行 `zf init --workspace-register`，按现有配置初始化状态。 |
| 已初始化 | 运行 `zf status` 和 `zf workflow inspect`。在工作台通过「添加或打开项目」注册或重新打开项目。 |

需要专用流程时，在首次运行 `zf project init` 时加上 `--kind issue --tier light` 或 `--kind prd --tier standard`。可对照[控制器选择逻辑](src/zf/cli/project_controller.py)检查生成的 `deliveryPolicy`。[轻量 Issue 模板](zf-issue-v5.2.yaml)采用 `report_only`，[标准 PRD 模板](zf-prd-v5.yaml)采用 `ship_candidate`。

初始化可能会添加技能、更新 `AGENTS.md` 和 `CLAUDE.md`、安装 pre-commit 钩子。检查 `git status`，把配置中 `project.state_dir` 指向的目录排除在 Git 之外。建议只对空目录使用 `--git-init`，它创建仓库时会提交所有未忽略的文件。已有运行状态时避免使用 `--force`，重新初始化可能清空任务和事件历史。

## 执行与检查

在运行 ZaoFu 的机器上安装并登录所选的编程助手 CLI。初始化项目时，Codex 对应 `--backend codex`，Claude Code 对应 `--backend claude-code`，也可用 `--verify-backend` 指定另一种后端独立验证。在项目根目录运行 **`zf preflight`** 检查调度依赖和登录状态。使用 Codex 时，可运行 `zf doctor provider --backend codex --json` 检查本机沙箱支持情况。

**请使用可信的主机和仓库。** 智能体可以执行命令、修改文件并消耗模型额度。[工作台启动脚本](tools/start-webkanban.sh)为部分无界面会话设置了较宽的默认权限，包括 Codex 的 `danger-full-access` 和 `never` 审批策略，以及 Claude Code 的 `bypassPermissions`。授权前请核对[执行权限](src/zf/runtime/provider_permissions.py)。Git 工作树能分隔文件改动，无法隔离进程的系统权限。

### 从命令行启动

`zf workflow run` 接受一段目标描述或项目内的文件。请选当前项目已配置的路线。修复缺陷用 `--kind issue` 并给出复现方式和回归检查。迁移用 `--kind refactor` 并分别指定互不重叠的 `--source-root` 和 `--target-root`。已有工作流包可用 `--workflow` 加载。

| 参数 | 作用 |
| --- | --- |
| 不加动作参数 | 预览路线。 |
| `--propose` | 按需初始化状态、创建关联任务，并记录提案供审阅。 |
| `--apply` | 生成提案并提交已授权的工作流。ZaoFu 会尝试复用已有项目运行时或自动启动一个。 |

如果目标还需要澄清，可以用 `zf workflow prepare --objective "…"` 创建请求。准备阶段可能会调用模型。按输出中的命令回答待确认问题，再用 `zf workflow preview --request REQUEST_ID --format yaml` 查看生成的方案。

如果要实际执行单词计数示例，先在临时仓库审阅并提交 `counter.md`，使工作树能读到它。检查生成的 `zf.yaml` 中的角色、权限和交付策略。由操作者在私有终端中设置环境变量 `ZF_WORKFLOW_ACTION_TOKEN`。CLI 会将它与 `--authorization-token` 的值比对。本机其他进程可能看到展开后的命令行参数，请勿把令牌写入提示词、仓库文件或共享日志。

```bash
zf workflow run --kind prd --from counter.md \
  --scope src/counter.py --scope tests/test_counter.py \
  --verification "python3 -m unittest discover -s tests" \
  --apply --authorization-token "${ZF_WORKFLOW_ACTION_TOKEN:?}" \
  --wait 30 --format json
```

`--wait 30` 限制的是 CLI 等待结果的时间。超时后工作流仍可能在后台运行。记下返回的标识，重试前先查进度。

| 需要了解或操作的内容 | 在项目根目录执行 |
| --- | --- |
| 会话与调度状态 | `zf status`、`zf status --dispatch` |
| 运行记录与任务尝试 | `zf runs list`、`zf runs explain --task PRD-COUNTER` |
| 最近事件与关联文件 | `zf events --last 20`、`zf doctor sidecar --json` |
| 已有任务的可选路线 | `zf workflow routes --task PRD-COUNTER` |
| 暂停某次运行的新派工，再恢复 | `zf runs pause RUN_ID`、`zf runs resume RUN_ID` |
| 手动管理项目调度循环 | 前台运行 `zf start`，在另一个终端运行 `zf stop` |

验收时核对候选版本、测试输出和交付回执。以单词计数为例，在交付版本中执行 `printf 'red  blue' | python3 src/counter.py` 应输出 `2`，执行 `python3 src/counter.py </dev/null` 应输出 `0`。提交成功后仍可能触发返工或需要人工决策。仅生成报告的工作流可以在目标分支未更新时结束。

## 使用工作台

[核对 Codex 和 Antigravity 的回复](docs/manual/01-quickstart.md#核对真实回复) · [执行轻量 PRD](docs/manual/getting-started/first-verified-delivery.md#6-另跑一个轻量-prd) · [在 Loop 核对交付](docs/manual/getting-started/first-verified-delivery.md#7-核对交付版本) · [视频目录](docs/manual/showcases/README.md)

1. 在**添加或打开项目**中填写工作台主机上的目录，点击**检查**。按检查结果打开或注册已有项目，也可以选择名称和编程助手来初始化新项目。没有 `zf.yaml` 时，向导默认使用 PRD 控制器，新建空目录会获得首次 Git 提交。
2. 从**概览**切换到**对话**，描述目标和验收标准。例如「规划一个从标准输入统计单词数的 Python 命令行工具，覆盖空输入和连续空格。启动前先让我查看工作流。」如有澄清问题，逐项补充。
3. 在推荐路线中点击**预览工作流**。如果出现**生成执行方案**，点击后核对范围、实现者、验证者和配置差异。方案如果修改了 Git 已跟踪的 `zf.yaml`，启动时可能在本地提交该变更。只批准自己审阅过的版本。
4. 从**工作项 → 工作流**打开运行记录，在**执行图**、**运行记录**和**产物**中查看各阶段进度、失败检查与输出。需要人工决策时查看**收件箱**，排查恢复过程时查看**循环**或**追踪**。

使用 Codex 或 Antigravity 并行评审时，从项目对话的团队面板选择[新建 Swarm](docs/manual/workflows/team.md)。协调者分派工作，作者并行处理，复核者在频道中核对结果。可以先试只读协作。若允许写入，为每位作者准备单独的 Git 工作树，指定确切文件路径和已有的 Python 或 Node 回归测试。多位作者写入时还要选择组合测试。[Swarm 验证逻辑](src/zf/web/main_bot_swarm_evidence.py)会核对测试对应的版本和文件内容。

## 架构

工作台管理工作区。每个项目各自持有配置、运行状态和历史记录。关闭工作台后，项目调度循环仍可通过命令行独立运行。

```mermaid
flowchart TD
  UI["React 工作台 / FastAPI"] --> A["已审阅的工作流请求"]
  CLI["zf 命令行"] --> A
  CFG["项目 zf.yaml"] --> A
  A --> C["ControlledActionService"]
  C --> E["事件日志"]
  E --> W["EventWatcher"]
  W --> K["WorkflowRuntimeCoordinator"]
  K --> P["编程助手会话与 Git 工作树"]
  P --> R["结果、产物和检查记录"]
  R --> E
  K --> G["候选版本验证与交付门禁"]
  G --> D["交付回执、返工或人工决策"]
  D --> E
  E --> V["项目视图"]
  K --> S["任务、功能和会话存储"]
  S --> V
  V --> UI
```

- **选择路线**。[配置加载器](src/zf/core/config/loader.py)解析 `zf.yaml`、配置模板和各类流程定义，[路线目录](src/zf/runtime/workflow_route_catalog.py)根据配置中的阶段确定可用路线。[轻量流程](src/zf/runtime/light_flow.py)直接生成单个任务。复杂流程可以拆分规划、实现和独立验证，并行处理多个任务。
- **审批与授权**。[CLI](src/zf/cli/main.py) 和 [Web API](src/zf/web/server.py) 提供预览与授权操作。[WorkflowStartService](src/zf/runtime/workflow_start.py) 核对提案和任务的绑定关系，[ControlledActionService](src/zf/runtime/control_actions.py) 执行获准动作。任务契约或提案变化后可能需要重新审阅。可选的[飞书集成](src/zf/integrations/feishu/)可以推送进度，并通过事件和受控操作转交用户决策。
- **调度**。[`zf start`](src/zf/cli/start.py) 将 [EventWatcher](src/zf/runtime/watcher.py) 接到 [WorkflowRuntimeCoordinator](src/zf/runtime/orchestrator.py)（别名 `Orchestrator`）。内核的 `run_once()` 负责派工、重试和状态转换。按配置启用的 `orchestrator` 智能体可提供建议。各角色借助[技能](yoke/)和[后端适配器](src/zf/core/config/provider_registry.py)执行工作。
- **验证与恢复**。任务的 `contract` 记录预期行为、范围和检查方式。[候选版本构建器](src/zf/runtime/candidates.py)合并已批准的改动并运行配置的检查。即使工作者不再产生事件，[定期服务](src/zf/runtime/tick_services.py)仍会触发 Supervisor 巡检并由 [Run Manager](src/zf/runtime/run_manager.py) 判断如何恢复。可选的 [Autoresearch](src/zf/autoresearch/) 可分析重复故障并提出修复建议。

### 配置和数据位置

| 位置 | 内容 |
| --- | --- |
| `ZF_WORKSPACE_HOME`，默认 `~/.zaofu` | [项目注册表](src/zf/core/workspace/registry.py)、工作区设置和本地登录数据。 |
| 项目根目录 | `zf.yaml` 是唯一的控制面配置。项目还需保留它引用的配置模板和技能来源。 |
| [`project.state_dir`](src/zf/core/config/project_context.py) | [EventWriter 和 EventLog](src/zf/core/events/) 向 `events.jsonl` 追加事件。TaskStore、FeatureStore、SessionStore 和 RoleSessionRegistry 分别维护当前记录。 |
| 项目状态目录内 | [独立载荷文件](src/zf/runtime/sidecar_refs.py)保存大段内容，事件用摘要关联这些文件。[Web 对话](src/zf/web/agent_runtime_db.py)使用 `operator/webchat.sqlite3`。请与事件历史一起保留。 |

通过 CLI 或工作台的授权操作改变状态。清理工作树前请检查是否还有未提交的改动。

## 管理安装

以下命令在 ZaoFu 安装目录执行。请沿用安装时选定的工作区目录和端口。

| 目的 | 操作 |
| --- | --- |
| 仅安装，稍后再启动 | `./install.sh --mode standalone --no-start` |
| 查看工作台状态或停止它的 tmux 会话 | `bash tools/start-webkanban.sh --status` 或 `bash tools/start-webkanban.sh --stop` |
| 复用已有依赖和前端构建再次启动 | `./install.sh --mode standalone --skip-deps` |
| 换端口 | 在安装、查状态和停止命令中都加上 `--port 8002`。 |
| 恢复本地登录 | 停止工作台，运行 `zf web --reset-password`，然后重启。 |
| 移除生成的文件 | 先停止项目运行时和终端，再运行 `./install.sh remove` 查看移除计划。项目、凭据和工作区数据会保留。 |

如果组织使用 [Controller](src/zf/integrations/controller/)，可通过 `./install.sh --mode observed` 注册本地节点，上报获授权的遥测数据。退出码 3 表示等待注册。获批后沿用工作区参数，加上 `--skip-deps` 和 `--code-file` 重试，后者指向权限为 `0600` 的私有文件。云端模式会引导你前往门户申请。完整选项见 `./install.sh --help`。

## 开发与验证

建议使用单独的源码目录，准备好 uv、Node.js 22+ 和 npm。从仓库根目录运行一组后端测试并构建工作台。

```bash
uv sync --locked --extra dev --extra web --extra stream-json --extra controller
.venv/bin/python -m pytest -q --no-cov tests/test_batch6_universal_workflow_run.py
npm --prefix web ci
npm --prefix web run build
```

[模拟工作流测试](tests/e2e/test_light_dual_entry_mock_e2e.py)覆盖审批和输入绑定，[主机测试](tests/e2e/test_workflow_runtime_autostart.py)使用真实 tmux 和模拟模型后端。真实模型测试需要单独配置凭据，可能产生费用。

[Apache 2.0 许可证](LICENSE) · [免责声明](DISCLAIMER.md) · [更新记录](CHANGELOG.md)

<details>
<summary>社区交流</summary>

| 飞书群 | 联系作者 |
| --- | --- |
| <img src="assets/readme/zaofu-feishu-group.png" alt="ZaoFu 飞书群" width="200"> | <img src="assets/readme/zaofu-author-wechat.png" alt="作者微信" width="200"> |

</details>
