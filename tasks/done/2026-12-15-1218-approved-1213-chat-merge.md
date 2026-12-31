# 合入 1213 的主对话能力

> 状态: done

用户授权将本批次 ZaoFu 改动合入 dev_nightly_1213，不包含独立 Controller 工作。目标起点 9e71e296。

- 核对本地分支 ed567555 与云端验证分支 52c69748 -> verify: 保留原生凭据与调用、回合诊断、仅文本和显式权限选择，不带入 Controller 接入层和云端部署的额外差异。
- 提取已验证的成功诊断修复及 Codex 权限入口 -> verify: 确认测试、构建与授权行为，保留 Ask 和 Plan，检查合并门禁。
- 合入 1213 -> verify: 实际合并树与候选一致，重跑受影响检查，核对 Git 状态，不推送、不发版。

> 实现 commit: c44e9924 feat: bring explicit Codex permission review and successful turn diagnostics to nightly chat
> 合并 commit: 4e59428f feat: merge Dashboard provider diagnostics, text-only chat and explicit Codex permission review

## 合并范围

- 从 1213 的 9e71e296 开始，沿用本地分支 ed567555 的原生凭据、历史线程、Token 统计、分阶段诊断及 Claude 仅文本。按路径提取 d83c2592 的成功回合诊断修复与 4301f3b9 的显式权限入口。合并提交共 55 个文件，包含本记录。
- 复用 ZaoFu 内已有的工作区 CPA 凭据读取接口。Controller 仓库、ZaoFu 的 Controller 集成目录、云端专用模型策略、Claude SDK 受管接入及部署文件均未改动。没有重新部署、重启 8001 或推送远端。
- 目标主工作树已有运行记录，测试在独立工作树执行。候选与合并提交的 Git 树一致。原云端和本地验证工作树保留，不把此前的真实云端结果视为本次合并树的真实验证。

## 验证

- 合并前后门禁各 54 通过、1 跳过。合并前聚焦测试 176 通过，合并后受影响的 9 个测试文件 169 通过。生产构建与打包预算通过，前端类型检查和单测合并前后通过。初次复用云端依赖引入额外 Node 类型，按本地锁文件重新安装后构建通过。
- Docker Chromium 浏览器夹具共 21 项，最终 20 项直接通过、1 项重试通过。前两轮分别有 2 项超时，跟踪记录有 ERR_NETWORK_CHANGED。
- dev-verify 以 9e71e296 为基线选择 941 个测试模块。首轮 11239 通过、5 跳过、28 失败、12 个模块收集错误。补齐隔离环境的 controller 测试依赖后，12 个模块和受依赖影响的另一个模块并行复跑 161 通过。已结束重复的串行复测。
- 同组 28 个失败在未改动的 9e71e296 上均能复现。补依赖后双方 1 项恢复、其余 27 项的用例和失败位置相同，未发现本次合并新增失败。大范围回归仍有基线失败，未修改无关测试。未运行新一轮真实 Provider。
- 本机证据位于 reports/worktree-archives/20261215-1218-codex-1213-chat/，包含合并差异、基线对照及测试日志。
