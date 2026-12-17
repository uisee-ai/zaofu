# GitLab 集成联调与工单同步修复

> 状态: done

> 实现 commit: c852b150 fix: order GitLab issue scans by updated_at

按用户要求在当前 Dashboard 接入自建 GitLab，并在新建私有测试项目中验证。只绑定隔离仓库，保留人工决策，不启用回写或创建执行任务。首次预览返回 HTTP 400，已将问题定位到工单列表的排序参数。

- 模拟 GitLab 全量和增量读取 -> verify: 两次查询使用 GitLab 的更新时间排序字段，增量带时间游标。
- 通过集成入口预览并绑定测试项目 -> verify: 缺陷和功能标签各产生一条记录，刷新已有条目时不重复。
- 复核 Dashboard 的周期同步和 Git 读取 -> verify: 服务能从持久化配置读取，测试仓库分支可核对，未开启写入。

## 验证结果

- 真实 GitLab 接口对 `order_by=updated` 返回 400。改为 `updated_at` 后，预览和增量读取均返回 200，GitHub 查询保持原样。
- 在隔离检出中，旧实现的 GitLab 用例失败，修复后通过。以 `6c34bd95` 为基线，对实现提交执行 `scripts/dev-verify.py plan` 和 `run`，3 个路径，53 项通过。未执行全量或合并门禁。
- 仅在新建的私有沙盒创建两条测试工单。标签分别识别为缺陷、增强需求。手动刷新后第一条描述更新，第二条描述经 Dashboard 的五分钟定时同步更新。仍为两条，未采纳为功能或触发任务。
- 在临时本机登录环境使用 Docker Chromium 访问同一工作区的真实 API。集成设置、工单、详情与功能候选通过。原 Dashboard 的匿名集成请求返回 401，保留原登录配置。
- 只为测试项目绑定 Pull。HTTPS 克隆和分支核对成功，未绑定 Push，未测试远端推送或工单回写。令牌未出现在 API 响应、项目配置、Git 远端或实现提交中。
- 本地验证记录位于 `docs/records/2026-12-17-0323-gitlab-sync/`。实施说明 `docs/impl/issue-feature-integrations.md` 已在本地同步，两处均由仓库忽略。
