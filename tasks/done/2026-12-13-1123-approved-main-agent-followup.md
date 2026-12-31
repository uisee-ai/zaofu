# Main Agent 忙时发送与队列

> 状态: done
> 实现 commit: 443fb234 feat: unify chat actions and safely steer queued follow-ups

用户批准 P0–P1，基线为 dev_nightly_1213 的 be737b36。采用 Orca 单按钮，忙时默认排到下一轮，允许切换为优先即时追加。保留真实停止、排队和回执核对能力。

- P0 空闲、回复中、键入后观察输入框 -> verify: 始终只有一个主按钮，无常驻排队和等待文字，已有审批和问题可正常处理。
- P0 输入中文、换行、打开菜单、按 Esc 和发送 -> verify: 输入法及弹层优先，只有显式停止才中止本轮，无双击误停。
- P0 分别用默认和组合键发送 -> verify: 真实区分下一轮和当前轮，不支持追加时提示，失败不误报送达。
- P1 切换默认方式、按住修饰键、重新载入 -> verify: 按钮预览与实际路由一致，偏好在本机保留。
- P1 入队、拖动或键盘排序、编辑、移除、立即追加 -> verify: 只有实际队列出现，次序可恢复，编辑锁和未知回执防止自动重发。
- P1 切换会话和工作树、并发提交与原轮结束 -> verify: 不跨范围投递，不丢失新草稿，重复请求只产生一次追加。

## 验收记录

- 默认 Enter 排到下一轮，⌘ Enter 或 Ctrl Enter 即时追加。设置中可交换两者。支持队首快捷键、触摸和键盘排序、输入法保护、停止重试和强制停止。
- Docker Chromium 149.0.7827.0、Playwright 1.59.1 运行 55 项场景，全部通过。中英文各检查 1440、603、390 像素宽度共 96 个画面，通过。独立联调走受控 API 和临时 SQLite，实测入队两条、排序、编辑、刷新、保留草稿追加队首、即时追加、移除，核对两次提供方调用和两份送达回执。提供方使用测试替身，未调用真实模型。
- 构建、类型检查、前端单元测试、中英文手册检查通过。合并前检查 54 通过、1 跳过。批次基线 be737b36，自动验证的 macOS 后端 1921 通过、1 跳过、5 失败。同一批 5 个主机探针节点在隔离 Linux 中全部通过。未跑全量 pytest。
- 末轮补测包含过期编辑锁、队列竞争和附件派发，后端聚焦测试 95 通过，交接校验 2 通过，再次运行浏览器与隔离后端联调通过。Web 与后端测试之间有重叠，各层结果独立记录。
- 使用说明见[Web 手册](../../docs/manual/06-web-observability-e2e.md)。本地说明为 `docs/impl/main-agent-context-tools.md`。本地报告 `reports/main-agent-followup-20261213/index.html` 及同目录中的 `submitted-source.json`、`run.json`、`docker/checks-summary.json`、`docker/live2/store.json`、`linux/summary.md` 记录代码、测试分层和截图。
