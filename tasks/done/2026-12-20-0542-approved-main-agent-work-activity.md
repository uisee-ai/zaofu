# Main Agent 工作过程显示
> 状态: done
> 实现 commit: 69954a16 fix: show only actual Main Agent work and confirmed context transfers

- 对照本机 T3 Code 和 Orca 的完成行与会话边界 -> verify: 确认纯文本、工具、接力和清空的可见条件。
- 调整 Main Agent -> verify: 纯回复无空折叠，展开只看实际过程，失败诊断和显式边界保留，不按模型名猜测接力。
- 运行相关测试和内置浏览器验收 -> verify: 检查普通回答、真实工作、会话切换和刷新后记录。

## 验证结果

- 对照 T3 Code b7d2c80ab9 的 MessagesTimeline.logic、V2LifecycleRow、TimelineUserMessageRow，以及 Orca be373551f3d 的 native-chat-turn-fold 和 NativeChatTranscriptRow。只读源码核对，未运行这两个产品。
- macOS 内置浏览器访问隔离项目 http://127.0.0.1:60155，使用真实 Codex GPT-6-Astra 和 Antigravity Gemini 4 Neon。对同题新建会话，回答仅显示三个 UNKNOWN。读取 README 产生可展开的 Worked for 8s，展开只显示实际命令和结果。
- 切换模型未产生虚假交接。历史实际传入后，接收问题上方分别标记 Codex → Antigravity、Antigravity → Codex。压缩和清空后刷新，两条接力、一条压缩、一条新会话线均保留且不重复。仅展示确认传递的跨 Provider 历史，不新增待处理或失败接力状态。
- 测试先复现缺少交接，再验证通过。会话测试 9 项通过，Web 单测、类型检查、构建及体积检查通过。合并前检查 55 项通过、1 项跳过。未运行 Docker Playwright。
- dev-verify 广域回归通过 1,919 项、跳过 1 项、失败 11 项。在 b671f551 上复跑 4 个对应模块，86 项通过、11 项失败，失败列表逐项一致。
- 本机 8001 更新后就绪检查和 HTTP 入口通过，前端产物与隔离实例逐文件一致。本地证据 main-agent-worked-20261220T054220Z/work-activity.html 含原图及 11 张实测图，已验证放大和展开。
