# 复核返工准入后避免重试旧候选

> 状态: done
> 实现 commit: 83c2b43d fix: stop redundant discovery retries after their exact gap enters implementation

- 已授权监工和修复构建问题。发现复核缺口已派发开发，但 Run Manager 再次扫描旧候选。
- 核对 `evt-7cd5b5645407` → `evt-9e3146e79908` → `evt-05bad345f53e` 及 `evt-2853faed6d9d`。复现同一来源重复派发。补充实际调度入口及错误身份反例，确保只有已被准入返工覆盖的旧复核可由内核结束。

## 验证结果

- 复现：真实事件截到 `evt-2853faed6d9d` 前，修复前会发起同候选复核，修复后为 `handled_by_gap_plan` 且恢复检查点为 0。重复 reader 的清理证据只有 `evt-5fea9c9134ec`。
- 聚焦测试 323 通过、1 跳过，门禁 55 通过、1 跳过，冒烟 10 通过。相对 `762c3ffd` 的自动层 5404 通过、9 跳过、2 失败。与原始基线比较失败用例完全相同，均为 test_reader_restart_checkpoint 的已知断点恢复用例。未放宽门禁。真实提供方单列。
- `evt-3b255afb00ac` 确认控制器恢复。内核使用已有取消路径自动关闭冗余复核 `evt-1ef3503021a8`、`evt-c228476d565f` 和 `evt-721e0b15c859`。原开发进程保持不变。人工提醒已通过受控动作处理 `evt-49b640dfbe9b`。实际开发提交 `a9c0df3b` 由 `evt-56af46430183` 报告，不计为产品验收。
