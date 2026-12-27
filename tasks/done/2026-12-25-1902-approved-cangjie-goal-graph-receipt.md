# 已交付的 PRD 总任务完成凭据显示

> 状态: done
> 实现 commit: 9d3a3d54 fix: show the settled workflow parent receipt in the module graph

- 用户指定的模块图在全部工作完成后，14 个子任务有证据，总任务 TASK-PRD-D7BEE9FD 显示 Evidence Missing。
- 核对最终裁决、交付、内核完成凭据与总任务绑定。只读展示内核可证明的完成，保留伪造、外部或残缺回执的报错。验证完整请求入口、历史查询与实际浏览器。

## 验证结果

- 最小图与请求 API 在修改前均报 Evidence Missing。20 个新增回归、144 个聚焦回归和相对 0a62ebc4 的 306 个自动化测试均通过，Web 类型检查和单元测试通过。预合并门禁 55 通过、1 跳过，冒烟 10 通过。
- 内核原始记录重放，实体 15 个全部完成，内存视图撤掉总任务证据则恢复 Evidence Missing。原链接上用 agent-browser 实际复测 Completed、15 Done、0 Evidence Missing，展开详情可见 `evt-a8342af32b80` 与 `evt-f1cadcaf1482`。
- 终态变更时曾有整图请求超时，稳定后重载 Web 并核对最终快照成功。大账本并发读取耗时另记，未更改系统超时。
