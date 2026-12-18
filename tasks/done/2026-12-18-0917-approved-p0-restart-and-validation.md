# P0 实际流程中断恢复与验收

> 状态: done
> 实现 commit: fa261ef1 fix: recover pinned workflow checks after restart and validate real PRD journeys
> 追加实现 commit: 8dac97d5 fix: bind planner writes and approved delivery retries to verified workflow inputs
> 追加实现 commit: 09bd531a fix: preserve legacy review targets and show workflow preparation blockers
> 追加实现 commit: 10de06eb fix: refresh the current worktree when opening workspace changes
> 追加实现 commit: f60102c3 fix: open the task confirmed by the creation receipt
> 集成 commit: bf93ea3a chore: sync nightly 1217 chat and delivery updates into the acceptance worktree

用户已要求执行 P0 修复和最新工作流完整验证。使用隔离测试项目，在校验最新工作流时发现异常重启后恢复动作选错，以及真实模型返回中文选项导致 Channel 自动化误判。仅处理阻断验证的路径，保留原验收条件。

- 实现阶段异常退出后，以原操作恢复 -> verify: check 原请求身份保持，旧尝试失效，重复执行不二次派发
- 独立复测审核阶段的恢复边界 -> verify: check 过期和未授权操作不复活
- 通过不同文案创建讨论群 -> verify: check 模型与脚本化提供方均按受理对象验证，错误团队和未受理状态无法放行
- P0 验收和审阅 -> verify: check 区分真实环境、自动化和未覆盖边界，附操作截图和报告
- 用实际角色权限生成 PRD -> verify: check 默认 project_writer 仅写测试用设计文档，模拟和真实提供方采用同一路径
- 验证阶段重启后主机采证 -> verify: check 在读者工位元数据已重置时仍严格绑定原请求与冻结候选，拒绝错误路径、变更的引用及脏工作树
- 标准 PRD 计划工件 -> verify: check 仅无独立检出的规划读者可在基线内写运行中请求绑定的计划工件，禁止业务文件、越界路径及失效授权。
- 交付失败后保留受控重试 -> verify: check 同轮裁定通过不能使未成功的交付消失，必须核对原 run、claim 与终态。
- 追加真实主机检查 -> verify: check 四种启动路径、Codex 钩子原生摘要、只读环境复用和隔离页面截图。分别记录宿主依赖和产品问题。
- 旧版主会话问题链接与收件箱 -> verify: check 旧链接保留项目、线程、事件和初始版本。新版目标优先，过期请求不能重放。按当前 Owner 问题投递规范复测真实收件箱、频道、看板。
- Git 基线缺失时解释拒绝 -> verify: check 旧页面丢弃了结构化原因。真实授权触发 409 后复核返回，增补显示原因和建议的浏览器回归。使用具名基线测试出方案，对无正文计划验证不放行。
- 工作树预览后打开差异 -> verify: check 外部修改后点击工作区差异应显示当前版本，从历史回合返回也不能停留在冻结快照。
- 从新建任务回执打开任务 -> verify: check 列表尚未同步时按服务端返回的任务编号定位，缺少编号时只能打开任务板，不采用提案中的编号。
- 验收期间远端更新 -> verify: check 隔离分支同步至 ed7b7829，复测 Web 审批、交接、候选预览、回执以及合并后的相关测试。

## 验收结果

本任务归档本轮修复和已执行的验收。64 个 P0 场景均记录了本轮检查，其中 26 项符合完整判定，38 项仍缺部分证据。未批准全量放行。飞书按约定不在范围内。

- 从 11e6bb66 开始，远端起点 d22190fb。后续把 dev_nightly_1217 的 ed7b7829 同步到隔离分支。该次上游更新未改控制器、Skill 和运行内核。
- 09bd531a 的扩展 Python 全量结果为 23,542 项通过、45 项跳过、30 条警告。同步后的 bf93ea3a 按 f60102c3 的差异执行影响检查，1,842 项通过、29 条警告。Web 类型、单元、生产构建、体积预算和 Docker 浏览器样例 47 项通过。不同套件存在交集。
- 真实 Codex GPT-6.2-Sol High 与 Antigravity Gemini 4 Neon High 在隔离项目运行。Light 和 Issue 各通过六项裁定。Light 的实现和验证中断测试、同候选恢复、审批重试及重复审批拒绝均有记录。Issue 两次未判定后，按同一目标和提交补齐独立容器回执并通过。交付后分别从 458e820 和 e650075 重启，Agent Browser 17 步和 66 步全部通过，候选和交付文件树一致。两者只合入合成项目的 dev。
- Channel 标准方案到达计划审批。Kanban 起初受计划工件权限限制，修复后经 CLI 重跑并复核页面与原件。未替所有者启动标准方案。收件箱真实 Web/API 样例 4 项通过。
- 工作区差异面板先复现旧快照，再用相同外部修改核实首次点击显示两个文件。双击创建提案只生成一个回合，审批后创建一个任务。新版按服务端回执打开准确的任务详情，刷新保持，缺编号时仅进任务板。列表投影仍有短暂延迟。
- 34 条技能投递记录匹配源文件及运行副本哈希，16 条能匹配 Codex 返回的正文。未证明全部按需读取。9 份评分卡重放一致。缺实现包时严格流程预检阻止启动，恢复后解除，不依赖 Ollama。

## 证据与剩余范围

[验收报告](http://10.9.100.142:8015/real-validation-plan-20261215/nightly-1217/real-14f44faa/live/p0-0903/) 提供分场景轨迹、前后对照和可下载清单。1,885 条截图和回执记录包含重复画面，共 1,313 个不同摘要。1,935 个报告及媒体地址通过访问校验。Light 目标完成事件 evt-686f0324b715，Issue 目标完成事件 evt-74537c63172f。

尚缺标准方案审批后整图调度与限次返工、原主对话向后续需求及缺陷自动回传、原任务修复关系、跨项目失效写者、持久化业务库和应用审计等证据。两条完整真实模型流程在上游同步前执行，同步后进行了受影响的主机和浏览器回归。测试内核已正常停止，未修改或推送共享分支。
