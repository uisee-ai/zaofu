# Main Agent 交付预览、回复进度和权限提示
> 状态: done
> 实现 commit: 0e0c3c73 fix: connect Main Agent replies to verified previews and live progress

- 从最终回复或变更卡打开 HTML -> verify: check 本项目绝对和相对路径可访问，支持隔离预览、源码、变更与失败回退，受控适配视口高度，拒绝越界、过期或截断内容。
- 运行中调整权限并恢复对话 -> verify: check 标明仅后续发送生效，确认后按原需求继续，不变更在途授权，刷新不继承高权限。
- 查看运行步骤、刷新和变更 -> verify: check 工具记录合并，状态可读，失败可定位，等待与执行有区别，文件变化可见，保留本轮变更及验证范围。
- 同时给本机 T3 Code 与修复后的 ZaoFu 下发全新游戏 -> verify: check 实际回复、预览与试玩结果，留存对照证据。

## 验证结果

基线为 `dev_nightly_1220` 的 `70776d86`，本地证据目录为 `reports/main-agent-relay-20261221T120703Z/`。构建与测试使用区分大小写的 APFS 检出，逐文件核对与提交内容一致。

- Web 构建、包大小、类型、样式、翻译和单元测试通过。聚焦 Python 61 项通过，预合入门禁 55 项通过、1 项跳过。
- Docker `mcp/playwright:latest` 的 Chromium 149 通过 42 项产品用例、4 项旧游戏和 4 项新游戏检查。桌面和窄屏各验证一次离线报告。已覆盖延迟加载的变更、链接与版本、权限单次续发、取消、刷新、等待状态、命令合并、失败展示、顶部差异及分离的验证范围。
- 本机 Computer Use 同题并发，T3 Code 与 ZaoFu 各只新增 index.html。T3 显示 3 分 03 秒，ZaoFu 显示 3 分 09 秒。原会话补修前首次点击失败，补修后从回复、变更卡均可试玩，重载保留完整阶段和工具结果。键盘和触屏仿真可操作，受控碰撞验证胜负及重开。未测手机真机或云端。
- `python scripts/dev-verify.py run --base HEAD --workers 4 --keep-going` 的 macOS 扩展 Python 测试 2777 项通过、1 项跳过、15 项失败，全部在未修改基线同样失败。Linux 针对上述 15 项和 61 项聚焦测试复测，74 项通过、1 项跳过、1 项失败。剩余 `tests/test_reader_snapshot_runtime.py::test_setup_cancel_event_and_progress_projection` 在 Linux 未修改基线亦超过 10 秒，属于既有问题，未修改读者运行时。
- 详见本地 `report.html`、`evidence/ui-final.log`、`evidence/verify-receipt.json`、`evidence/linux2.log` 和基线摘要。临时服务已关闭。
