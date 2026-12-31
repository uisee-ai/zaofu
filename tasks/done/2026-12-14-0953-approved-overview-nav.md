# 将执行监控统一到项目概览
> 状态: done

- 检查桌面、折叠和移动端导航 -> verify: check 左栏不再显示执行监控，其他菜单顺序和 Trace 未变。
- 切换项目概览、执行监控、Token 用量 -> verify: check 实例管理、上下文、异常诊断、心跳历史与本次消耗可查，保留受控操作入口。
- 访问旧 agents 和 roles 地址并刷新 -> verify: check 进入概览的执行监控页签，保留项目、导航高亮与语言偏好。切换项目不串数据。

> 实现 commit: b4c49bda feat: consolidate agent monitoring under project overview

## 验证记录

- 左侧独立菜单及原页面分支已删除。概览内保留执行监控与 Token 用量，实例管理、上下文、异常信号、心跳和单次用量均可访问，Trace 仍独立。
- 以实现前 HEAD 为基线，dev-verify 的 10 项确定性测试、类型检查和前端单元测试通过。生产构建、包体预算、翻译、字号和手册检查通过。开发门禁 54 项通过，1 项跳过。
- Docker Chromium 模拟 API 验证 47 项通过，含按中文断言单独运行的 2 项看板用例。覆盖桌面、手机、折叠导航、旧链接与刷新、锁定状态、跨项目切换和实例明细。未运行真实 Provider、终端或云端环境测试。
- 本地证据归档于 reports/overview-nav-20261214T095319Z/。
