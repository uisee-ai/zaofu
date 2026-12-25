# Cangjie 验收后的返工校验与交付卡

> 状态: done
> 实现 commit: 361af8b6 fix: validate discovery gap tasks before submission and track dispatched replans

## 目标

监工期间处理阻塞与错误重试。按当前冻结版本 `15304e50` 检查被接收的返工数据、重写通知、真实派发和交付卡，不代替评审判断，不扩大候选范围。

## 复现与边界

- 第一次交付检查指出 AC-13 指标格式错误。返工单中验收子项 id 和 acceptance_id 不一致，`evt-30cff0d80224` 记录 TASK-08-R1.acceptance is required，但新请求 `evt-9ea1a8a05976` 只含产品发现。应在提交前复用既有返工计划校验，并将内核的格式错误带到重写说明。
- `evt-a577980ba992` 已派发，交付卡显示旧 blocked 同时列出 flow-discovery 活跃。只有同一运行、候选、分组和阶段的可追踪新派发可以替代旧失败。保留原事件和独立故障。
- 验证正常与异常输入、校验只读性、交付卡实际 API 和 agent-browser 页面。不调高重试上限，不把失败计为通过。

## 验证结果

- 原先的只读提交校验接受了无可解析验收文本的返工任务，重写通知同时丢失格式诊断。原交付卡把上一轮失败和正在工作的 flow-discovery 同时显示。两项校验反例和实际交付卡测试修复前均失败。
- 回放 `evt-30cff0d80224` 及之前的事件，新反馈第一条为 `TASK-08-R1.acceptance is required` 和修复说明，保留原有全部产品发现。内存副本只对齐三条子项身份后，既有校验读取三条文本。原事件和候选不变。
- 从 `de2d46f7` 起，416 项定向通过。自动选择 440 个文件，6,172 项通过、9 项跳过。Web 类型与单元检查通过。另跑预合入 55 通过、1 跳过和流程冒烟 10 通过。
- 17:24:36 UTC `evt-0bf6737f10f3` 核对控制进程加载 `361af8b6`。agent-browser 在同一个 8001 页面以原生 Chrome 对比，重写期间从 blocked 恢复为 running，活动角色始终为 flow-discovery。隔离浏览器只为该项目的交付列表 GET 附加认证。此次检查未提前裁决新结果。
