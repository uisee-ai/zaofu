# Managed project startup and nightly regression recovery

> 状态: done

> 实现 commit: 5d6581e8 fix(controller): initialize managed projects and confirm lease-bound watcher readiness

> 实现 commit: 6ea1babb fix(runtime): scope gap conflicts, fence answer replay and update nightly contracts

> 实现 commit: 5e6267e0 refactor(web): share validated project initialization across managed flows

> 实现 commit: dcc1ad0f fix(webchat): recover queued answers only for their original provider attempt

## 批准范围与验收

修复本机 k3s 试点中的受管项目初始化、按轮授权下的启动、租约就绪确认和已加载项目上报。复现并修复 nightly 回归，保留单机行为和受管授权边界。

- 新建两份默认 Issue 项目 -> verify: Docker Playwright 通过员工入口初始化均返回 HTTP 201，新项目各有独立 Git HEAD，加入测试程序后配置摘要不变。
- 加载、重复加载、卸载并在新代次重载 -> verify: 两个项目各有一个匹配的监听进程和一条有效租约。两次卸载后加载数均降为 0，最终重载后各为 1。
- 为两名测试用户并发执行独立游戏程序，再经 Kanban 对弈 -> verify: 三轮均为九步和局。最后一轮两个项目共 11 个回合均在 Controller 可查，两个项目与四个会话在浏览器逐行核对通过。
- 核对部署和用量 -> verify: 本机四个工作台可访问，每个实例比对 1,977 份业务文件，均与 dcc1ad0f 一致。最后一轮复用第二轮初始化的项目，Codex 直连 CPA，两个账号的八条和七条请求共 246,057 Tokens。三轮共 45 条、738,025 Tokens，CPA、Controller 账本与团队扣量一致。Runtime 缺少完整请求身份，不能将这些收据逐笔分配到会话。

## 本地回归

- 原 69 项失败用例复测均通过。受管项目与租约 54 项、Web 初始化 66 项通过。合并前检查 54 项通过、1 项跳过。各组有重叠。
- 以 aabfd4d9 为基线的首次扩展回归有 11,391 项通过、19 项跳过、1 项失败。失败是中断后已保存回答的恢复。修复后验证仅原调用可以恢复回答，旧回答不能唤醒新提问。
- 以 5e6267e0 为基线复测 147 个相关测试文件，1,592 项通过，包含原失败用例。Web 类型检查和单元测试通过。未重复执行全部扩展测试。
- 自动测试使用隔离环境，真实模型验证仅使用云端试点账号。缺少 skillevaluator，未执行可选技能兼容性评估。未复测 Channel 和 Web Terminal。
