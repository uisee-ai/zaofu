# 独立登录页采用留白版

> 状态: done
> 实现 commit: 095b553b style: adopt the spacious standalone sign-in layout

范围为正式登录页布局、响应式适配及回归测试，验证后推送当前分支所有本地提交。

- 打开桌面登录页 -> verify: check 品牌、标题和表单左边对齐，插画约占三分之一宽度，最大宽度 540px，保留月光奔马且没有预览切换栏。
- 切换到手机和低高度视口 -> verify: check 手机端横幅保持 2:1，低高度优先显示表单，登录按钮完整可见，无横向溢出。
- 在隔离新工作区执行登录流程 -> verify: check 登录、错误提示、语言切换、帮助、会话过期、改密和登出仍然生效。

## 验证结果

- 基线 `b21872f4986d00ed9a97167688abee14729ba567`。原版未通过桌面及小屏布局断言，留白版通过。正式登录文档仅变更 CSS，表单、登录脚本与资源路径保持不变。
- 本机 `http://127.0.0.1:18602/`，隔离工作区与临时本地账号。Podman 使用本机 `mcp/playwright:latest` 容器运行 Playwright 1.59.1、Chromium 149.0.7827.22。两次全新环境的独立登录测试均为 5 项通过。真实登录、会话过期、改密、退出及响应式布局通过，限流、网络故障和远程地址使用浏览器拦截模拟。
- 按基线运行 dev-verify plan 和 run，显式包含 `tests/test_cli_web_access.py`。147 项确定性测试通过，Web 类型检查、单测、生产构建和包体积检查通过。
- 已核对桌面、手机及深色模式截图。本地证据位于 `reports/zaofu-login-release-20261222/`，本地说明位于 `docs/impl/01-standalone-sign-in.md`，均按仓库规则忽略。
