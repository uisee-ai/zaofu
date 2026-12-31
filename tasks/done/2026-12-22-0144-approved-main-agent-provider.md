# Main Agent 继承项目初始化时选择的主助手

> 状态: done
> 实现 commit: ac4f7f59 fix: inherit the project primary provider in Main Agent chats

范围为新建项目和初始化已有目录后的 Main Agent 默认 Provider，保留用户在会话中的选择。

- 在同一工作区分别创建 Claude Code 项目和初始化 Codex 项目 -> verify: check 两个项目的主助手与各自的配置一致，混合团队的验证助手不影响主助手。
- 在工作区默认值与项目主助手不同时打开新对话 -> verify: check 模型选择器、模型目录请求和首次发送的 backend 一致。
- 恢复已有对话、手动切换模型或遇到主助手不可用 -> verify: check 保留会话选择，不静默切换到其他助手，无项目默认值时兼容工作区设置。

## 验证结果

- 基线 `d0fcefd4cf57b8416c4363373ffbef1d8e63b577`。修复前，项目配置正确，助手查询缺少 `default_backend`，浏览器中两个与工作区默认值相反的用例均失败。
- 本机隔离工作区及真实 Web API，使用 `http://127.0.0.1:18596/`。浏览器新建项目选择 Claude Code，初始化已有目录选择 Codex，分别配置对方作为验证助手。首条请求的后端分别为 `claude-headless` 和 `codex-headless`，刷新和切换正常。模型目录为模拟数据，请求在浏览器发往聊天服务之前拦截，未验证外部模型推理。
- 系统 Git 2.34.1 不支持 `git worktree list --porcelain -z`，首次运行无法正常加载聊天工作树。仅将本机 Git 2.56.0 加入验证进程的 PATH，未改全局环境。按基线执行 dev-verify plan 和 run，1,890 项确定性测试、Web 类型检查与单测通过。Web 构建通过，仓库门禁 55 项通过，1 项因设计文档未分发跳过。
- Podman 使用本地 `mcp/playwright:latest`，Playwright 1.59.1 与 Chromium 149.0.7827.22。模型选择器与云端入口共 28 项通过，独立 HTML 预览用例首次超时，单独和整组复跑均通过。
- 提交后在 `ac4f7f59e551cf4313d3cb93257a4cca69b03a41` 复测项目初始化和助手查询，4 项通过。本地证据 `reports/zaofu-main-agent-provider-20261222/index.html`，本地实施说明 `docs/impl/03-main-agent-provider.md`，均按仓库规则忽略。
