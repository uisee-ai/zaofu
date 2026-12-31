> 状态: done

# CPA 模型推理强度和 Codex CLI

- 恢复托管 Codex 模型的档位选择 -> verify: check Main Agent 选择器、默认值及模型权限。
- 升级工作区 Codex CLI -> verify: check 固定的最新稳定版在真实 app-server 出站请求中的档位，避免静默降档。
- Controller 模板控制可选档位与默认值 -> verify: check 配置校验、兼容旧实例快照和 AI 发布。

> 实现 commit: e808c64d fix: restore managed Codex reasoning choices and pin CLI 0.180.0

## 验证记录

- 工作区镜像固定 Codex CLI 0.180.0，保留 Claude Code 2.1.300。镜像启动、项目初始化和原生 CLI 版本检查通过。
- 断网容器以真实 Codex Headless 后端连接回环接收器，6.3 与 6.2 Astra 共 12 组均通过。两种模型的原生 Ultra 线程均使用 xhigh 出站。保留受管项目原有工具权限，未调用外部模型。
- 模型合同测试 15 项通过，预合并检查 89 项通过、1 项跳过。Docker Playwright 对镜像静态资源和隔离目录验证 6.3 xhigh、6.3 ultra、6.2 ultra，点击后两个提交参数一致。
- 以 ede7518f 为基线执行 dev-verify，3824 项通过，33 项失败。33 个失败用例在未改动的基线上全部复现。主机 Bubblewrap 网络隔离预检报 RTM_NEWADDR 权限错误，未更改宿主权限。指令同步检查通过，指令校验报告原有 CLAUDE.md 过短。
- AI 站点经管理员邮箱验证、镜像预览、所有者停机、仅更新镜像和启动完成升级，实例从第 11 代切换至第 13 代。原节点、16 核、64 GiB 内存、100 GiB 数据卷及 UID 保持不变。实例内确认 Codex CLI 0.180.0，CPA 凭据和工作台路由生效。
- Docker Playwright 在工作台核对 Main Agent 两款模型均有六档，实际选中 6.3 Astra Extra High、Ultra 及 6.2 Astra Ultra，并验证刷新后记住选择。未发起真实推理。
