# 重复授权验收的冻结来源与受控恢复

> 状态: done

限定在本轮隔离 worktree。连续两次授权重验后 Web 触发事件丢失来源，阻断真实 Discovery 的产品验收。

- step -> verify: 使用独立写入端复现二次重验，验证同一原始冻结、提交及方案摘要，下游只认可新的内核派发。
- step -> verify: 原生冻结被替代、版本不一致、来源不可信或工作流不一致时拒绝错误关联。
- step -> verify: 对历史缺失来源的触发事件只允许通过受控动作重新发起验证。保留原记录，用隔离项目的真实事件重放并跟踪新裁决。

> 实现 commit: f07230dc fix: preserve kernel provenance across repeated candidate verification retries

- 使用独立写入端复现二次重验来源丢失。增加受控调用、跨运行、缺失来源、过期冻结、伪造或错误来源、版本与执行批次不匹配等正反例。以 5cc934c4 为基线的自动层通过 249 项。
- 以 9409fc2c 为基线重新跑整批 dev-verify。Python 8099 项通过、9 项跳过，Web 类型与单测通过，合入检查 55 项通过、1 项跳过，冒烟测试 10 项通过。日志保存在 1217-prd52-20261219T171242Z/resumed。
- 隔离项目中用正式 Web 操作恢复 evt-bc6af7a687a3，保留所有旧结果。原始触发事件 evt-bbf810c530dd 仍无内核来源，旧批次仍无法进入产品验收。新内核触发 evt-96531354f03e 关联原冻结 evt-c278da9a34b0，真实重派三路验收 evt-b9fab731fdff。Flow Discovery 复验 3 条路径、8 项断言，正式通过 evt-ab5a87e0f2ff。未修改验收准入规则。
- 本地 docs/impl/reader-recovery-receipt-scope.md 已补充操作边界，该路径受忽略规则限制，不在提交中。
