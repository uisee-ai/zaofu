# 补齐 Loop 与 Traces 的执行复盘能力
> 状态: done
> 实现 commit: f20aa469 feat: restore stage replay, task signals and trace evidence controls

按审核意见保留新版工作台和左侧导航。只读，基线为 6e02da51，合入最新 nightly 后推送。

- 恢复辅助事件 -> verify: 有尝试和无尝试的任务均可按类型、时间、异常筛选并分批查看全部信号。
- 恢复阶段、闭环与回流 -> verify: 阶段、条件、尝试可回放，支持跳转和旧链接恢复，明确缺失的归属。
- 对比计划与实际 -> verify: 逐批对照，标出未观察和仅在范围外观察的任务。
- 恢复压缩间隔和密集区间操作 -> verify: 长间隔切换不改变原始时间，密集记录可展开且限制初始渲染。
- 证据及异常 -> verify: 查看开始、结束、来源事件的脱敏记录，异常循环和故障可定位。
- 整合最新目标 -> verify: 聚焦测试、构建、浏览器和远端提交核对。

## 验收记录

- 本批起点 `6e02da51`，按未提交改动以 HEAD 运行 `dev-verify.py plan/run`，183 项通过，Web 类型及单元测试通过。
- 另跑投影、读路径、Loop 与 Trace API 等 7 个文件，104 项通过，1 项按标记未选。预合并检查 55 项通过，1 项跳过。翻译、字体、生产构建及体积检查通过。
- Docker `mcp/playwright:latest`，Chromium 149.0.7827.0，Playwright 1.59.1。四组页面共 15 项通过，覆盖未配对信号、旧书签、阶段回流、密集重试、故障和原文关联，拒绝跨任务与冲突运行。
- 在仓颉只读快照复核 14 个任务、80 次尝试、2,329 条辅助信号，核对结束 #13541 和来源 #13528。快照缺少明确阶段归属时只显示最后观测时间。新增事件引用另由 API 测试和界面用例验证。
- 本地证据在 `reports/monitoring-parity/`，包括 `dev2.log`、`py.log`、`gate.log`、`build-final.log`、`browser-final.log`、`retry-real.log` 及截图。未触发真实 Provider 和部署。
