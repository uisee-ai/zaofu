# Main Agent 公开进度与回复时间线
> 状态: done
> 实现 commit: 202e0c1a feat: interleave public Main Agent progress with expandable timed actions
> 补修 commit: 7313b64d fix: keep active waits visible and clean up Main Agent replay labels

- 运行中从准备、公开说明、工具到新一阶段 -> verify: check 按发生顺序保留上下文，命令结束后切回当前活动，既不暴露内部推理也不把等待审批当执行。
- 逐组展开命令和工具 -> verify: check 相邻命令独立展开，保留时间、执行对象、失败明细，刷新后不重复。
- 接收正文并完成 -> verify: check Worked 标题收起过程，展开后可核对统计与可恢复错误，整轮失败、停止、无工具回复保持清晰。
- 滚动、动效与本机复查 -> verify: check 流式更新跟随底部，用户回看时不抢滚动，窄屏、中英文和减弱动态效果正常，本机原会话仍可试玩。
- 完成后在本机用同一份提示词同时对比 ZaoFu Main Agent 与 T3 Code -> verify: check 实测两个新项目的首条反馈、公开执行过程、工具、完成状态和游戏交付。

## 实测与验证

- 本地分支 `dev_nightly_1220`，起点 `1786a782`。在区分大小写的 APFS 副本运行验证，逐文件核对与工作树一致。实现只涉及公开进度事件、Main Agent 的回复展示和测试。没有修改任务栏和调度。
- 本机 T3 Code 与 ZaoFu 使用 GPT-6-Astra、Medium 和独立可写工程，复用上一轮《星灯守夜》原题同时发送。T3 提示本机 Codex 0.154.0 低于建议的 0.159.0，任务完成。约第 10 秒双方都显示了公开说明。界面用时分别为 3 分 42 秒和 3 分 21 秒。各新增一个 index.html。ZaoFu 刷新后保留两段说明、分组与时间、编辑和测试步骤，完成默认折叠。两端真实试玩入口均可启动及暂停，旧会话可预览。
- 实测以 `202e0c1a` 为准。补修在原历史中复核隐藏浏览器控制标记及长命令显示，在受控时钟场景验证静默期间同时显示思考中与最近更新时间。未将回放计作第二轮真实请求。
- Web 构建、包大小、类型、文案、样式和单元测试通过。Docker mcp/playwright:latest 和 Chromium 149.0.7827.0 最终 48 项产品用例、4 项游戏测试及 2 项报告检查通过。部分自动化运行的 iframe 首次点击未命中，回复用例现先确认按钮进入视口、移动指针再点击一次，保留行为断言。游戏测试在原页面执行基础交互，另用内存副本模拟碰撞和读取位置。未测手机真机、声音与云端。
- 基线为实现前 HEAD 的扩展 Python 验证共 1859 项通过、1 项跳过、15 项失败。15 项均在未修改基线失败。Linux 重跑这些用例和关联测试共 35 项通过，1 项读者快照超时，未改基线亦超时。补修以 `202e0c1a` 为基线的 Web 分层验证通过。
- 本机证据在 `reports/response-timeline-20261221T142444Z/`，包含可离线试玩的 `report.html`、真实截图、`evidence/samples.json`、分层验证回执、浏览器日志与失败 trace。测试预览端口 18797 单独清理。本地审核项目通过 `http://127.0.0.1:18649/?project=replay-zaofu-953b014f&page=chat` 保留。
