# 工作流、循环与追踪的一致性和定位体验
> 状态: done
> 实现 commit: a1ee34cc feat: refine workflow monitoring and preserve Loop and trace context

本次获准在 dev_nightly_1225 的 12cddcff 上优化三页。保留工作项入口、立体分层回放、数据维度和受控操作。仅修改 Web，不变更内核或新增权威数据。

- 从工作流进入循环并返回 -> verify: 保留运行绑定与原视图，遇到不一致时不自动聚焦其他运行。失败运行优先显示排查线索。
- 从回放查看追踪 -> verify: 明确区分精确追踪、任务匹配和项目列表，任务标识不能靠前缀误命中。保留普通搜索和原有链接。
- 对照三页列表与详情 -> verify: 统一时区、视觉层级与筛选方式，保留指标，缩减重复信息，窄屏能阅读阶段和单次尝试详情。
- 运行定向回归与浏览器检查 -> verify: 检查中英文、明暗主题及窄屏，注明数据来源和验证边界。

## 验收记录

- 在 12cddcff 的隔离检出中核对 28 个路径，逐文件校验与实现提交前的内容一致。`scripts/dev-verify.py plan/run --base 12cddcff` 通过，包含 10 项指令契约、TypeScript 检查和前端单元测试。单独运行 `npm run test:unit -- tests/monitoring.test.ts` 通过，覆盖同前缀任务、跨项目返回保护、重复记录、图节点恢复、耗时排序和跨日时区。
- Web 生产构建、样式令牌检查、1,973 条翻译检查和打包体积预算均通过。Vite 提示 Mermaid 与数学渲染、代码块与 Shiki 存在循环分块。
- macOS 内置浏览器交互验收使用 `http://127.0.0.1:18785/?project=ui-review&page=workflows` 的隔离构建和仓库测试样例。检查了中文浅色和英文深色界面。1280×720 的工作流首屏完整显示 8 条，搜索 RUN-308 后全部和已完成均为 1。368×800 下定位任务后首刻度可见，时间轴横向偏移为 0，抽屉显示 09:00:00–09:00:30。
- REQ-306 默认进入运行记录，RUN-306 与当前运行不一致时没有回放控件，返回后保留原请求和记录页。REQ-308 从产物进入 RUN-308，点最近失败可定位 09:00:30，展开拓扑使用 Asia/Tokyo，近期尝试可展开和收起。
- ZF-104 首批 50 条命中 1 条，排除 ZF-1040。加载到 51 条后命中 2 条并暂停列表刷新，回到最新恢复 50 条。列表和详情均可回到原循环，分别核对失败点与 09:02:30 的尝试，再返回工作流原产物页。追踪过滤范围限于已加载摘要中明确列出的任务 ID。
- 仅验收 Web。未调用真实项目 API 或 Provider，未替换本机 8001 服务。临时服务及验证检出已清理。本机 Docker 链接指向未挂载的应用，缺少守护进程套接字，未运行自动化浏览器套件。待 Docker 可用时，在 `mcp/playwright:latest` 中从 web 目录运行 `npm run e2e -- tests/workflow-index.spec.ts tests/loop-page.spec.ts tests/traces-page.spec.ts`。
- 本地构建、校验及范围清单保存在 `reports/workflow-monitoring-20261225T0251Z/`。
