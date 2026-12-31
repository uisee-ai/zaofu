# 从当前代码重写 ZaoFu README

> 状态: done
> 实现 commit: cb3c732b docs: rebuild both ZaoFu READMEs around the current CLI, Dashboard and runtime

用户要求在新 worktree 审阅当前代码并重写 README，覆盖安装、使用与架构。以 dev_nightly_1225 的 b82f8476 为起点，排除 docs/，沿用仓库已有的英文和简体中文入口。仅修改 README 与本任务记录。

- 审阅安装元数据、CLI 注册和运行路径、Web、状态归属与测试 -> verify: 逐项核对用户可见入口、默认值和权限边界。
- 在隔离环境从源码安装并试用入门步骤 -> verify: 命令与实际输出相符，区分本机验证和需真实 Provider 的操作。
- 更新 README.md 与 README.zh-CN.md -> verify: 核对两种语言的流程、链接和命令，确保不依赖 docs/。
- 运行仓库文档层检查并复查差异 -> verify: 记录基线、结果和未覆盖项，改动仅限批准范围。

## 审阅结果

审阅范围覆盖安装脚本与依赖、CLI 和工作台项目接入、工作流预览与审批、调度循环、候选版本检查、Swarm、状态和恢复相关入口及测试。未逐文件审计全部实现。以下两项已在独立临时目录复现，本次只记录行为并提供可行操作。

- `src/zf/cli/project.py:273,548-569` 使用 `--git-init` 新建仓库时会将全部未忽略文件纳入首次提交。测试中事先存在的 `local-notes.txt` 出现在 HEAD。示例使用空目录接入，已有仓库走单独流程。
- `pyproject.toml:11` 只指定 PyYAML，`src/zf/core/cost/billing.py:14` 在 CLI 启动时导入 httpx。全新环境只执行 `uv sync --locked` 后，`zf --version` 触发 ModuleNotFoundError。使用 `--extra dev` 或安装器均返回 `zf 0.0.7`。

## 验证记录

- 基线为 `b82f84765530e47255c83bddbb5ae522b7217536`。使用该基线运行 `python scripts/dev-verify.py plan` 和 `run`，文档层 10 项通过。Git 差异和空白检查通过。
- 使用仓库的 GFM 和 Mermaid 解析器逐版校验。每版 13 个标题、48 处链接与图片、6 张表、7 个 Bash 代码块。已核对本地文件及锚点、Bash 语法、命令一致性和图结构。未请求外部克隆。
- 在 Linux 隔离 HOME、工作区和 tmux socket 中运行 `./install.sh --mode standalone --yes --port 18473`。初次下载 Claude SDK 预编译包过慢，改用 uv 已缓存的锁定源码包（`UV_NO_BINARY_PACKAGE=claude-agent-sdk UV_OFFLINE=1`）。本机已有 uv、Node.js 24 和 Herdr 0.9.3。前端构建与体积检查通过，/readyz 返回 OK。HTTP 检查覆盖未登录拒绝、登录、改密、重新登录、列表、路径检查、PRD 项目初始化和登出。已停止测试服务并检查端口。
- 提取 README 示例，用不含 Codex 的 PATH 执行 `zf project init`、`zf validate`、`zf workflow inspect` 和 `zf workflow run`。inspect 提示 WARN，预览匹配 `delivery:prd:default` 和 AC-1、AC-2，未创建任务或启动运行。缺少提供方命令时 `zf preflight` 失败，项目外输入和未配置路线分别返回 2 与 4。另核对了轻量 Issue 和标准 PRD 模板的实际交付策略。
- 模拟运行时入口的临时 pytest 验证示例的授权拒绝、任务范围和等待超时。仓库聚焦 pytest 两组分别通过 277 项（安装、登录、项目、工作流、Swarm、Light）与 70 项（准备、控制器、输入绑定），README 单独列出的 15 项包含在前一组内。主机层 `tests/e2e/test_workflow_runtime_autostart.py` 用真实 tmux 和模拟 Provider 通过 6 项。
- 未运行真实模型、浏览器自动化、外部 Controller 或飞书联调、全量测试及合并门禁。未改动运行时代码，未合并或推送。
