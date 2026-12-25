# 工作流图页面标题回归修复
> 状态: done
> 实现 commit: 8bf626e5 test: assert the Work items heading in the workflow graph

本次在已验证的 P1–P2 基础上修复工作流图遗留的浏览器测试失败，再按用户要求合入 dev_nightly_1225 并推送。

- 核实标题契约 -> verify: check 当前工作流工作台的页面标题、图工作区及浏览器失败记录，精确匹配唯一标题。
- 运行回归 -> verify: check Docker Chromium 原失败用例、同组图视图和相关预览测试全部通过，保留业务及布局断言。
- 集成核对 -> verify: check 基于 1225 目标提交检查改动和预合并门，合并后再次验证并核实远端。

## 验证结果

- 在 5587c285 使用 Docker Chromium 149 复现原用例失败。页面元数据已将 workflows 映射为 Work items，快照中存在同名一级标题。修改第 55 行的精确名称与标题级别，仍要求仅匹配一次。页面实现及图布局、切换与实时刷新断言未更改。
- 修复后运行 workflow-graph-redesign、workflow-preparation 和 workflow-preview-review，7 项全部通过。使用隔离 HTTP 服务及模拟供应商，未调用真实模型。
- 相对本地 dev_nightly_1225 的 090daccc，整批受影响回归 2,504 项通过、10 项跳过，Web 类型检查和单元测试通过。源与目标预合并门均为 55 项通过、1 项跳过。合并后复验、远端核对和归档单独记录在本次交付证据中。
