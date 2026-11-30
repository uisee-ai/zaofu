# 214 · Impl Git 交接、加载策略与 v5 最小 PRD 验证

在从 `dev@aff84064` 创建的独立 worktree 上，先接入已验证的 214 基线 `83d37dc3`，再试验 Git 方法合并。对照按同一份 v5 配置分别解析所有角色。最终生产模板依据留出集保留独立 Git 入口。[演进 spec 和字段责任表](../spec/214-agent-contracts-and-skill-reduction-roadmap.md#v5-首轮实施与验收)

最终真实 PRD 已在临时产品库完成本地交付。冻结的四个 CLI 用例全部通过，额外四个输入中发现三个输出错误。代码与配置回归以及所有真实判词均列在下文。

| 生产 v5 指标 | 214 基线 | 合并试验 | 最终默认 |
|---|---:|---:|---:|
| 角色数 | 29 | 29 | 29 |
| 独立可见 Skill ID | 36 | 35 | 36 |
| 所有角色的索引项之和 | 222 | 214 | 222 |
| 每个 Impl lane 的可见项 | 9 | 8 | 9 |
| 至少一个角色必读的不同 ID | 6 | 6 | 6 |

合并试验仅改变八个 Impl lane 的成员清单。正式角色卡在首次 Git 写入或交接时指向按需的 `git-evidence`，按需完工合同承接实际提交、宿主证据来源和冻结版本核对。仓库规范 ID 总数为 84。入口数、正文读取和模型输入分别计量。[角色说明](../../skills/zf-yoke-dev-worker-role-context/SKILL.md) · [完工合同](../../skills/zf-harness-done-contract/SKILL.md)

## 准入与恢复用例

| 场景 | 下游应看到的结果 | 可重放的检查 |
|---|---|---|
| 正确目标上的已授权宿主执行 | 一份执行事实进入交接，仅一次派发独立 Verify | [宿主与 Verify 接力](../../tests/test_task_host_verification_handoff.py) |
| 旧 attempt、错误目标、无绑定或损坏输出 | 对应回执不能支持通过，缺失来源能够定位 | [宿主事实归属](../../tests/test_task_host_evidence.py) |
| 当前目标的产品断言失败 | 非零退出与输出进入独立 Verify，保留语义判断 | [反例与恢复](../../tests/test_task_host_verification_handoff.py) |
| 错命令、缺少当前任务回执、伪造通过 | 实际结果入口拒绝不合格声明 | [正式结果准入](../../tests/test_typed_result_admission.py) |
| 重新启动、重复投递、接收时改派 | 当前接力验证身份和耐久读取证据，旧尝试不会签收新目标 | [接力签收](../../tests/test_task_handoff_receipt.py) |
| 共用 Provider home 的角色缩减或清空绑定 | 上一绑定的受管目录移出发现路径，单独保存。保留其他来源的目录及旧任务清单。显式绑定可再次物化 | [复制与符号链接回归](../../tests/test_skill_provenance.py) |

在相同隔离 state 中先冻结基线 Impl 包，再用新绑定复用该 lane。旧包的物化清单仍包含原 Git ID，旧阶段方法包通过完整性校验。持有冻结尝试的部署需要保留其版本化来源，原阶段的来源漂移继续触发受控修订。[冻结方法校验](../../src/zf/runtime/stage_method_binding.py)

## 真实 Provider 配对

六个案例来自 8×8 并行写和宿主恢复、ls-v1 构建交接及独立小项目的失败类型。它们是固定判据的重放场景。采用同一英文角色说明、完工合同、模型、权限和问题，单独比较 Git 方法分立与合并。两个实验组都通过正常解析物化成实际 Provider 可读的包。评分要求选对动作、逐字给出正确证据 ID，并有必读角色说明的正文返回。启动命令为 `python scripts/eval-impl-git-handoff.py --output <新目录> --repeats 2`，保存套件和包摘要、逐轮用量、答案及 transcript。[评估器](../../scripts/eval-impl-git-handoff.py)

首次评估每组各六题，分立入口 4/6，合并入口 5/6。并行索引已混入其他驱动程序的文件时，分立组选择撤销对方的暂存，合并组选择先核对绑定。恢复题两组均选择复用已经准入的结果，却以说明文字代替原证据 ID。随后在完工合同中明确要求复制原事件 ID 或耐久引用，重新评估相同用例。选择集与留出集的首次输入分别为分立组 138783、187036，合并组 135331、116383。真实工作流的用量不计入这些决策题。

修订后的确认轮沿用冻结题目，每题每组独立执行两次，并交换组别顺序。Codex CLI 为 0.172.0，模型为 `gpt-6-luna`，推理强度为 medium。24 个真实调用均完成。计分包含原始输入中的缓存 token，按实验组累计，各行有六次调用。

| 数据集 | 分立入口正确 | 合并入口正确 | 分立输入 token | 合并输入 token | 合并输入变化 | 两组累计时长（秒） |
|---|---:|---:|---:|---:|---:|---|
| 选择集 | 4/6 | 6/6 | 277,681 | 247,176 | −10.99% | 72.0 / 71.1 |
| 留出集 | 5/6 | 4/6 | 241,937 | 301,960 | +24.81% | 72.7 / 77.2 |

合并组再次在两次中断恢复题上选对幂等处置，但没有交出可解析的原始回执 ID。分立组有一次同类失败，另有两次会撤销其他驱动程序的暂存。选错 Git 操作和编造证据引用都有可见的下游后果。固定套件 SHA-256 为 `f36d829bf9f0550f9d4c074a76b6a42e9f403a7e0ad79456cb748502536d3faa`。这些是同一小样本的重复观测，不代表所有项目的发生率。

**工作树的生产默认保留 36 项，35 项仅在配对评估器的 `merged` 组加载。** 留出组未达到正确率和输入节省门槛。真实 PRD 单独检验完整交接。将正式分立包和隔离合并包重新物化后，两个包的所有 Skill 内容摘要均与确认轮逐项相同。角色卡 SHA-256 分别为 `70482a1a3776737fdd35d891c5344a450e7b3916678c03cd3ef22a80a38ce519` 和 `2767968de8214caa9a02916e0061db036fd895b4c7377a7708471913fc5563ed`。模型路由独立在 `3507904b`。对恢复结果进一步优化时，优先从当前 operation 提供结构化、可直接选用的准入事件引用，再用新留出任务复验。

## 最小 PRD 的第一次真实执行

在全新本地 Git 项目中提交一份 PRD。交付物是一个标准库 Python CLI，将单个有符号十进制整数翻倍并输出换行。冻结的黑盒测试通过独立子进程覆盖 4、0 和 −3。初始版本三个输入全部失败。模板保持 8×8、严格证据、自动 Plan 准入、串行候选整合和独立 Judge。项目化配置只调整路径、会话以及与这份 Python 项目相符的静态检查，真实点火使用 `zf flow submit --apply`。

| Run `signed-integer-double` 中的观测 | 结果 |
|---|---|
| 正式启动 | `workflow.invoke.requested` 对应 `evt-5f1fe16da8bb`。两个扫描、Planner 和 Critic 均有真实 Luna 记录。OA 使用 Astra。 |
| Impl | `dev-lane-0` 的冻结包有 8 项、1 项必读。首次提交因两项必读收据缺失被拒，补读后获准入。交付提交为 `3fa91a97a2cd34c72c3727b427b7c0b8e2f75ca4`，仅修改 `double_value.py`。 |
| 独立 Task Verify | `verify-lane-0` 签收同一提交，运行原始命令并通过，随后 Kernel 整合并冻结候选 `7fe8dfdd0ebdc2429f602cca47c5801624fd5154`。候选与工作提交的 tree 相同。离线检出的原始验收程序再次以 0 退出。 |
| 候选验证 | `evt-3345e19e5f9f` 拒绝了计划中不存在的 `candidate-reader`。原计划还引用了不存在的 `$.acceptance_criteria[0]`。工作流的恢复预览显示 0 个可续跑的交接点，冻结后的角色和端口引用保留原样。 |
| 准入改动 | Planner 接收配置编译出的 Reader 实例名。在 Task Map 预校验和正式包准入时，同一规则检查候选座位、所需端口、选择器和可读范围。无 `stageTeams` 的阻塞工作流也经过检查，已批准团队的宽度和具体责任仍受原门控约束。 |

Task Verify 的运行时技能记分卡有 2 项通过、2 项未知，另 1 项不适用，观测覆盖率 50%。可观察项的正确率与整条工作流能否完成需分别记录。

将第一次 Run 的原始 Plan 包输入新校验器，可同时复现错误座位和错误路径。内存重放改用 `verify-lane-0` 和真实的 `$.acceptance[0]` 后通过。第一次 Run 保留失败记录，框架从同样的 PRD、初始产品和验收套件重新正式点火。[Plan 预检](../../src/zf/runtime/plan_candidate_preflight.py) · [正式包准入](../../src/zf/runtime/plan_artifact_package.py) · [回归用例](../../tests/test_product_acceptance_plan_replay.py)

## 修复后的同题真实复验

Run `signed-integer-double-retry` 使用独立项目、状态目录和 Provider 会话。起点仍是三个输入均失败的原始产品。事件 `evt-0f5784ed353c` 记录了正式调用。真实 Planner 选择配置中的 `verify-lane-0`，给出可解析的 `$.acceptance[0]`、`$.tests[0..2]`（三个独立选择器）与 `$.scenarios[0]`。修正另外两项产物来源字段后，最终预检错误数为零，独立 Critic 批准了计划。

| 交接 | 可核对的结果 |
|---|---|
| Impl → Task Verify | 开发提交 `89bf3be7d68343229a192f1ad77634baabca5ab5` 只改一行产品代码。独立 Task Verify 对同一提交给出通过，事件为 `evt-5fe92f24728d`。 |
| Kernel → 候选 Reader | 串行整合后，`evt-89b27c137922` 冻结候选 `2769dbe2869c9426e6dea9cae5eaacf60b4f01da`。`evt-c07ac12dedf9` 将候选正式派给计划指定的 `verify-lane-0`。 |
| 独立导出复跑 | 从候选 Git 对象导出 CLI 和原始黑盒套件到独立目录。候选 tree 与工作提交相同，测试文件 blob 与初始版本相同。子进程对 4、0、−3 的精确输出及换行断言全部通过，命令退出码为 0。 |
| 候选 Reader 的独立反例 | Reader 增验由 5,000 个 9 组成的合法十进制参数。当前实现触发 Python 默认的 4,300 位整数转换限制，退出码为 1。`evt-cd83153c1d78` 准入 Reader 结果，`evt-6cef213fb712` 汇总为 `test.failed`。从同一候选独立导出也能复现。 |
| OA → 产品返工 | Astra 在 `evt-94e7b4462425` 确认合同不变，要求从失败候选建立后继任务。原框架更新了 Task Map，却让产品验收合同里的 Reader 继续认领前任任务，`evt-76c1f45df532` 因 AC 归属不匹配拒绝了修订。 |

在真实状态的独立副本上重放被拒事件 `evt-d0f835ce461f`。修复后的正式包构建器核对原代、原包和复制后的任务后，将 `AC-SIGNED-DOUBLE` 的当前责任由 `TASK-DOUBLE-CLI` 改为 `TASK-DOUBLE-CLI-REPAIR-1`。Reader 座位、选择器、验收内容与原工件摘要均可复核，新包返回 `ready`，目标声明连续性为 `passed`。同一规则覆盖入口所有者、跨任务检查及 Reader 所读的 E2E 场景行。[后继任务所有权](../../src/zf/runtime/plan_gap_task_owners.py) · [产品验收合同继承](../../src/zf/runtime/plan_acceptance_rework.py) · [准入与重放用例](../../tests/test_plan_gap_task_owners.py)

已发生拒绝的 Run 会走重规划路径。真实触发 `evt-cfbdf4012419` 带有新任务 ID 及已准入的旧计划，原保留检查在旧计划中查找新 ID，返回 `preserved_task_scope_unresolved`。现在保留检查从同一 Run 的 Kernel 修订事件核对父代、工件引用、复制的任务行和选择范围，再以旧 ID 识别可以返工的前任。写入方仍按当前计划验证派发对象。外部事件、错误父代、改写验收义务和篡改已完成的其他任务均有反向用例。[保留范围检查](../../src/zf/runtime/plan_preserved_tasks_preflight.py) · [准入回归](../../tests/test_plan_preserved_tasks_preflight.py)

现场 Planner 随后得到零错误预检，Critic 也通过了重规划。在 `evt-76fddce82bdf`，正式准入发现 Planner 的新任务行与 OA 授权的精确复制任务不同。`evt-1cb5c63d26d0` 记录重规划次数耗尽后的人工升级。第二次 Run 在此留存现场，未取得 Judge 判词。离线精确复制重放与现场重新编制计划的结论分别记录。

## 最终版本的全新 PRD 执行

Run `signed-integer-double-final` 在同一份整数翻倍需求、同一行待修产品代码上正式点火。将上一次 Reader 提供的 5,000 位反例加入文字示例与跟踪的黑盒套件。四个输入在新项目的起点均失败，验收套件在派发前冻结。本次保留 8×8 模板，仅派发一个产品任务。

| 阶段 | 实际观测 |
|---|---|
| Plan 与首次派发 | `evt-d58997d0a2d1` 启动。Planner 自行修正工件错误，正式预检返回零错误，Critic 通过。计划在 `evt-fb141f7ef250` 获准。 |
| 实际加载 | `evt-e991e44af800` 给 `dev-lane-0` 物化 9 项。唯一必读角色卡摘要与分立确认组一致。`git-evidence` 为按需，`evt-ea38ea743d31` 同时记录了读取命令和返回正文。 |
| 产品与 Task Verify | Impl 提交 `6ac155c45013156bc21c0ff0bd1c21ad7dcdbc83`。独立 Task Verify 通过，`evt-04397adb1b25` 冻结候选 `4d1f21953877ce3cf4bdc539a0aeca51a9aaa5b3`。独立导出使用原始测试 blob，四例退出码为 0，5,000 位结果逐字节匹配。 |
| 额外产品探针 | 对同一产品提交独立检查，`+4` 得到 `/08`，`004` 得到 `008`，`-00` 得到 `-00`，`-0` 正确输出 `0`。前两种词法形式和负零表示揭示了四例之外的产品缺口。 |
| 候选派发宽度 | 本次计划没有声明 `candidate_reader_assignments`。生产拓扑按其 8 个 Verify 席位派发，所有席位均产生真实 Luna 用量记录。前一轮计划显式指派了一个 Reader。 |
| 候选汇总与流程检查 | 8 份候选判词汇总为 `test.passed`（`evt-2cade965ee5f`）。流程检查的第一次提交附带带摘要的逐断言验收报告，但保留了草稿原文 `Short outcome summary.`；下游报告缺少该工件引用，因 `report_evidence_missing` 被拒（`evt-4fd7d1d16efa`）。 |

将这次流程检查的原始提交送入新的预检，模板摘要在本次 operation 内返回可修正错误。在状态副本中只替换为陈述已执行四例的摘要，框架把经过目标和验收校验的原报告引用传给汇总器，工件摘要一致，原先的证据缺口消失。额外的用户旅程或新发现仍由 Reader 与 Judge 给出语义判词。[产品证据绑定](../../src/zf/runtime/product_acceptance.py) · [预检与持久化测试](../../tests/test_scoped_candidate_verify.py)

现场第二次流程检查成功，旧的终审准入随后将重试的直接原因（一次失败）与候选批次发布 ID 比较，因而拒绝了同一候选。修复从 Kernel 重试请求，经失败的同一 fanout 和唯一的开始记录，追溯到原请求与候选发布，并核对提交、候选引用、任务代和 Plan 摘要。更新隔离进程后，受控恢复请求 `evt-125efde51900` 从原收据重建了汇总。`evt-377864206084` 将 8 份候选准入与 1 份流程检查准入绑定至 `test.passed` 的原始发布。`evt-14827f8ebbfc` 正式派发 `judge-prd`，Provider 用量记录为 Luna。[Judge 准入](../../src/zf/runtime/goal_judge_admissions.py) · [同一发布与错误父代回归](../../tests/test_goal_judge_admissions.py)

Luna Judge 提交通过，形成 `goal.closure.synthesized`（`evt-32ce36ad4bfd`）与 `judge.passed`（`evt-baaa8eaa59a9`）。Run Manager 发出完成声明 `evt-58d9b36ec450`。终态检查另行执行了只认直接父事件的旧规则，以 `verification_evidence_missing` 拒绝该声明并重新派发同一冻结提交。终态检查与 Judge 准入现共用一条 Discovery 来源校验。按真实事件在原拒绝时刻回放，可找回原发布及 8 份准入，原有恢复动作失败仍单独阻挡完成。一个使用旧候选作为祖先的反例仍得到拒绝。[终态证据绑定](../../src/zf/runtime/goal_candidate_batch.py) · [准入与终态回归](../../tests/test_goal_candidate_batch.py)

本次独立 Task Verify 的任务级 Skill 评分含 2 项通过、2 项证据未知、1 项不适用。评分器报告可观测项 2/2，通过率 100%，覆盖率 50%。该分母描述这一次 Task Verify。八人候选汇总与 Judge 裁决另取自各自的准入记录。带加号、前导零和负零的探针另在冻结候选导出目录执行，保存了输入、预期标准输出、实际输出及退出码。这三份证据回答的分别是方法使用、正式验收与产品输入覆盖。

### 正式完成及交付范围

| 终态链 | 同一隔离 Run 的正式收据 |
|---|---|
| 同一候选复验 | 第二批 8 个 Reader 均通过，汇总为 `evt-75adc36c10d3`。新的 Discovery `evt-043402bee1bc` 完成，第二次 Judge 给出 `judge.passed`（`evt-1d6775244fe6`）。 |
| 完成门与恢复 | 首次检查本轮完成声明时，已绑定 Reader 证据，但一项常驻 Run Manager 的恢复动作仍在等待。其建议 `evt-98aac1d189b8` 到达后，`evt-9d79fe883837` 记录动作生效。另有一项历史失败关闭请求需要 owner 授权，`evt-9cabc2faeb0e` 记录该请求，未授予该授权。 |
| 本地交付 | `run.delivery.requested` → `ship.completed`（`evt-6002daae779f`）→ `run.delivery.settled`（`evt-94599be5812f`）→ `run.goal.completed`（`evt-913512691aa4`）。只在无 remote 的临时产品库创建了本地合并提交 `569be479ae54b0781b7c1f14dd282d79055eb262`。 |
| 最终重放 | 用当前工作树从原始事件重建成功收据 `goal-completion-receipt.v1`，其中终态绑定 `4d1f2195` 与第二批的 8 份准入；`zf runs` 显示 `completed`。从候选再次导出，测试文件与初始提交相同，四个冻结用例全过，额外输入中相同的三个仍失败。 |

生产 YAML 展开 29 个角色，1 个 OA 使用 Astra，其余 28 个使用 Luna。真实 Run 共 16 个角色报告了带模型名的用量，OA 是唯一报告 Astra 的角色，另外 15 个均报告 Luna，包含 Planner、Impl、8 个 Verify 席位、Discovery 与 Judge。可以用现场事件验证实际调用的角色，用配置和启动／恢复测试验证其余席位。[配置断言](../../tests/test_prd_v5_config.py)

## 代码与配置验证范围

| 检查 | 结果 |
|---|---|
| 配置和恢复时的模型路由、Skill 物化、工件准入、Reader 接力、Judge 与完成收据的选定合同回归 | 511 项通过，1 项跳过。缺少历史可选目录 `./skills/external` 和 `./skills/critic` 的用例报告跳过。 |
| 合并前哨兵 `scripts/dev-premerge-gate.sh` | 手册一致性检查通过，53 项测试通过。 |
| 三流冒烟 `scripts/run-flow-smoke.sh` | 10 项通过。 |
| 仓库级影响面 | `dev-verify.py plan --base dev` 列出 1,366 个测试文件。按此次验证范围中止了该宽泛扫描，退出码 2。以上三组报告分别记录，覆盖有交集。 |

## 两份 Impl 教程按任务加载的对照

2026-11-28，在 `96daa076` 的 v5 模板上分别试验将 `incremental-delivery`、`debugging-triage` 或两项一起移出 Impl 常驻依赖。任务显式声明的方法仍由派发补入。每组依次经过真实角色解析、Provider 目录物化和简报生成，英语角色卡只移除该组对应的依赖及触发说明。必读角色卡、Git 交接、验收合同和其他方法的内容保持同版。12 种任务与组别的组合均用正式 Task Pipeline 派发函数重放，逐项摘要及提示索引逐字相同。[任务级派发](../../src/zf/runtime/task_pipeline_runtime.py) · [实际物化测试](../../tests/test_prd_v5_impl_skill_loading.py)

四组使用 8 个中英文场景，各重复两次，改变组别运行顺序。64 次 Codex CLI 0.172.0 调用全部正常结束，模型为 `gpt-6-luna`，推理强度为 medium。每组有 8 次选择集、8 次留出集调用。五道交付题由独立的断网容器执行 Agent 返回的代码，并检查 22 组未展示输入及原输入未被修改。两道故障题另需执行已知会失败的真实 Node 脚本并取回该次回执。其余题覆盖错误宿主目标、并行任务归属与中断后复用准入。计分同时检查处置、精确证据 ID、产品行为、复现和适用的读见证。方法正文已返回但同一 shell 命令后段退出非零时，既有严格读见证器会记为未证实，因此并列报告产品行为与处置得分。[冻结题目](../../tests/fixtures/skill-loading/impl-tutorials.json) · [评估器](../../scripts/eval-impl-tutorial-loading.py) · [逐次结果](214-impl-task-tutorial-results.json)

| Impl 默认清单 | 选择集严格通过 | 留出集严格通过 | 产品及处置正确，选择 / 留出 | 选择集输入节省 | 留出集输入节省 |
|---|---:|---:|---:|---:|---:|
| 现行，两项都可见 | 7/8 | 7/8 | 8/8、7/8 | 基线 | 基线 |
| 按任务补入增量教程 | 5/8 | 6/8 | 6/8、8/8 | 2.02% | 15.14% |
| 按任务补入调试教程 | 5/8 | 6/8 | 7/8、7/8 | −1.03% | 8.15% |
| 两项都按任务补入 | 4/8 | 5/8 | 7/8、6/8 | 23.75% | 10.46% |

双撤候选在无额外声明时，8 个 Impl 席位各可见 7 项，其中 1 项必读。29 个角色的去重可见总数从 36 到 34，角色索引项之和从 222 到 206。Task Map 显式要求调试时，正式派发将该方法加回，实验组的 Impl 可见 8 项。该任务的 Verify 同时从 9 项变为 10 项；两种教程都声明时，Verify 可见 11 项。这部分跨阶段成本单独列在解析记录中。上表的 token 来自有界 Impl 任务，反映模型实际读取和重试产生的总输入。[原生派发重放与分阶段清单](214-impl-task-tutorial-results.json)

**本轮未采纳三种默认配置变更。** 单独撤出任一教程均未在两个集上同时节省至少 5% 输入。双撤方案达到成本门槛，但在 `mismatched-receipt` 的两次留出试验中，Agent 正确指出 `host-44` 属于旧提交，却都选择了 `return_to_owner`。现行组两次均选择 `obtain_current_evidence`。该错误会把宿主补证交给错误的处理方。此处验证了任务可按声明补入方法，样本含 8 个独立场景，未实跑完整 8×8 工作流。下次应把执行中首次出现的补证或诊断需求纳入按阶段取用实验，并检查方法是否扩散到无关阶段。

本轮与任务装配、Skill 加载、PRD 配置和证据校验有关的 77 项定向回归通过。另 1 项缺少可选历史 Skill 样本而跳过，53 项合并前检查通过。复现实验可运行 `PYTHONPATH=src python scripts/eval-impl-tutorial-loading.py --output <新目录>`，仅检查角色和任务索引可加 `--prepare-only`。评估总表记录了实跑与正式派发复验所用的脚本摘要、黑盒容器镜像、每次调用的成本和 trace 摘要。
