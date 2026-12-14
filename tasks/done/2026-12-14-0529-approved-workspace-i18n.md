# 修复首次引导和项目入口的双语文案

> 状态: done
>
> 实现 commit: d74c167c fix: localize workspace onboarding and refresh project selection after registration

用户要求核实并修复 reports/zaofu-web-i18n-20261214-review.md。基线为 dev_nightly_1213 的 53b486d5。保留左侧栏结构、产品名、真实路径、用户输入及诊断原文。

- 核对报告和当前代码 -> verify: 复现中文引导及空工作区的混排。
- 统一向导、项目弹窗、初始化及侧栏用语 -> verify: 分语言断言授权、异常、项目选择和完成引导不创建项目。
- 覆盖语言切换及窄屏 -> verify: Docker Playwright 截图和交互，前端测试及构建，记录未覆盖的外部场景。

## 验证记录

- 基线 53b486d5。提交前 dev-verify.py plan / run --base HEAD 通过 10 项仓库规则、前端类型检查和单测，npm test 与构建通过。
- Docker mcp/playwright:latest 最终 61 项通过。真实本地接口 25 项，双语入口、侧栏、概览、设置及其他关联页面回归 36 项。完成向导不会自动创建项目，注册后项目列表即时更新。
- 截图、日志和复验记录在本地 reports/web-i18n-1214/checks.md，实施说明在本地 docs/impl/workspace-i18n.md。中英文断言见 web/tests/workspace-entry-i18n.spec.ts、onboarding-project-entry.spec.ts 与 project-wizard.spec.ts。
- 196 另以普通 QA 账号核实真实首次登录、受阻后恢复、正常启动以及跨域切换和重新登录。Controller 等待页停止刷新、语言偏好未继承为跨服务分析结论，未发布或改动云端控制面代码。未测试真实模型。
