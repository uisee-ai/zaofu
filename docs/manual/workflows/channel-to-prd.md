# 从频道讨论到 PRD

[English](channel-to-prd.en.md) · [工作流](README.md) · [Team 与 Swarm](team.md)

## 开始讨论

选中项目，在左侧 **Channels** 下点 **New Channel**。填写显示名称，例如 `Counter review`，按需填写 ID，例如 `counter-review`，再点 **Create Channel**。已有频道可以从 **Open Channels** 进入。围绕同一个问题时，尽量在原话题中继续。

[![创建本地频道时填写名称和可选 ID](../assets/tour/channel-create.png)](../assets/tour/channel.mp4)

试着发送「如果输入全部是空格，应该输出 0 吗？」示例在刷新后仍能看到消息，下方显示 **Recorded · No member was notified**。这表示消息已记录，当前没有通知任何成员。请先检查成员人数和默认回复人。

[观看创建频道并发言](../assets/tour/channel.mp4) · [查看消息回执](../assets/tour/channel-discussion.png)

## 单独询问已关联的评审者

1. 回到[派工时的 Team](team.md#指派一名评审者)，点 **Link to Channel**，输入队名 `Counter review`。选 **New Channel with this name** 或已有频道。核对选中的成员，新建频道时点 **Create and link**。此前的消息和审批留在原对话。
2. 点击团队旁的 **Channel**，选择 **Private** 和 **@Input review**。在频道时间线也可以从输入框旁的 Swarm 入口重新打开。确认 **Ask · Read only** 和 **Private · Only @Input review**。
3. 输入「如果只输入空格和制表符，命令行应该输出什么？」点 **Send**，查看成员回答（单独一行 `0`），再点 **← Channel**。私下问答不会出现在频道时间线里。要分享结论，请先检查可公开的内容，再单独发布。

[![Codex 评审者在频道时间线之外回答私下提问](../assets/tour/follow-answer.png)](../assets/tour/follow.mp4)

[关联成员](../assets/tour/link.mp4) · [核对关联目标](../assets/tour/link-destination.png) · [观看私下追问](../assets/tour/follow.mp4)

## 选择成员和讨论方式

打开 **Members → Add role / member**。选择成员类型、模型服务、角色、上下文和权限。做评审时可以先用只读权限。核对读取、发言、总结和提出工作流的权限，再点 **Add to Channel**。要向特定成员提问，用 **@** 指定对方。也可以请 Main Agent 提议创建包含产品、架构和评审角色的 PRD 讨论组，先核对成员与预算，再确认建组。

[![频道设置中的讨论模式和启动按钮](../assets/tour/members-settings.png)](../assets/tour/members.mp4)

打开 **More → Channel settings → Discussion Mode**。录屏展示如何检查配置。实际调用成员需要相应的模型服务可用。

| 模式 | 怎样操作 |
| --- | --- |
| `conversation` | 自然讨论。定向提及成员，或配置默认回复人。 |
| `clarification` | 逐项补齐约束、边界和需要负责人决定的问题。 |
| `multi_lens` | 核对角色和预算，等在途回复结束，主动点 **Start discussion**，让多个角色独立分析并汇总。 |

## 评审并交接

1. 要求讨论得出可测试的结论，例如「空输入和全空格输入都应输出 0，各给一个用例」。检查汇总、剩余分歧和限制条件。
2. 有 PRD 草稿时，点 **Preview** 检查正文和版本。需要修改就继续讨论。由负责人批准选定的 PRD 版本，回到原话题核对来源回执。
3. 从 **More → Workflow** 查看交接选项。频道 PRD 获批后，可以关联已有任务，或在可用时选择 **Create Task from PRD**。核实任务引用的是获批版本。频道内提出工作流需要指定的负责人和 `propose_workflow` 权限。
4. 另行检查任务、路线和方案，再做[工作流启动审批](controlled-workflow-start.md)。[Chat 的 PRD 示例](../getting-started/first-verified-delivery.md)展示了另一条路径，点击 **Confirm & match** 后就可能生成任务和路线卡片。

## CLI 补充输入

稳定的低层消息命令是：

```bash
zf channel say CHANNEL-ID \
  --text "请补充失败场景，并由 @critic 复核。" \
  --member-id reviewer \
  --mention critic
```

Finalize、Owner confirm、成员权限和 Workflow handoff 当前主要通过 Web/Main Agent、
Feishu 或受控 action 入口完成，不应通过手写 `events.jsonl` 模拟。

## 观察与故障

重点检查：

- 原始消息是否仅入账一次，ACK/NACK 是否明确；
- 当前 product mode 是否为预期值；
- multi-lens 是否由显式动作启动；
- PRD ref、digest、revision 和 owner identity 是否齐全；
- receipt 是否回到 exact origin；
- Task/Workflow proposal 是否与 confirmed PRD revision 绑定；
- 非 Leader 或无权限成员的 handoff 是否被拒绝；
- provider 失败是否被去重并留下可恢复状态。

```bash
zf events --last 100
zf status --workers
```

## 完成定义

Channel-to-PRD 完成只表示：Owner 已确认一个有 ref/digest/revision 的 PRD，且来源收到
回执。只有随后创建真实 Task、批准 Workflow 并由 Kernel 执行，才进入交付闭环。

## 相关

- [15 Channel 深度使用手册](../15-channel-collaboration.md)
- [受控 Workflow 启动](controlled-workflow-start.md)
- [Feishu AI-Native Bridge](../19-feishu-ai-native-direct-bridge.md)

新建 Task 的交接默认使用 `prepare_workflow=true`：Task 确认后准备 Workflow YAML Preview，
再由 Owner 独立确认启动。可信项目目录在编译提案时绑定为 `target_root`；明确选择的目标目录保留，
不再只给旧的嵌套路由传目录。
