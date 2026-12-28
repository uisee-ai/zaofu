# 从当前代码重写 ZaoFu README

> 状态: active

用户要求在新 worktree 审阅当前代码并重写 README，覆盖安装、使用与架构。以 dev_nightly_1225 的 b82f8476 为起点，排除 docs/，沿用仓库已有的英文和简体中文入口。仅修改 README 与本任务记录。

- 审阅安装元数据、CLI 注册和运行路径、Web、状态归属与测试 -> verify: 逐项核对用户可见入口、默认值和权限边界。
- 在隔离环境从源码安装并试用入门步骤 -> verify: 命令与实际输出相符，区分本机验证和需真实 Provider 的操作。
- 更新 README.md 与 README.zh-CN.md -> verify: 核对两种语言的流程、链接和命令，确保不依赖 docs/。
- 运行仓库文档层检查并复查差异 -> verify: 记录基线、结果和未覆盖项，改动仅限批准范围。
