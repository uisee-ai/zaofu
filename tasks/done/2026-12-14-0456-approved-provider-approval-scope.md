# Main Agent 工具审批作用域与双 Provider 验证

> 状态: done
> 实现 commit: 46d02d05 fix: require native Antigravity review for workspace edits in Ask

范围为 1213 的 P0-1、独立的 Team 与 Walkthrough 交互原型。基线为 53b486d5。实测范围为本机和 .142 隔离工作树。ZaoFu 通过 GitHub 同步功能分支，zao-test 的 GitLab 离线。

- 调换 ACP 选项顺序、去掉一次性选项 -> verify: 单次授权和拒绝都不会变成持久决定，无法表达时安全取消。
- 切换会话、工作树或 Provider，停止或超时后重放 -> verify: 会话授权不跨边界，失效审批不再生效。
- 在本机 zao-test 运行 Codex，在 .142 的同一文件树运行 Antigravity CLI -> verify: 对照决定、原生回传和文件结果，记录真实运行环境与未覆盖项。
- 操作独立 HTML 原型 -> verify: 能切换 Team 视图、处理示例审批、查看交付证据并提交模拟反馈。

## 本地验证记录

- 首次实现 `9c1afb00 fix: scope Main Agent tool approvals to live provider requests`。临时授权绑定原生请求，会话授权按输入、会话、项目、工作树和权限隔离。

- Codex CLI 0.172.0 和本机独立的 zao-test 工作树（11039ad）完成实测。刷新审批卡之后一批一拒，原生回执分别为 `accept` 和 `decline`。两个重复答复均未再次消耗，核验了实际文件内容并清理了标记文件。
- 会话授权验证使用同一原生会话。相同补丁再次申请没有弹出第二张卡，换文件后重新审批，拒绝没有落盘。首次复测模型自行停下，补充 Ask 权限说明后，原自然语言请求的三轮均通过。
- 从正式 WebChat 路由发起并停止待批回合，进程回执确认终止。重建应用仍保留原请求的补丁，重放原审批返回 HTTP 409。
- Antigravity CLI 1.5.30 已启动，真实 ACP `session/new` 返回 `Authentication required`。已覆盖模拟 ACP 子进程的允许、会话授权和拒绝。经用户授权，使用下述 .142 已登录环境完成真实审批验证。
- 193 项聚焦测试、Web 构建、两项审批恢复浏览器测试通过。哨兵门通过 54 项、跳过 1 项。使用本机 Git 2.56 及配套模板，系统 Git 2.34 不支持现有工作树查询所需的 `-z`。
- Chromium 149 在容器内验证交互原型桌面与手机布局、成员视图、审批、停止、反馈和版本切换。交付预览采用独立示例数据，未上线 Team 或 Walkthrough。
- 本机工作树内的 `reports/approval-scope-1213/approval.html` 收录真实卡片截图及回执，`index.html` 为可交互原型。外围项目列表使用测试夹具，浏览器按钮直连真实 WebChat 答复接口。原型与取证文件均为本地资料。
- 同一聊天的 Plan → Ask → Plan 三轮真实 Codex 验证通过。两个 Plan 回合未请求审批，Ask 仅一次，拒绝后未写入文件。
- 以 53b486d5 为基线，使用 Git 2.56 自带启动器在隔离环境执行 dev-verify 选测。2,380 项确定性测试通过，26 条警告。ACP 和 Codex 协议测试均包含在内。

## 节点补验

- 在 .142 的隔离工作树复测 9c1afb00 -> verify: 原生命令能一批一拒，文件编辑却在 0 张审批卡时落盘。显式的独立 CLI 规则能触发真实编辑审批。
- 将按回合隔离的写文件与命令规则接入 Antigravity Ask -> verify: 未注入测试配置的原生文件编辑与命令都回传单次决定，拒绝不落盘，保留全局配置及已有拒绝规则。

- 在基于 53b486d5 的功能分支推送并拉取 46d02d05，节点使用独立工作树与 zao-test 11039ad 文件快照，Git 树哈希同为 `5f89cc34d5cd5cd8365a3e7a00c9adebebbf7931`。原 Dashboard 未重启。
- Antigravity CLI 1.5.30 实测。文件编辑 c976e2 与命令 a5ea04 两组均在原生会话恢复后重新询问。刷新页面再操作真实 WebChat 审批卡，四次答复均返回 HTTP 200，原生分别收到 `allow_once` 和 `reject_once`。四次回放均未重复消费。磁盘复核仅两个获批目标存在且内容一致。
- 停止待批编辑 c3761f 返回 HTTP 200，子进程终止且回合取消。重建应用后原补丁仍在，旧审批返回 HTTP 409，第三个目标未写入。节点全局设置校验值一致，临时权限目录无残留。
- 以 9c1afb00 为基线的增量选测 600 项通过，Web 类型检查和单元测试通过。聚焦测试 60 项通过，哨兵门 54 项通过、1 项跳过。节点协议测试通过 32 项，测试导入依赖采用临时缓存 Claude SDK 0.2.179。真实 Antigravity 通过节点原生 CLI 运行。
- 本机 `reports/approval-scope-1213/approval.html` 内含六张审批截图、原生回执、停止重放和磁盘核对。容器 Chromium 已验证图片、详情、移动布局与原型链接。外围会话列表用夹具，浏览器通过 SSH 隧道直连节点隔离 WebChat 的答复接口。未验证原 Dashboard 完整部署。
