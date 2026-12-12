# Main Agent 首批工作树与页面修复

> 状态: done · [批准的 Spec](../../docs/spec/approved/main-agent-worktree-review.md)

> 实现 commit: bc8e779c feat: connect worktree rewind, turn review, local services and page annotations

批次起点 `24dbb97f`。以下验收覆盖实际入口及拒绝路径。

- [x] 05 回退预览 -> verify: 并行工作树隔离，保护新增内容。
- [x] 06 变更评审 -> verify: 删除行定位、版本与独立测试证据一致。
- [x] 09 运行项目 -> verify: 授权、重试、服务归属与停止隔离。
- [x] 10 运行页批注 -> verify: 原线程、同页复测、失效拒绝与脱敏。

## 验证入口

- [05 检查点与恢复](../../tests/test_main_bot_rewind.py) 和 [06 单轮评审](../../tests/test_main_bot_review.py) 使用临时 Git 仓库，检查不同目录、连续删除行和版本失效。
- [09 运行项目](../../tests/test_main_bot_service.py) 使用真实 HTTP 服务。Linux 直接测试准备脚本，macOS 分别验证缺少进程清单时拒绝，以及只替换清单后的准备和重试。
- [10 页面批注](../../tests/test_main_bot_page_review.py) 通过真实聊天入口、模拟模型和独立测试重放订单问题。Docker 主机用例另验隔离脚本、拦截写入和脱敏选区。

## 验收结果

- 05 在 B 仍有写入者时预览和回退 A，保留 A 前一轮修改、新文件和用户暂存区，不动 B 和主目录。单独实测了同树服务运行期间允许聊天修改但拒绝恢复。
- 06 删除行分别定位到旧侧 10、11。验证过期后须重新选择。真实 Node 和 pytest 子进程分别覆盖失败和修复结果，测试内容变化后不会关联旧失败。
- 09 两棵树分别启动 HTTP 服务，核对 PID、监听地址和日志。重试复用原目录，重复启动只有一个实例。缺少 Linux procfs 时，环境检查会拒绝需要该能力的准备脚本。
- 10 提交后用 Docker 浏览器操作订单页。页面和真实 Node 回归测试先报 10，模拟模型在 A 将加法改为乘法。页面复测为 21，独立测试通过，原失败过期。停止服务后确认仅回退 total.cjs，主目录和 B 不变。未调用真实模型，未执行支付或登录。

## 验证范围与基线

聚焦后端 191 项通过，另跑主机 2 项通过。Web 类型、单元、构建、令牌样式检查及 Ruff 通过。Docker Chromium 17 项前端回归和 1 项本地 API 联调通过。合并前哨兵 54 通过、1 跳过，模拟工作流 10 通过。

批次影响范围验证有 2359 项通过、7 跳过、25 失败，整体退出码 1。25 个失败节点逐项在批次起点复现。Linux 上两版均有 20 个 GitIsolationConfig 字段覆盖检查失败，另 5 项依赖 procfs 的主机测试均通过。本批不改动这些检查。未运行全量 pytest。报告、截图、视频和 trace 保存在本机 `reports/main-agent-loop-20261212T135757Z/`。
