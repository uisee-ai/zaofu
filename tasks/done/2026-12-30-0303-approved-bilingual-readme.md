# 让双语首页展示从需求到交付的完整过程

> 状态: done

批准范围为更新中英文 README。保留现有双语视频和演示入口，不发布尚未审片的进阶案例。

- 展示协作、长任务、验证和交付路径 -> verify: 对照实际导航、工作流与产物说明，区分报告和代码交付。
- 说明各助手的能力、部署方式及首次使用路径 -> verify: 核对提供方、安装参数与双语快速开始。
- 检查双语链接及素材 -> verify: 从隔离检出执行聚焦仓库验证与手册测试，确认公开文档不依赖本地报告。

> 实现 commit: 9b73d214 docs: walk through verifiable multi-agent delivery in both READMEs

## 验证结果

- 与基线 f5d546e7 对照，仅更新两份 README 和本任务。双语页面保留同一张 1920 × 1080 的截图和对应语言的 42 秒演示，现有教程和架构链接不变。
- 对照工作项、Team、Swarm、Main Agent 提供方、技能菜单与安装模式。明确仅报告与合入后的核对方式，增加首次对话及可检查的预期结果。
- 隔离检出对相同文件执行 dev-verify.py plan 和 run --base HEAD，10 项通过。另执行 tests/test_manual_docs.py，14 项通过。git diff --check 通过。未执行安装或真实服务端的端到端交付测试。
