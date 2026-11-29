# 动态 Workflow 复盘 · Kimi Code、Antigravity 与 Codex

2026-11-28。对照 ZaoFu 工作树 `e8092c96` 和 Spec 218 的候选设计。本机 `~/workspace/kimi-code` 当时只有一个空 Git 仓库，Kimi 部分读取 Moonshot 官方固定提交的源文件。Codex 和 LangGraph 读取本机检出。Antigravity 对照 Google 产品指南与公开 Python SDK。文末记录了两个在本机直接检查的行为。[ZaoFu 演进决策](../spec/218-oa-authored-run-workflows.md#复盘后的演进方向)

## Kimi Code 如何决定下一步

| 用户选的入口 | 谁决定下一步，结果去哪里 | 对 ZaoFu 的启示 |
| --- | --- | --- |
| Python 版 Kimi CLI 的 `/flow:<name>` | `type: flow` 的 Skill 内含预先编写的 Mermaid 或 D2 图。FlowRunner 持有当前节点，把节点内容交给同一会话，决策节点从回复的 `<choice>` 选择已声明的边。到达 END 或步数上限时停止。该版另有 `/skill:<name>` 可直接把正文交给 Agent。[旧版指南](https://github.com/MoonshotAI/kimi-cli/blob/9ab1286b8fe4e6bcd116949a27ce5e0ac3389c82/docs/en/customization/skills.md#flow-skills) · [解释器](https://github.com/MoonshotAI/kimi-cli/blob/9ab1286b8fe4e6bcd116949a27ce5e0ac3389c82/src/kimi_cli/soul/kimisoul.py#L1839) | 已知流程可以保存、展示和重用。ZaoFu 已有预设。新任务按次编写的能力要用一个未登记的输入去验证。 |
| TypeScript 版 Kimi Code 的 Skill | 该版把 `flow` 列为手动调用类型，注册到 `/skill:<name>`。激活路径渲染正文后交给会话。通常的方法可以靠描述发现。两代 CLI 的同名字段有不同的执行语义。[当前命令](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/docs/en/reference/slash-commands.md#L166) · [激活实现](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/src/features/skill/skillService.ts#L68) | 方法正文由需要它的 Agent 读取。承担派发、准入和恢复的步骤在程序或预设里有稳定身份。 |
| TypeScript 版 AgentSwarm | 用户开启 swarm 后，主 Agent 提交输入清单和同一种任务说明，也可按已有 Agent ID 续做成员。工具把清单转成子任务。批处理器按索引存结果，每项结束时可通知调用方，工具收齐后再向主 Agent 返回批结果。[启动与续做](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/src/features/swarm/tools/agent-swarm/agentSwarmTool.ts#L122) · [成员结果记录](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/src/features/swarm/session/agentRunBatch.ts#L415) | 适合按实际发现的包、文件或差异建立同构成员集合。ZaoFu 应按业务成员键保存结果，运行时的 Agent ID 用于投递和追踪。 |
| TypeScript 版 Tower（实验） | `/tower on` 激活模式，用户在聊天里给目标。主 Agent 的 `TowerPlan` 把 mission 的范围、依赖和种类写入共享状态，之后按需派 worker 或 reviewer。调查以零差异关闭，产物验收绑定已提交的具体版本，代码交付检查独立评审、范围和 Git 状态。会话退出后可从磁盘的 mission、分支、worktree 接管，worker 需重新派发。[计划写入](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/src/features/tower/tools/plan/planTool.ts#L29) · [完成门](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/src/features/tower/protocol/missionGate.ts#L94) · [Tower 生命周期](https://www.kimi.com/code/docs/en/kimi-code-cli/guides/tower.html) | 先确定需要交付什么，再决定由谁签署。ZaoFu 对软件交付还需独立核验冻结候选、产品完整性和最终判词。会话重建应从本次操作、目标和有效回执接力。 |

Tower 也提供了按需加载的兼容性依据。支持动态工具的模型在会话中收到新增工具索引，再用 `select_tools` 取所需定义。缺少这种能力的模型在会话启动时可得到内联定义，开关中途变化时使用提示并在新会话取得新工具。这里测的是工具可见性。ZaoFu 应分别记录工具或 Skill 已列出、正文已读取、交付已验收，并为 Codex 和 Claude Code 分别验证提供方能力。[Tower 延迟工具的四种测试情形](https://github.com/MoonshotAI/kimi-code/blob/a731006e0204ffb2aafd5eb5b4f24996fbaaa3d8/packages/agent-core-v2/test/features/tower/towerDeferredTools.e2e.test.ts#L107)

## Antigravity 如何按次编写流程

用户输入 `/run-workflow` 或提出自然语言请求。主 Agent 读取编写用的 Skill，为本次目标写 Python。用户可先看脚本，现有授权策略决定是否还要确认。脚本在后台执行，子 Agent 在独立会话中接收显式输入，通过带 JSON Schema 的 `finish` 返回结果。SDK 可以接收已保存的脚本或装饰过的函数，将其交给产品的 `run_workflow` 工具。这些公开材料能核对编写接口与用户可见行为，跨进程重启后的逐业务操作恢复仍由 ZaoFu 自行验证。[Google 产品指南](https://antigravity.google/docs/dynamic-workflows/) · [SDK 执行入口](https://github.com/google-antigravity/antigravity-sdk-python/blob/97c5c53d0741c601ea8c2401497cad3b5ee8dc98/google/antigravity/agent.py#L375)

与上次复盘最相关的是回调的粒度。`parallel(items, fn)` 并行处理成员，按输入顺序返回结果，成员抛错会取消其他成员。`pipeline(items, fn)` 逐项串行。官方示例在同一成员回调中先读文件、再把结果送给该文件的 Agent。因此可以借鉴“成员内顺序、成员间并发”的表达。ZaoFu 正式 PRD 还需要不同身份完成 Impl 和 Verify，并在某项缺证时继续推进无依赖任务。成员的产品缺陷、缺证弃权与整个 Run 取消要有各自的后果。[编排原语](https://antigravity.google/docs/dynamic-workflows/#script-building-blocks) · [官方成员回调示例](https://github.com/google-antigravity/antigravity-sdk-python/blob/97c5c53d0741c601ea8c2401497cad3b5ee8dc98/examples/getting_started/workflows.py#L60)

## 本机 Codex 如何协作与恢复

| 源码中可核对的行为 | ZaoFu 的采用位置 |
| --- | --- |
| 本机提交 `065e18b0` 的 multi-agent V2 把任务名、指令、上下文继承方式及可选角色交给线程派生入口。`send_message` 只入队，`followup_task` 可以触发新一轮。等待可被消息、用户输入或超时唤醒。并发线程上限是配置，实际成员由请求创建。[派生](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/src/tools/handlers/multi_agents_v2/spawn.rs#L110) · [投递](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/src/tools/handlers/multi_agents_v2/send_message.rs#L36) · [续做](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/src/tools/handlers/multi_agents_v2/followup_task.rs#L36) · [配置](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/config.schema.json#L68) | 通知、要求执行和提交验收是三个动作。消息只携带操作和证据引用，WRC 负责占用执行位，正式判词走已有准入。8×8 表示可用容量。 |
| 冷恢复测试从持久线程图重建身份，后续请求可按需装入并唤醒指定 child。Code Mode 中的嵌套工具调用带有 cell、thread、turn 和 call 身份，再经工具运行时派发。[冷恢复用例](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/tests/suite/multi_agent_restore_tests.rs#L181) · [工具派发](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/src/tools/code_mode/mod.rs#L355) | Provider 的 thread/call ID 可用于找回会话或核对执行事实。Run、Task Map 代次、operation、attempt、目标版本与候选判词由 ZaoFu 绑定。换提供方时沿同一业务身份交接。 |

## 另外两项设计依据

- ICML 2024 的 LLMCompiler 让模型提出任务及依赖，由独立组件在依赖满足时派发。这个分工支持复用 ZaoFu 的 WRC 来接力。论文测量的是并行函数调用，ZaoFu 的收益应在自己的 A 快 B 慢案例中测量。[论文与作者](https://proceedings.mlr.press/v235/kim24y.html)
- LangGraph 在启用持久化时保存同一执行步中已成功任务的写入，恢复后可复用。同一 Pregel superstep 的通道更新在下一步才对其他节点可见。ZaoFu 可借鉴按成员保存结果，再沿自己的准入事件及时唤起 Verify。[持久化](https://docs.langchain.com/oss/python/langgraph/persistence) · [Pregel 执行语义](https://github.com/langchain-ai/langgraph/blob/5847733bcb186c26b32da5cc822eaf8a89deffeb/libs/langgraph/langgraph/pregel/main.py#L468)

## 本地核对与放行边界

| 核对对象 | 输入和结果 | 可以支持的结论 |
| --- | --- | --- |
| Kimi Tower 原版 `evaluateMissionGate` | 对固定提交直接调用纯函数，10 个合成输入符合预期。调查零差异成功、有写入时拒绝。代码缺评审、评审过期和依赖未完成均被阻挡，精确版本和已记录的干净 rebase 各按自己的规则通过。产物仅有代码评审时被拒，当前版本的产物接收有效，版本移动后需重新接收。 | 门控按交付类型和目标版本工作。ZaoFu 的冻结候选继续按自己的精确版本合同复核。该试验的边界是门控判定。 |
| ZaoFu 当前的纯调度投影 | 输入 A 的 Impl 已结束、B 的 Impl 在途，空闲的 Verify 位只选 A。再输入 A 的 Verify 已在途，颠倒操作记录的传入顺序重新计算，待派 Impl 和 Verify 都为空。 | 现有调度器已具备逐任务接力与重算基础。新程序的真实派发、进程重启、宿主补证、跨任务验收和交付仍须从正式入口验证。[调度器](../../src/zf/runtime/task_pipeline_reconciler.py#L205) · [现有并发回归](../../tests/test_task_pipeline_parallel_backpressure.py#L5) |
