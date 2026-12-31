# Build and qualify the latest ZaoFu source for the managed k3s pilot
> 状态: done

User requested an updated full build and repeat acceptance on gm04 and gm05.

- Pull source -> verify: preserve the current branch including reviewed Ask, confirm upstream ancestry.
- Integrate deployed cloud contracts -> verify: accept the existing CPA model policy, qualify provider admission, check web and image builds.
- Roll out -> verify: compare packaged source and assets, use owner and administrator operations, recheck both projects and record any remaining limitations.

> 实现 commit: d77cfbac build: integrate latest nightly with managed k3s delivery contracts

## 验证记录

本次完成源码构建和两个试点的复测。结果不代表全量回归通过。

- 来源核对 → 两仓库均执行快进拉取。构建包含远端 nightly、本地已批准的 Main Agent 修复和现网受管配置合同。使用 Git 归档、锁定依赖和完整 Web 构建。镜像内实际加载两份试点部署配置成功。
- 本地验证 → 针对性测试 207 项通过，预合并 54 项通过、1 项跳过，流程冒烟 10 项通过。前端单元测试、类型检查、包体检查、ruff、指令合同和镜像自检通过。
- 部署验证 → Helm 47 升至 48，Controller 程序镜像未变。运行时摘要为 `sha256:a8c4cf8114454366203a2bea6c3052c55015740290587776f25eb5144a1ea642`。两个实例均为 4 核、8 GiB、原 30 GiB 工作卷，策略 5 已应用。每个实例比对 2,251 个文件，浏览器四项入口资源校验一致。
- 交互验证 → 两个既有试点账号均完成登录、拒绝写入、单次授权、刷新后回读、Diff 测试、向导检查和退出。4 个文件一致，8 个测试文件通过。CPA 17 条请求均成功，239,702 tokens 与 Controller 和团队扣量一致，未遗留占用中的租约。
- 验证限制 → 未重做账号申请。原生 Codex 沙箱检查未通过，两条历史待办未派发。扩展回归以 db84713c 为基线，20 分钟到达 22% 后超时。对 9 个相关文件在虚拟环境中复跑，338 项通过、1 项跳过、16 项失败。单跑 tests/test_hook_literal_result_stdin.py，db84713c 和构建版均为 24 项通过、相同 16 项失败，涉及 Worker 写入保护。这一问题仍需独立排查。
- 本机证据 → zaofu-k3s-d77cfbac-20261216.html，包含 74 张截图，已验证桌面及手机宽度下的筛选、图片解码和翻页。证据和运行数据不入库。
