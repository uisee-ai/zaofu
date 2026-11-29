# 动态工作流选型调研 · Claude Code、Antigravity、Codex 与 Pi

2026-11-29 · 对照 ZaoFu 工作树 `e8092c96ea39` 和 Spec 218 候选设计。

**有可以直接运行的开源参照。** 最值得先看的是 `milanglacier/pi-dynamic-workflow` 和 `scasella/claude-dynamic-workflows-codex`。前者展示 Pi 如何在用户要求编排时才加载编写说明，后者展示同一种工作流如何接入 Codex App Server。若要找可嵌入 Python 系统的设计，Temporal 官方 DSL 样例展示了“一个解释器接收多种流程”的最小结构。对 ZaoFu，建议借用这些项目的编写接口、调度语义和测试样例，沿用自己的操作账本和交付门。[Pi 扩展入口](https://github.com/milanglacier/pi-dynamic-workflow/blob/4eb4b092e25e33c19fc8641cd3349a407859b214/src/index.ts#L16) · [Codex 社区 runner](https://github.com/scasella/claude-dynamic-workflows-codex/tree/99e4250df5f357f5121a41111e30879447cb3f49) · [Temporal 解释器](https://github.com/temporalio/samples-python/blob/f4ce2a248d0b207d6007156db3d12f5cf83fc604/dsl/workflow.py#L53)

## 谁编写流程，谁决定下一步

| 实现 | 从请求到执行 | 恢复或验收边界 |
| --- | --- | --- |
| Claude Code 原生 Dynamic Workflows | 用户可直接要求使用 workflow。Claude 为该任务生成 JavaScript，交给 `Workflow` 工具后台执行。脚本持有中间值，用条件、循环和结构化结果决定下一步。可把脚本保存为以后复用的命令。 | 产品文档明确按 Agent 启动顺序重放。普通失败或提示变化会让相应位置及其后的调用重跑。原会话可重开后再发起恢复。工程上要为可能重跑的效果单独记账。[官方运行与恢复说明](https://code.claude.com/docs/en/workflows#which-agents-run-again) · [官方可运行案例](https://platform.claude.com/cookbook/claude-agent-sdk-08-dynamic-workflows) |
| Google Antigravity 原生 `/run-workflow` | 命令或自然语言触发内置编写 Skill。主 Agent 写 Python，产品按权限策略展示并批准具体脚本，再用独立 Python 进程执行。子 Agent 在自己的对话中以 `finish` 交回匹配 schema 的结果。 | 公开 Python SDK 提供编写接口与源码提取，启动路径把脚本交给产品的 `run_workflow` 工具。公开资料能确认保存再跑，尚未给出按业务 operation 跨进程续接的合同。[产品指南](https://antigravity.google/docs/dynamic-workflows/) · [SDK 编写接口](https://github.com/google-antigravity/antigravity-sdk-python/blob/97c5c53d0741c601ea8c2401497cad3b5ee8dc98/google/antigravity/workflows.py#L190) · [SDK 启动路径](https://github.com/google-antigravity/antigravity-sdk-python/blob/97c5c53d0741c601ea8c2401497cad3b5ee8dc98/google/antigravity/agent.py#L375) |
| Codex 官方 harness | 本次核对的源码提供子 Agent 的创建、续做、等待和线程恢复。Code Mode 的 JavaScript 可组合工具调用，调用仍交给原工具分发器。App Server 公开线程和轮次接口，可供外部编排器驱动。 | 源码测试覆盖冷启动后按需恢复子线程。本次核对的 CLI 源码与公开接口中，未查到同时提供“按次编写流程文件、冻结版本、逐业务步骤重放”的原生合同。[OpenAI 架构说明](https://openai.com/index/unlocking-the-codex-harness/) · [Code Mode 分发](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/src/tools/code_mode/mod.rs#L433) · [线程恢复测试](https://github.com/openai/codex/blob/065e18b04021008e2e7d504db8dc50275f589f73/codex-rs/core/tests/suite/multi_agent_restore_tests.rs#L181) |
| Pi 社区 `milanglacier/pi-dynamic-workflow` | `/workflow` 首次触发才注册工具，把编写说明和已保存流程的短目录交给主 Agent。JS 调度器执行脚本，每次实际 `agent()` 可拉起单独的 Pi 子进程。Pi 官方示例则提供单个、并行和预定义 chain 三种入口。 | 成功调用写入 JSONL。恢复按提示、显式选项和已解析的 Agent 定义散列取回结果。同键用队列匹配。找不到旧日志时会提示并重新实跑。很适合检验按需加载和逐项接力。[懒加载](https://github.com/milanglacier/pi-dynamic-workflow/blob/4eb4b092e25e33c19fc8641cd3349a407859b214/src/index.ts#L19) · [恢复处理](https://github.com/milanglacier/pi-dynamic-workflow/blob/4eb4b092e25e33c19fc8641cd3349a407859b214/src/tool.ts#L212) · [Pi 官方 subagent 示例](https://github.com/earendil-works/pi/tree/58c0b02ce552adab76014e7ed712ab7981359aa8/packages/coding-agent/examples/extensions/subagent) |
| Pi 社区 `tintinweb/pi-subagents` | `SubagentWorkflow` 在 Worker 中跑脚本，通过 `WorkflowHost` 请求 Agent、工作区和校验。带 `gate` 的调用要求宿主支持执行检查。隔离工作区有专门测试，覆盖在子 Agent 编辑过的目录、清理之前执行。 | 使用当前会话中位置和输入均匹配的成功前缀，遇到改变或失败就转为实跑。可借鉴宿主接口和目标工作区测试。ZaoFu 还需把该次宿主操作及产物绑定给独立 Reader。[工作流约定](https://github.com/tintinweb/pi-subagents/blob/3ebbb5ff04600191ed0ce5438a8a2836aca7b36f/docs/workflows.md) · [宿主接口](https://github.com/tintinweb/pi-subagents/blob/3ebbb5ff04600191ed0ce5438a8a2836aca7b36f/src/workflow/runtime.ts#L189) · [工作区测试](https://github.com/tintinweb/pi-subagents/blob/3ebbb5ff04600191ed0ce5438a8a2836aca7b36f/test/workflow-gate-worktree.test.ts#L154) |
| Codex 社区 `scasella/claude-dynamic-workflows-codex` | 可由 Claude Skill 产生脚本，也可由独立 CLI 加载脚本。JS runner 负责分支和并行，适配器将一次 `agent()` 映射到 Codex `thread/start`、`turn/start` 和可选的输出 schema。 | 单次调用的 journal 按提示、部分行为选项和同键出现次数复用，工作目录未进入键。适合作为跨后端的对照执行器。本次离线实验测到了复用范围和中断窗口。[后端适配器](https://github.com/scasella/claude-dynamic-workflows-codex/blob/99e4250df5f357f5121a41111e30879447cb3f49/runner/src/codexAgent.js#L220) · [journal 键](https://github.com/scasella/claude-dynamic-workflows-codex/blob/99e4250df5f357f5121a41111e30879447cb3f49/runner/src/journal.js#L20) |

## 同名的 pipeline 有两套语义

假设 Planner 发现 A、B 两项工作，B 的实现较慢。ZaoFu 希望 A 的结果一旦可用，有空闲 Reader 就能开始 Verify A，最终候选仍等待所有必需项。

| 调度写法 | A、B 之间如何推进 | 成员失败的处理 |
| --- | --- | --- |
| Claude Code 与上述轻量 Pi 扩展的 `pipeline(items, impl, verify)` | 每个成员按序经过自己的阶段。成员间可并发，Verify A 可以早于 Impl B 完成。批次最终按成员收集。Codex 社区 runner 也实现这一模式。 | Pi 与 Codex 社区 runner 的阶段抛错会让该成员留下 `null`，其他成员可继续。汇总者若过滤掉它，就会漏报一个必需项。[Anthropic Cookbook](https://platform.claude.com/cookbook/claude-agent-sdk-08-dynamic-workflows) · [Pi 调度器](https://github.com/milanglacier/pi-dynamic-workflow/blob/4eb4b092e25e33c19fc8641cd3349a407859b214/src/scheduler.ts#L60) · [Codex 社区调度器](https://github.com/scasella/claude-dynamic-workflows-codex/blob/99e4250df5f357f5121a41111e30879447cb3f49/runner/src/runtime.js#L287) |
| Antigravity `pipeline(items, fn)` | 逐个成员运行 `fn`。若 A、B 要并发，需要用 `parallel(items, fn)` 并在同一回调内先实现、再验证。 | `parallel` 按输入顺序返回结果。一个成员抛错会取消其他成员。正式交付若允许无关成员继续，需要显式处理该项失败。[Google 脚本 API](https://antigravity.google/docs/dynamic-workflows/#script-building-blocks) |

这直接影响 218 的接口取舍。两次整批调用“并行实现全部 → 并行验证全部”会引入等待点。正式 PRD 已有 WRC（工作流运行控制器）按任务依赖派发、逐项验证和集成。218 可沿用它，动态程序只等已准入的任务代产生冻结候选。`run.await_task_pipeline` 是 218 第三批的拟议接口。程序如何取得 **同一次正式 Plan 准入** 返回的任务代仍是待接入点。[218 对同一份 PRD 的约定](../spec/218-oa-authored-run-workflows.md#一份正式-prd-对应几个-run)

## 哪个现成框架能承接 ZaoFu 的哪一层

**编写层可直接对照 Pi 和 Antigravity。** 向 OA（编排 Agent）提供一个版本化编写接口，仅在编写或修订时加载签名、能力目录及少量例子。先由 OA 为本次请求编程，再由获准的程序消费真实结果。这样一份按需说明可以服务多种流程。批准脚本、给某角色使用工具的权限、接受业务结果，分别由对应的控制点决定。[Pi 的编写入口](https://github.com/milanglacier/pi-dynamic-workflow/blob/4eb4b092e25e33c19fc8641cd3349a407859b214/src/index.ts#L29) · [Google 脚本批准策略](https://antigravity.google/docs/dynamic-workflows/#permissions)

**Python 执行层最值得读 Temporal 的 DSL 样例。** 一个预注册的 `DSLWorkflow` 接收每次提交的步骤树。它解释顺序、并行和 Activity 调用，把返回值写入变量。worker 注册能够执行的 Activity。示例的语法只覆盖这些类型，OA 编写、按结果选择分支和证据准入仍需由 ZaoFu 定义。可复用的是“注册解释器和能力，每次传入不同程序”的结构。引入完整 Temporal 服务还要决定由谁保存历史、派发和恢复，这会与现有 WRC 有实质交集。Temporal 本身也要求可重试的外部写具备幂等性。[解释器](https://github.com/temporalio/samples-python/blob/f4ce2a248d0b207d6007156db3d12f5cf83fc604/dsl/workflow.py#L53) · [worker 注册](https://github.com/temporalio/samples-python/blob/f4ce2a248d0b207d6007156db3d12f5cf83fc604/dsl/worker.py) · [Activity 重试与幂等](https://docs.temporal.io/develop/python/best-practices/error-handling#make-activities-idempotent)

**若问题在 Kanban 入口，可另看 OpenAI Symphony。** 它轮询工单、按项目内的 `WORKFLOW.md` 和并发额度分配工作区，在下一次派发前核对已有任务。重启依靠工单状态和工作区重新调度。它的仓库合同是项目级策略，粒度与单个 Run 内的步骤重放不同。对 218，最值得借鉴的是派发前对账和每个工作单元的归属。[Symphony 恢复规范](https://github.com/openai/symphony/blob/bbef62364db25970cf0e732fc61011ab753d2604/SPEC.md#143-partial-state-recovery-restart)

## 本机离线验证

使用 Node 24.14.1，在上述固定提交上执行相同的 JS 成员程序。主 Agent 的“发现”结果、工作者和宿主效果用本地函数模拟。两个 runner 都实际执行了脚本，恢复实验重新启动了 Node 进程。Claude Code 和 Antigravity 的原生行为依据官方文档。本次没有调用真实模型或 ZaoFu Run。[可复跑的探针](assets/dynamic-workflow-framework-probe.mjs)

| 实验 | 实际看到的结果 | 对 218 的意义 |
| --- | --- | --- |
| 动态成员与逐项接力 | Pi 与 Codex 社区 runner 均先观察到 Impl A、Impl B 同时在途。保持 B 挂起，Verify A 已完成。随后放行 B，返回顺序仍为 A、B。发现结果改为空，同一脚本只调用一次发现。 | 用同一程序的不同真实输入证明动态展开，测量首项 Verify 能否启动。 |
| 一个必需成员验证失败 | 两个 runner 在 A 的模拟验证抛错后都返回 `[null, "verify/B"]`，B 顺利结束。 | 冻结必需成员清单。让其他成员继续，同时保留 A 的失败、弃权或待补证状态，完整性按清单核验。 |
| 夹在效果与 journal 之间的中断 | Codex 社区 runner 中，A 已记入 journal。B 的模拟宿主效果已追加，随后立即退出。用原 journal 重启，宿主调用累计为 `A, B, B`。 | 外部写需要稳定 operation、幂等键或可查询的宿主回执。如果效果未知，恢复先对账。 |
| 更换验证目标 | 显式沿用同一 journal，同一脚本只改传给 Agent 的 `cwd`（v1 → v2），两个结果依然是 v1，新增宿主调用为 0。把 v2 写入提示作阳性对照，两个调用都重新执行。 | 目标版本、输入摘要和证据引用由框架绑定。Reader 需要读取该操作在该目标产生的证据。把版本写入提示只用于验证缓存行为。 |

探针使用两个外部源码检出目录。另执行轻量 Pi 扩展自带的 `test/scheduler.test.ts` 和 `test/sandbox.test.ts`，16 项通过。以下命令适用于已有检出，两个目录分别对应上表的 `4eb4b092` 和 `99e4250d`。

```sh
PI_WORKFLOW_SOURCE=/path/to/pi-dynamic-workflow \
CODEX_WORKFLOW_SOURCE=/path/to/claude-dynamic-workflows-codex \
node docs/refer/assets/dynamic-workflow-framework-probe.mjs
```

## 对 Spec 218 的取舍

1. **保留 OA 按次编写，预览后冻结。** `zf.yaml` 维护可调用能力、权限、资源上限和最低交付合同。OA 决定这次要走哪些步骤、如何消费结果。对新的任务复用同一能力目录，简单会话请求仍可直接处理。Pi 的懒加载为减少常驻编排 Skill 提供了具体实现。
2. **沿用已有 WRC 和可信操作记录。** 建议优先试 218 的受限 Python → 编译指令 → WRC，Codex 与 Pi 的 JS runner 用作行为对照。ZaoFu 当前的 `src/zf/runtime/workflow_operation.py` 提供稳定 operation 身份和续行预留，`src/zf/runtime/task_pipeline_runtime.py` 提供任务代准入。正式 PRD 保持一个 Run，沿用独立 Task Verify、冻结候选上的 Candidate Verify、Discovery、Judge 与交付回执。通用研究或报告任务按各自合同验收。[218 的证据与恢复约定](../spec/218-oa-authored-run-workflows.md#完成条件证据与恢复)
3. **先验证一条未登记的只读流程。** 让 OA 收到“比较两个 CLI 版本并复核每项差异”，不提供参考程序。保留 OA 初稿和准入产物。冻结同一程序，分别给零差异、两项差异和缺宿主回执三组输入，然后在首项复核完成后重启。验收看实际派发、缺件是否可见、恢复是否重做已准入操作。通过后，再用同一份最小 PRD 检验逐任务接力与跨任务用户旅程。这能分别测到 OA 是否会编写、WRC 是否可靠、减少 Skill 后质量是否保持。[218 的分批验证](../spec/218-oa-authored-run-workflows.md#分批实施与放行) · [上一轮 Kimi、Antigravity 与 Codex 研究](dynamic-workflows-kimi-antigravity-codex-2026-11-28.md)
