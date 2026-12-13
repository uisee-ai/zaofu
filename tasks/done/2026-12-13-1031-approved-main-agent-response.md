# Main Agent 回复、变更与后台执行

> 状态: done
> 实现 commit: 0430ed27 feat: streamline agent replies and track turn changes and background work

用户批准本轮 P0–P1。基线为 dev_nightly_1213 的 27d578e2。采用按轮计时、按需展开、原对话回退和真实执行状态。保留现有工作树安全检查和快照。

- P0 普通回复及隐藏入口 -> verify: 回复没有自动保存提示，常驻面板仅 Diff、项目操作、文件，更多菜单可找回历史快照。
- P0 发送、等待、执行、正常完成、中断及失败 -> verify: 依据已有尝试和终态展示时间，活动和待办可辨，结束后收起工具过程并可展开。
- P1 从消息重新编辑 -> verify: 找到该轮才允许回退，恢复前可核对文件，无法定位时只回填输入框。
- P1 检查多轮代码修改 -> verify: 使用该轮真实 Git 树差异计算文件与增删，点击打开对应版本，缺失证据不显示推测结果。
- P1 查看工作流 -> verify: 当前运行阶段与执行角色来自同一次执行，可检查详情，不把过期状态当作实时进展。
- P1 离开会话再返回 -> verify: 后台完成不切换当前对话，未读可找回，已读不重复提示，刷新与切换不串项目。

## 验收记录

- 对话区的等待、计时、停止、失败重试、步骤折叠、历史快照、单轮差异、回退和后台未读在 Docker Chromium 中通过。业务场景 45/45，界面中英文各在 1440、603、390 像素宽度检查 14 个状态，共 84 个画面，已核对 57 份 Trace 和 57 份录像。
- Web 构建、资源体积、类型检查、91 个单元测试文件和中英文手册检查通过。合并前检查 54 通过，1 跳过。
- 以 `27d578e2` 为基线，macOS 自动验证后端 1770 通过，1 跳过，5 失败。原失败用例需要 Linux procfs，按相同测试节点在隔离 Linux 容器复测 5/5 通过。保留分平台结果。
- 浏览器使用模拟 API。另以临时 Git 仓库核对两轮变更独立统计。未调用真实模型，未运行全量 pytest。

使用说明见[Web 对话和交付](../../docs/manual/06-web-observability-e2e.md)。本地实现说明为 `docs/impl/main-agent-context-tools.md`。本地验收目录为 `reports/main-agent-response-20261213/`，含 `index.html`、`submitted-source.json`、`run.json`、`docker/checks-summary.json` 及 `linux/summary.md`。
