> 状态: done

> 实现 commit: 38df2f29 feat(main-agent): persist scoped chat permissions and recheck sandbox eligibility

# Main Agent 按会话保存权限选择

- 选择 Full Access、刷新和重新进入 -> verify: 从服务端同一用户、工作区、项目、会话和检出目录恢复，不从历史消息升权。
- 新对话、切换身份或检出目录、手动降级与撤销 -> verify: 使用 Ask，未保存或已失效的选择不得发出高权限请求。
- 复用权限选择器 -> verify: 去掉重复恢复条，不重放用户消息，保留当前轮与下一轮的区别。

## 验收

- 24 项后端聚焦测试通过，覆盖实际 FastAPI 路由、身份与项目隔离、跨代次、过期版本、授权撤销、控制端不可用及原有项目工具。Gateway 身份与 Controller 传输使用隔离测试夹具。
- Docker Chromium 回归 12 项通过，覆盖两个选择器、跨会话和检出目录、重新加载、保存失败和撤销后保留草稿。前端使用模拟 API。类型检查、翻译检查、生产构建及体积检查通过。
- 合入前哨兵测试 94 项通过、1 项跳过。扩大回归、合入后验证与 GPU 环境发布另行核对。
