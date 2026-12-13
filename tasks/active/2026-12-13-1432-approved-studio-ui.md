# 工作台双语与界面体验
> 状态: active

用户批准在新工作树执行界面优化，保持左侧任务栏布局、入口、顺序、交互不变。基线 dev_nightly_1213，14982f31。

- 设置切换中文、英文及跟随系统 -> verify: check 语言、预览与日期设置、刷新持久化、用户内容原文、翻译缺项检查。
- 从 Chat 切换专注模式并查看工作流、任务和追踪 -> verify: check 退出、换页、输入草稿、状态反馈、窄屏、主题与减少动画。
- 打开执行监控并选择运行与阶段 -> verify: check 实例存活口径、阶段及尝试的增量用量、未归因、时间线和旧接口回退。
- 打开设置里的提供方管理与模型选择 -> verify: check 可用性、原因、能力及重新检测，不允许选择不可用后端。
- 构建、聚焦测试、Docker 浏览器检查 -> verify: check 桌面与手机界面、原有导航行为及无副作用。

本地实施说明见 `docs/impl/studio-ui.md`，按仓库规则不跟踪。共享行为契约由 `tests/test_studio_ui.py`、`web/tests/studio-ui.spec.ts` 和 `web/tests/monitorModel.test.ts` 覆盖。
