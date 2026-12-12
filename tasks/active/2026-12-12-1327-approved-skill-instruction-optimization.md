# 优化 ZaoFu 开发指令与 Skill

> 状态: active · [批准的 Spec](../../docs/spec/approved/skill-instruction-optimization.md)

以 `eb5578b1` 为批次起点。按 Spec 的五项验收执行，先提交实现，再归档任务并回填实现提交。
不推送、不合并，不改变旧的本地草案和历史任务。

- 整理 AGENTS、Claude 分项规则、生成器和任务追踪 -> verify: 指令契约与临时 Git 仓库验证。
- 更新开发 Skill 与验证范围选择 -> verify: 规划、基线、旧流程回归及镜像检查。
- 统一 Main Agent 权限与文档方法交付 -> verify: 角色、重试、文档绑定及普通对话测试。
- 明确发布清单与项目发现来源 -> verify: API、构建和 Docker 浏览器业务断言。
- 建立双语评测与反馈流程 -> verify: 分离选择和执行，记录真实证据与局限。
