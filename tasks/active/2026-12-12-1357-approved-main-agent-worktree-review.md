# Main Agent 首批工作树与页面修复

> 状态: active · [批准的 Spec](../../docs/spec/approved/main-agent-worktree-review.md)

批次起点 `24dbb97f`。各项均需验证真实入口与拒绝路径。

- [ ] 05 回退预览 -> verify: 并行工作树隔离，保护新增内容。
- [ ] 06 变更评审 -> verify: 删除行定位、版本与独立测试证据一致。
- [ ] 09 运行项目 -> verify: 授权、重试、服务归属与停止隔离。
- [ ] 10 运行页批注 -> verify: 原线程、同页复测、失效拒绝与脱敏。

## 验证入口

- [05 检查点与恢复](../../tests/test_main_bot_rewind.py) 和 [06 单轮评审](../../tests/test_main_bot_review.py) 使用临时 Git 仓库，检查不同目录、连续删除行和版本失效。
- [09 运行项目](../../tests/test_main_bot_service.py) 使用真实 HTTP 服务。Linux 直接测试准备脚本，macOS 分别验证缺少进程清单时拒绝，以及只替换清单后的准备和重试。
- [10 页面批注](../../tests/test_main_bot_page_review.py) 通过真实聊天入口、模拟模型和独立测试重放订单问题。Docker 主机用例另验隔离脚本、拦截写入和脱敏选区。
