# 第二期工作流预览的配置来源和模型选择

> 状态: done
> 实现 commit: dace37cb fix: resolve preview profiles from the project and honor review model selection

用户授权执行下一阶段、代为处理输入及修复构建问题。当前已绑定第二期 PRD，配置仍引用首期，修订入口返回 422。不得改写私有提案或运行状态。

- 带相对 Profile 路径的项目预览 -> verify: 以项目配置文件位置解析候选正文，即使私有目录存在同名干扰文件也不读取它。
- 在审核入口显式指定提供方、模型和推理级别 -> verify: 只读修订收到指定参数，无显式选择时沿用原默认值。
- 8001 实际修订 -> verify: 可读预览，核对第二期路径及模型，原 PRD 验收与审批保留。

## 验证结果

- b775efce 复现 HTTP 422 和显式 model 丢失。修复后两项 HTTP 测试通过。定向 109 项通过，dev-verify 15 个文件 130 项通过。门禁 55 项通过、1 跳过，冒烟 10 项通过。
- 8001 实际请求 prepare-TASK-PRD-EB26F5C2-a2e8eaa93c5cb0b0 的同一字段可读。指定 Gemini 4 Neon XHigh，仅将 config.0.prdRef 修订到第二期文件。新提案 R3 与原配置对照，仅有批准的 PRD 路径和全栈标识差异；11 条验收不变。配置应用提交 fcb3d3e，全部角色解析为 antigravity / gemini-4-neon-xhigh / xhigh。
- 首次提交等待运行环境超时，核实配置落盘、控制器就绪、尚无调用后，以同一提案重新提交。唯一受理 evt-a457fc269ee2、调用 evt-2c9617856303。agent-browser 通过实际页面观察 Running · R3。本项只验证准备和提交，不裁决产品。
