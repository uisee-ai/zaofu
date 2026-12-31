# 云端同步与真实对话验证

> 状态: done

用户授权将当前版本同步至本机 k3s 云端验证。使用独立集成分支，保留原有工作区和服务配置。

- 合并云端运行时基线 `c4f1bed0` 和本地 `ed567555` -> 核实云端模型策略、凭据优先级和本地默认行为。
- 构建可回滚镜像并同步 gm03 -> 核对镜像、就绪状态和用户登录，其他工作区保持原状。
- 网页新对话 -> 核对回复、用量、权限、失败诊断和刷新结果。

> 实现 commit: bc9ed382 feat: integrate Dashboard diagnostics and text-only chat with the managed cloud runtime
> 实现 commit: d83c2592 fix: distinguish completed chat turns from execution failures
> 实现 commit: 17024cbe fix: route managed Claude SDK turns through workspace admission and CPA

## 云端验证结果

- 仅升级本机 k3s 测试工作区 `gm03` 的 `jump-fish`，以工作区所有者登录 OIDC，按 Controller 的镜像操作保留其余绑定和资源。最终为第 9 代、策略 7，运行镜像对应 `17024cbe`。平台已有 8 个工作区全部就绪，另外 7 个的 Pod UID、镜像和重启次数与升级前一致。
- Controller 的 `gm-codex` 模板指向新镜像，新建或采纳该模板时会使用它。共享 Gateway 使用支持两套静态资源的灰度镜像，按已认证工作区加载前端。仅目标工作区选用本批次资源，未绑定和其他工作区保留原版。在 Docker Chromium 验证三种选择及首次渲染。灰度选择只影响资源加载，授权仍由 Gateway 与 Controller 负责。该包装只用于本地集群，未修改 Controller 仓库。
- 旧工作区批准时间早于自动交付服务生效时间。按 Controller 批准的代次为已有交付角色补齐限定名称的工作区凭据及采集器资源。第 5、7 代本次新增的临时规则已移除，保留第 9 代规则。再次升级此旧实例时需要同步新代次的交付授权。
- 首次验证发现工作区内升级不更新共享 Gateway 静态资源、已成功的 `provider_completed` 显示重试提示、普通 Claude SDK 使用自带 CLI 报 `/login`。已分别验证双版本资源选择、成功回合的历史诊断重放，以及 SDK 经 Controller 准入、工作区 CLI 和计量回执的真实新对话。
- 最终版本通过网页各新建一条对话并提交一次。模型为 `gpt-6-astra`，三条记录的网页授权均通过，Controller 记录均已结算。输入与输出为诊断接口和页面展开后显示的本回合 Token 数。

| 入口 | 实际回复或失败 | 输入 / 输出 | 复核 |
| --- | --- | --- | --- |
| Claude Ask | `ZF_K3S_61C56912` | 22379 / 13 | 首次自动刷新等待超时，重新登录打开原对话并刷新后内容和用量一致，未测试工具执行 |
| Claude 仅文本 | `ZF_K3S_694EF2CB` | 580 / 13 | 工具禁用，刷新后内容和用量一致 |
| Codex Ask | `sandbox_unsupported` | 无记录 | 容器内 bwrap 创建命名空间被拒绝，推理没有开始，刷新后诊断一致 |

本批次未放宽沙箱或切换 Full Access，未将 Codex Ask 视为通过。仅文本保持 Claude 显式选用。此前本地受控 Dashboard 测试使用原生 Claude CLI 加模拟上游，本地 Codex 和 Antigravity 的原生真实调用单独通过。8001 健康检查返回 `1b4cbd08`，本次未替换本地服务。没有重测所有订阅或所有工作流。

## 回归与证据

- 基线 `c4f1bed0` 的自动计划首轮 16724 通过、21 跳过、2 失败。文件行数和 CLI 用例的凭据探针签名已修复，相关模块重跑 38 通过、1 跳过。未对最终版本重跑全部 1376 个模块。
- `bc9ed382` 之后增量自动验证 1887 通过，`d83c2592` 之后增量自动验证 621 通过，前端类型检查与单测通过。SDK 聚焦测试 63 通过。前端构建、打包预算、Ruff、预合并检查和 10 项流程冒烟通过。
- 本机证据位于 `reports/cloud-sync-20261215/`，包含版本、按回合核对的执行记录、浏览器输入与回复截图、回归结果。此目录不进入 Git。
