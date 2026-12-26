> 状态: done

MainBot 发起人计量
- 经过 Gateway 签名的 MainBot 请求 -> verify: 后台运行仅继承发起人和对应执行号，权限不继承。
- 执行并同步回执 -> verify: 实际 Runtime 上报身份，未认证来源保持空值。

> 实现 commit: 96b86ce9 fix: carry verified MainBot initiators into managed usage receipts

验收记录

- 本地 MainBot 与回执相关检查 90 项通过。按锁文件校验、安装 Web 依赖后，`npm run typecheck` 和 `npm run test:unit` 均通过。
- GPU 试点的 10 个工作区均通过浏览器完成一次新版 MainBot 调用。9 个选择 GPT 6.3，1 个选择 GPT 6.2。运行端回执具有可信发起人，控制面按会话匹配后归属到 10 名成员，新版已知用量合计 456,616 tokens，含先行验证。无可信发起人的旧回执不推测归属。
- 扩展测试 4,927 项通过，36 项失败。基线快照用同一测试名单复跑，36 项同样失败，包含 Bubblewrap 无权配置回环网络。未变更宿主权限或关闭隔离。此项归档仅覆盖已验证的发起人传递流程。
