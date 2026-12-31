> 状态: done

合并前结构检查 → 提取经授权的项目移除响应处理，并验证工作区 HTTP 入口、主项目保护和失败后重试。

> 实现 commit: 833252f1b refactor: isolate workspace project removal responses from the web server

- 经授权的 Web 路由 → 移除结果处理移至独立 Web 模块。默认项目仍受保护，待确认返回 409，确认后移除，重复移除返回 404，目标项目数据保留。
- 聚焦 HTTP 路由和文件行数上限测试 2 通过。与目标分支最新代码合成的隔离工作树中，dev-premerge-gate 通过 95 项、跳过 1 项。未放宽结构检查上限。
