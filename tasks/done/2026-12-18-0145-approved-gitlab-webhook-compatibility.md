# GitLab Webhook 新旧版本来源校验

> 状态: done
> 实现 commit: 6f142c64 fix: authenticate current and legacy GitLab issue webhooks

用户批准修复 GitLab 旧版事件缺少实例头导致的拒收，保留新版来源、项目和密钥校验以及去重逻辑。

- 在冻结基线的真实路由复现缺头工单回调 -> verify: 旧实现返回 403 Wrong server。
- 通过已验证密钥和项目的回调分别走新版实例头和旧版项目来源 -> verify: 受信事件均成功，重放仅生效一次。
- 使用错密钥、错误站点、错误项目和不完整来源 -> verify: 拒绝且无副作用，显式错误的实例头不得降级。
- 运行受影响回归、文档检查与独立验收 -> verify: 记录实际执行范围、结果及环境限制。

## 验收记录

- 冻结基线 `14f44faaf5ba93397554a06c0852f865df39a469`。原始路由测试复现缺头 403，首次 3 失败、1 通过。
- `tested_sha=6f142c64aa1fd95fcecb0002530dea788a66a11d`。提交后干净工作树运行 `python -m pytest tests/test_gitlab_webhooks.py tests/test_project_integrations.py -q --no-cov`，31 项通过。
- 实现阶段运行 `python scripts/dev-verify.py plan` 与 `run`，均使用上述基线并指定两份专项测试。首次缺少 Controller 可选依赖，补齐后重新执行。1811 项通过，28 个依赖弃用警告，Web 类型检查和单元测试通过。单独运行 `npm run build` 通过。
- 真实 GitLab 13.12.15 私有测试项目 4564 的工单 #2 原始缺头事件经临时私网 HTTPS 入口原样转交，返回 200。1.11 秒内更新标题，同一绑定重放仅一条审计。测试结束后关闭样例工单，移除 Hook，断开连接并撤销临时凭据。
- 新版实例头和签名由受控请求覆盖，签名计算采用独立实现。正文篡改、超时、明文降级、错误来源、项目与密钥均被拒绝。未运行真实新版 GitLab 实例，未合并或部署。现场记录位于验收报告 gitlab-ci/ 的 F01 至 F27。
