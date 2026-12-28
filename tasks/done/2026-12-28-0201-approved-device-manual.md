# 在独立设备重走 ZaoFu 入门流程并更新手册与演示

> 状态: done
> 实现 commit: b1a955f5 docs: rebuild the bilingual Dashboard guide with on-device walkthroughs and offline videos

用户指定新设备进行安装和操作，要求从当前代码重新生成过期的文档、截图和视频。沿用独立 README 工作树，从 62ab56f4 开始。面向发布的双语用户手册与 README 入口，保留已批准的规格。按 Work items 理解 workiterm，同时核对 Web Terminal。保留可用的本机安装，演示数据放在隔离工作区。凭据和录制原件不进仓库。

- 在指定设备按当前源码执行普通用户安装 -> verify: 记录环境、安装命令、可用性、版本和依赖问题，确认服务仅监听回环地址。
- 走查项目接入、Main Agent、Channel、Team、PRD、Work items、Loop、Workflow 与终端 -> verify: 在设备上运行服务，使用 Docker 浏览器核对真实界面和操作结果，区分模型实跑、样例及未覆盖步骤。
- 根据实际操作更新双语指南、导航和媒体 -> verify: 检查入口与链接、画面和视频，确保没有凭据和私有环境信息。
- 对照基线运行仓库验证，收起临时演示环境 -> verify: 记录验证范围、未覆盖项和交付位置。

## 设备和测试边界

- 以 62ab56f4 为基线，将同一提交的干净浅检出放到用户指定的 Ubuntu 24.04 x86_64 设备。该机已有 Python 3.12、Node.js 24、tmux 和 Claude Code。普通用户安装 uv 及 Herdr 0.9.5，按安装器固定的 SHA256 校验 Herdr，使用锁文件匹配的 npm 缓存。网络下载超时时只对依赖命令使用临时代理，Claude SDK 使用锁定的源码包。
- 设备运行 `UV_NO_BINARY_PACKAGE=claude-agent-sdk ./install.sh --mode standalone --yes --port 18473 --no-start` 构建，再卸掉临时代理，运行 `./install.sh --mode standalone --yes --port 18473 --skip-deps`。前端 181 个分块通过体积预算。zf 0.0.7，Herdr 协议通过，/readyz 返回 OK。服务只监听 127.0.0.1。首次登录、改密、重新登录、项目检查和初始化均已实测。
- 使用独立工作区和临时仓库。为避免录入用户名，演示服务从自有临时路径的符号链接检测同一 CLI。浏览器通过 SSH 转发访问设备，在本机 Docker 的 mcp/playwright:latest Chromium 149.0.7827.22 中执行。设备账号无 Docker 权限。浏览器使用 1440×900，核实安全上下文和 WebCrypto 摘要操作。两段录制前的预加载曾请求上一个测试工作区的项目，返回 404。清理浏览器残留后检查目标，实际项目路径检查 200、初始化 201。未在局域网开放服务。
- 真实提供方检查中，Claude Code 显示登录但只读提问返回 OAuth 401，无法验证模型成功回复。设备的 bubblewrap 创建回环地址失败，未能通过 sudo 检查确认管理权限。未更改宿主安全策略。另一次隔离的脚本回复尝试被同一项检查阻止，未采用模拟回复。Team 缺少 Codex 或 Antigravity，已验证选项和禁用状态，未派工。原生 Web Terminal 成功通过 Herdr 打开 Claude Code 2.1.87 并使用 Stop CLI 停止。
- 工作台操作覆盖频道创建、发言和刷新、成员和讨论模式、PRD 手写草稿发布 201、审批 200、关联任务、路线预览 200、准备方案 202。项目内 zf validate 通过，zf workflow routes、zf status 和 zf events 对照同一任务与提案。预览 Scope 为 docs/prd/，正文指定 src/ 与 tests/，已在手册中提醒审查。停在 Awaiting approval，未启动执行。Loop 与 Traces 记录等待状态和 workflow.request.proposed。未发起真实团队执行、外部通知、交付或故障恢复。

## 文档与交付验证

- 更新双语手册路径、README 链接、架构入口和能力清单。重新生成命令及能力目录。保留历史终端案例并标注版本边界。未覆盖所有高级主题的实机复验，未修改已批准规格与运行代码。
- 15 个独立浏览器录制共 61 个断言画面，选用 25 张 1440×900 截图，MP4 总时长约 289 秒。检查逐段解码、变化帧、来源摘要、截图一致性与可读性。Docker Chromium 在 1440×960 及 390×844 分别播放全部视频并验证海报、切换、语言、无横向溢出与无外部请求。原始文件及每段 browser-demo-provenance.v1.json 保存在本机私有临时目录。未在仓库中保存凭据、浏览器会话或原始日志。
- scripts/manual-docs.py check 与 scripts/manual_commands.py 通过。后者覆盖 572 个示例和 100 个命令路径，跳过 4 个泛型示例。GFM 解析检查 README 及手册共 111 个 Markdown 文件，1114 个本地引用、17 个入门 Bash 代码块，两个架构页的 6 个 Mermaid 图通过解析。双语示例的建仓命令在隔离目录执行，重复运行不会覆盖原文件。
- 安装、项目、Channel、Swarm、Loop、终端及工作流相关 pytest 178 项通过。Main Agent、Team、手册及发布检查 56 项通过，最后重复检查手册与发布 13 项通过。对照 62ab56f4 运行 scripts/dev-verify.py plan 和 run，文档层 10 项通过。差异及空白检查通过。未运行全量套件和合并门禁。
- 停止临时工作台、终端和对应 Herdr 服务，移除演示工作区、临时仓库及临时依赖，核对 18473 端口释放。保留设备 ~/zaofu 的干净源码、构建、虚拟环境和用户命令。未启用自启动，未合并或推送。
