# 统一收件箱的中文名称
> 状态: done
> 实现 commit: 1adfa3c4 fix: restore the Chinese Inbox label and return link

范围为 dev_nightly_1225 中文导航与返回收件箱文案，保留状态筛选和现有路由。

- 查看中文侧栏、收件箱页面和决策返回入口 -> verify: 页面名为「收件箱」，返回入口为「返回收件箱」。
- 检查工作流筛选和英文翻译 -> verify: 「待处理」仍是状态筛选，英文页面名保持 Inbox。

## 验证结果

- 基于 fadea5b7 独立检出执行 `scripts/dev-verify.py plan --base HEAD` 和 `run --base HEAD`。四个路径与提交前逐文件校验一致。10 项契约、类型检查、前端单测、翻译检查、生产构建及体积预算通过。
- 聚焦 `uiPreferences.test.ts`，修改前中文收件箱断言失败，修改后通过。英文 Inbox、中文返回名称和待处理状态有独立断言。检查 DecisionFocus 的返回入口仍指向 inbox，来自频道时仍返回原话题。
- macOS 内置浏览器通过 `http://127.0.0.1:8003/?project=ui-review&page=inbox` 的样例数据验证。导航、页面标题和列表标题均为「收件箱」，工作流筛选为「待处理 3」。点击侧栏后回到 page=inbox。未执行真实审批或自动化浏览器测试。
