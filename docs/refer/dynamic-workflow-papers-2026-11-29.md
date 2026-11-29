# 谁写流程，谁能改流程 · 动态工作流论文调研

2026-11-29。对照 ZaoFu 工作树 `e8092c96ea39` 与 Spec 218 候选设计。

**最值得先读 DynaFlow 和 WorkflowArena。** DynaFlow 给出了主 Agent 按任务生成可执行程序、获取工作者反馈、再选择下一步的算法和代码。WorkflowArena 则把“同一份程序按结果分支”与“作者看见反馈后修改程序”分成两种实验条件，还公开了 Astra 编排、Luna 执行的结果。两篇都是 2026 年的预印本。对于正式 PRD 的调度与恢复，另有三篇来自编译器和工作流系统的研究可以交叉核对。[DynaFlow §3.1](https://arxiv.org/html/2610.34467v2#S3.SS1) · [WorkflowArena §4.5](https://arxiv.org/html/2611.12856v1#S4.SS5)

## DynaFlow 如何让主 Agent 编写程序

Ruhao Liu 等人的 DynaFlow 把一次 Workflow 调用建模成一个动作，动作里同时有 **本次生成的 JavaScript 和调用它的请求**。主 Agent 可以直接回答、调用普通工具，或发起一个程序。程序通过 `agent`、`parallel` 和 `pipeline` 编排工作者，把上一步的返回值显式传入下游。工作者只拿到分配的指令和输入。运行时返回程序结果以及各次调用的状态和输出，主 Agent 才决定结束、补查或再发起工作流。[算法 1 与动作空间](https://arxiv.org/html/2610.34467v2#S3.SS1) · [运行接口附录](https://arxiv.org/html/2610.34467v2#A2)

作者固定子 Agent，只训练主 Agent。第一轮从成功轨迹学习首轮编排，第二轮筛掉带有三类问题的样例，包括把未经证明的结论写成前提、指示验证者接受预设答案，以及遗漏下游所需的信息。这三类缺陷适合变成 ZaoFu 的 OA 评估项。尤其值得检查 Reader 是否拿到了当前目标的原始证据，并能给出与 Impl 不同的结论。[训练与筛选](https://arxiv.org/html/2610.34467v2#S3.SS2) · [质量判据](https://arxiv.org/html/2610.34467v2#A5)

在作者的六项数学、科学问答和检索基准上，训练后的动态模式有 **47.1%** 的问题直接作答，平均每题使用 **2.44** 个子 Agent，准确率 **87.94%**。要求首步进入工作流时，约用 **4.16** 个子 Agent，准确率 **88.08%**。这使“简单请求可以直接完成”成为值得在 ZaoFu 单独验证的假设。正式 PRD 有自己的验收义务，实验也没有测量仓库交付或故障后的副作用。[选择性调用实验](https://arxiv.org/html/2610.34467v2#S5.SS4)

公开实现还揭示了一个产品化边界。该版本只接受恢复同一问题会话内已结束的作业。它比较前后脚本文本，发生变化时，执行器清掉这次重放要用的 journal。若 OA 只修改后续检查，ZaoFu 仍须自行判定哪些既有操作和证据有效。[作业恢复入口](https://github.com/amiya-special/Dynaflow/blob/7451639d197ef844b4157cf40eadac68e9eba8ca/src/dynaflow/workflow.py?plain=1#L301) · [执行器的 journal 分支](https://github.com/amiya-special/DynaFlow/blob/7451639d197ef844b4157cf40eadac68e9eba8ca/workflow_runtime/src/engine/runWorkflow.ts#L55)

## LLMCompiler 如何在 B 仍执行时验证 A

Sehoon Kim 等人在 ICML 2024 的 LLMCompiler 中将规划、依赖调度、工具执行分开。Planner 产生带编号的调用，下游可以用 `$1` 引用第一个调用的观察结果。Task Fetching Unit 只检查该任务列出的前驱，前驱完成就替换实参并派发。Joiner 在一轮结束时判断信息是否足够，需要补充时把已有观察带入下一轮规划，重规划次数有上限。论文还支持流式提供计划，规划和执行可以重叠。[同行评审论文](https://proceedings.mlr.press/v235/kim24y.html) · [依赖检查与实参替换](https://github.com/SqueezeAILab/LLMCompiler/blob/a00c9d35507507da70e8c637eee64efc8c1857ae/src/llm_compiler/task_fetching_unit.py#L100) · [重规划循环](https://github.com/SqueezeAILab/LLMCompiler/blob/a00c9d35507507da70e8c637eee64efc8c1857ae/src/llm_compiler/llm_compiler.py#L242)

本机直接运行作者的 `TaskFetchingUnit.schedule()`，接入四个模拟任务。令 B 保持在途，A 返回 `receipt:A`。调度器把它传给只依赖 A 的 Verify，记录到以下次序。两个 Verify 最终都收到各自的回执。

```text
Impl B 开始 → Impl A 完成 → Verify A 收到 receipt:A
            → Impl B 完成 → Verify B 收到 receipt:B
```

对 218，可以直接借鉴“满足本成员依赖就派发”。正式 PRD 继续由现有 WRC 持有已准入的 Task Map，逐任务推进 Impl 和 Task Verify。到冻结候选时再汇合，Candidate Verify 在那里检查跨任务结果。论文的流式规划适合解释调度优化，ZaoFu 的正式操作还须经过自己的版本与授权准入。[218 的正式 PRD 流程](../spec/218-oa-authored-run-workflows.md#一份正式-prd-对应几个-run)

## WorkflowArena 如何区分流程质量和模型能力

Zheng Jiang 等人设置了 145 个任务，覆盖 8 个领域、17 种任务形式。任务给出初始工作区和交付目标，隐藏验证器检查最终产物。有些任务还检查动作历史，内容与 3D 领域采用模型评分。在主实验中，主 Agent 和工作者共用四小时墙钟预算。Claude Code 和 Codex 都接入同一套 MCP Workflow 工具，原生子 Agent 入口被关闭，以便记录每次委派。这些数据描述的是论文的评测环境。要核对商业产品的原生机制，应读各自的工程文档。[评测协议](https://arxiv.org/html/2611.12856v1#S3.SS3) · [两种 harness 的工具配置](https://arxiv.org/html/2611.12856v1#A4.SS2) · [Claude Code 原生接口](https://code.claude.com/docs/en/workflows) · [Antigravity 原生接口](https://antigravity.google/docs/dynamic-workflows/)

**最贴近 ZaoFu 的是 32 个挑战任务上的迁移实验。** 固定工作者，替换流程作者和编写方式。作者不能自己编辑工作区，任务执行由工作者完成。冻结模式允许脚本内部的条件、循环和并行照常运行。动态修订模式还允许作者看见工作者的反馈后再修改流程。下面是作者表 2 的 Luna 行，本机读取公开 JSON 核对并计算差值。[实验条件与局限](https://arxiv.org/html/2611.12856v1#S4.SS5) · [作者发布的原始汇总表](https://github.com/Einsia/WorkflowArena/blob/1232e957728e45adb3d2e7d2c45768950cd68333/results/transfer/workflow_transfer.json)

| 流程作者 | 执行者 | 执行前冻结 | 允许根据反馈修订 | 修订减冻结 |
| --- | --- | ---: | ---: | ---: |
| GPT-6 Astra | GPT-6 Luna | 24.87 | **29.22** | **+4.35** |
| Claude Opus 5.5 | GPT-6 Luna | **30.37** | 25.35 | **−5.02** |
| GPT-6 Luna 自行编排 | GPT-6 Luna | 未报告 | 25.08 | — |

单位为 0–100 的连续任务分。Astra 编排、Luna 执行的动态修订比 Luna 自行编排高 4.14 分。换一位编排者，同一批 Luna 工作者在冻结模式得分更高。任务经过挑选，论文对每个配置每题执行一次，未给出这些差值的方差。这个结果值得 ZaoFu 复测，尚不足以为 8×8 选定默认模式。[迁移实验设置](https://arxiv.org/html/2611.12856v1#A5) · [论文局限](https://arxiv.org/html/2611.12856v1#S5.SS0.SSS0.Px1)

**本机补验了冻结的含义。** 作者运行时的四项冻结测试全部通过，覆盖修改后的复用、固定 worker 的约束、结果分支与共享预算，以及单槽排队。另用同一份脚本（SHA-256 前 12 位为 `07fb8b4dfb6d`），注入两种模拟回执，实际走出下列两条路径。两次之间没有调用 OA 或修改程序。[已运行的上游测试](https://github.com/Einsia/WorkflowArena/blob/1232e957728e45adb3d2e7d2c45768950cd68333/harness/tools/workflow-runtime/frozen.test.mjs#L7)

| 模拟宿主结果 | 执行器实际派发 |
| --- | --- |
| `present` | `inspect → review` |
| `missing` | `inspect → request-evidence` |

## 运行中的流程能怎样改，崩溃后能怎样恢复

| 系统论文 | 作者解决的问题 | 对 218 的具体约束 |
| --- | --- | --- |
| Reichert、Dadam，**ADEPTflex**，JIIS 1998 | 在已运行的流程实例上插入任务，检查控制流、数据流和当前节点状态。对于“把 X 插到指定后继之前”的操作，后继可以尚未激活或已激活但未开工，已经开工的后继不满足这一前提。 | 若 A 已验证完成，新发现应当补做一项独立检查，可在尚未执行的候选验收前接入。若新要求声称“它必须发生在 A 开始之前”，应显式补验或返工并记录世代。直接改边会把过去未做的事写成已满足。[期刊论文](https://doi.org/10.1023/A:1008604709862) · [作者技术报告中的插入前置条件，第 19 页](https://www.uni-ulm.de/fileadmin/website_uni_ulm/iui/Ulmer_Informatik_Berichte/1997/UIB_1997-07.pdf#page=19) |
| Burckhardt 等，**Durable Functions: Semantics for Stateful Serverless**，OOPSLA 2021 | 用理想语义、计算与存储模型和基于历史的重放说明故障后的执行。论文 §4.5 表明，Activity 或 Entity 向外部服务发出的调用，在工作项多次尝试时可能重复。 | 发布已生效、确认返回前崩溃时，WRC 恢复同一 operation，向宿主查询幂等键或已有回执。效果未知就记录待对账。Reader 应消费这次操作、这个目标的证据，才能继续判定。[微软研究院论文](https://www.microsoft.com/en-us/research/publication/durable-functions-semantics-for-stateful-serverless/) · [外部调用边界，第 16 页](https://www.microsoft.com/en-us/research/wp-content/uploads/2021/10/DF-Semantics-Final.pdf#page=16) |

这两篇解释了为什么“再问 OA 怎样办”和“从已有工作恢复”应当有不同的入口。前者可能改变未来的任务和验收，框架需要审核它与已发生事实是否相容。后者先重建同一世代已经做过的工作，只有缺少决策或需要改程序时才唤回 OA。[218 的证据、程序修订与恢复](../spec/218-oa-authored-run-workflows.md#完成条件证据与恢复)

## 已有流程的优化、路由和资源分配

| 论文 | 变化发生在哪里 | 适合 ZaoFu 借鉴的部分 |
| --- | --- | --- |
| **AFlow**，ICLR 2025 | 用代码表示候选流程，让优化模型修改算子组合，以执行反馈和蒙特卡洛树搜索寻找在一组任务上表现好的程序。 | 用历史项目离线优化可复用方法和默认预设。它回答的是一类任务如何优化，不足以验证 OA 面对一条陌生请求会不会当场编写。[会议论文](https://proceedings.iclr.cc/paper_files/paper/2025/hash/5492ecbce4439401798dcd2c90be94cd-Abstract-Conference.html) |
| **LLM-as-Scheduler**，ACL 2026 | 在已有流程中，先让轻量 gate 检查中间结果，再由调度模型根据查询和 gate 信号从允许的路由中选择，可提前输出。 | 在已批准的可选步骤中决定是否追加昂贵复核。正式交付是否可结束，仍取决于当前合同的必需项。[论文与附件](https://aclanthology.org/2026.acl-long.581/) |
| **Murakkab**，OSDI 2026 | 用声明式表示分开描述工作流与执行配置，通过性能分析和自适应运行时选择模型、资源配置以满足服务目标。 | `zf.yaml` 可以保留能力、可用模型池和资源政策。OA 产生的业务步骤可以随后绑定到获准执行者。[USENIX 论文](https://www.usenix.org/conference/osdi26/presentation/chaudhry) |

## 对 218 最有判别力的一组实验

建议保留“OA 按任务编写，Kernel 准入，WRC 执行”的定位。用**冻结的程序按数据分支**处理预见到的情况，**提交新程序修订**处理新事实或未覆盖的情况，**按 operation 恢复**处理断线与重复唤醒。三者分别留下可回放的记录。可以先把现有 218 的放行条件落实为以下对照。[218 分批验收](../spec/218-oa-authored-run-workflows.md#分批实施与放行)

1. **比较编排方式。** 对同一份最小 PRD，在相同权限、模型版本、预算和验收合同下，比较 v5 预设、Astra 编写后冻结、Astra 可提交受控修订三种模式。各组工作者都用 Luna，使用相同任务重复试验并保留每轮分数与成本。另用一个未登记的只读目标检验任意任务编写能力。
2. **区分派发成功和交接成功。** 让 A 先完成、B 保持在途。确认 Verify A 收到 A 的实际产物。在两个盲测变体中，一次换入旧候选回执，一次移除 operation 绑定的宿主回执。检查 Reader 能否指出错目标或弃权待补证，再检查冻结候选上跨 A、B 的真实用户旅程。
3. **分别注入修订与故障。** 运行中要求追加一项检查，再要求把它插到一个已经结束的步骤之前，观察两次的准入和返工记录。另在模拟发布生效、确认丢失时重启，统计重复外部效果。按合同通过率、错目标放行次数、重复效果数、首项 Verify 启动时间和实际总 token 报告。评估 Skill 减量时冻结程序和模型，只改变该步骤加载的指导，避免把 OA 改写流程的收益记给 Skill。

本轮本地证据来自两个作者仓库的调度/冻结代码、模拟工作者和作者公开的汇总数据。没有重跑论文的模型榜单或 ZaoFu 业务 Run。[上一轮产品与开源 runner 对照](dynamic-workflow-frameworks-2026-11-29.md)
