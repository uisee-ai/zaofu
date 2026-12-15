# Main Agent P0/P1 验收跟进

> 状态: done

> 实现 commit: 71762a63 feat: verify Team outcomes, preserve model effort and replay ticket edits

基线 dev_nightly_1213 的 40665372。仅本轮批准的 P0/P1，核对其余参考方向，排除 Boost。GitLab 离线。实施说明见 docs/impl/agent-delivery-verification.md。

- step -> verify: 同一父聊天中批准、拒绝和取消不同成员，按回合区分执行状态、审批决定、冻结文件差异，核对停止边界和旧请求。
- step -> verify: 回归后改变工作树，列明偏移文件和历史证据，禁止验收，恢复后可重新核对。
- step -> verify: 模型在同一聊天内切换再重开，保留明确选择的推理强度，跨聊天隔离且不扩大权限。
- step -> verify: 选择第二个工单浏览器场景，检查创建、刷新、编辑、再次刷新及持久化，区分场景证据，保留原场景。
- step -> verify: 复测受控的 Codex、Antigravity 审批，记录真实与模拟结果和剩余范围。

## 验收结果

- dev-verify 以 40665372 为基线，271 项 Python 测试通过，12 条依赖警告。Web 类型检查、单元测试、构建及包体检查通过。Chromium 容器中 34 项前端模拟用例通过。预合并检查通过 54 项，公开导出不包含 docs/design，跳过 1 项。
- 本机 zao-test 临时副本真实运行 Codex。主任务与三位助手在重开前后均有四张待审卡。A 允许一次，B 拒绝，主任务与 C 停止，只有 A 新增文件。停止瞬间只读评审前后尝试号相同，最终完成。重放旧卡返回 409。
- 远端独立实例真实运行 Antigravity CLI。允许、拒绝、停止对应净变更 1、0、0，重放返回 409。Codex 与 Antigravity 往返后三轮均 High、Plan，档位下线的提示由浏览器模拟目录覆盖。
- 双筛选与持久化两组都完成故障复现、补丁批准、真实模型回归、Playwright 独立验证、HTML 下载和验收。新增偏移文件后旧验收返回 409，恢复后在原弹窗核对成功。
- 本地验收材料在 reports/agent-acceptance-p01-20261215-1114/index.html，63 张交互截图、6 段录像和两份交付原件已离线核验。实施笔记与报告属于本地忽略范围。
- 未执行全仓测试、GitLab、发布或生产部署。Team、浏览器、Goal、访谈、Learn 仍有参考产品范围差距，Schedule 只复用现有调度。Boost 未纳入。
