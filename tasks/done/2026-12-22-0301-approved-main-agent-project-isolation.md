# Main Agent 项目隔离与额外目录授权
> 状态: done
> 实现 commit: aece76fb fix: isolate Main Agent project commands and approve external reads

用户已批准 P0–P2 优化。在本机和 claw02 验证 Codex、Claude Code 的项目边界，更新 HTML 报告。
- step -> verify: 在 A 项目执行，默认禁止读取和写入 B，包括 Full Access、绝对路径及软链接。
- step -> verify: 明示允许额外目录一次或本会话，拒绝、撤销或过期后阻止访问，独立项目和会话互不继承。
- step -> verify: UI 说明边界和授权范围，限制依赖查找，记录两台主机的实际检查与真实模型结果。


## 验证结果

- 基线 366086a4。Linux 本机和 claw02 使用独立的临时项目，7 个后端文件与测试文件摘要一致。两台主机的 Codex 和 Claude Code 工具入口及命令隔离均为 22/22 通过。默认拒绝兄弟项目读写、软链接、未授权目录及常见全局依赖搜索。外部目录只读。一次性授权不复用，会话授权可撤销，过期和目录替换被拒绝。
- 真实服务完成 3/4 组。本机 Codex、Claude Code 和 claw02 Codex 均通过默认边界、允许一次、拒绝、连续三轮会话授权与撤销、Playwright 依赖缺失检查。claw02 的 Claude Code OAuth 已过期，登录前工具调用为 0，真实会话仍需 uisee 重新登录后补测。主机侧工具检查单独计数，未更换在线服务。
- Codex 内置浏览器在本机通过真实 Claude Code 手动验证审批、复用、撤销和拒绝。匿名撤销返回 403，有效身份仅影响当前对话。Web 构建、类型检查、单元测试及 53 项容器浏览器测试通过。基于 366086a4 的 dev-verify 确定性测试通过 2799 项，聚焦检查通过 142 项，预合并检查 55 项通过、1 项跳过。
- 本地报告及 9 张截图位于 `reports/zaofu-project-isolation-20261222/index.html`，原 `reports/zaofu-claw02-20261222/index.html` 已补充入口。报告目录按仓库规则保留在本机。
