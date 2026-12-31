# Stable viewport units in Main Agent HTML preview

> 状态: done
> 实现 commit: 2d3101288 fix: use the bounded panel viewport for Main Agent HTML previews

- Replay the original Papertrail response -> verify: reproduce the rejection before making changes and retain the original HTML for comparison.
- Open an inline HTML preview with viewport height units -> verify: preserve CSS viewport behavior, constrain the viewport, keep long content reachable and prevent feedback between content and frame height.
- Check preview boundaries -> verify: retain sandbox, CSP, message boundaries and existing safety guards. Recheck ordinary auto-sized content.
- Open Preview HTML from the same Main Agent turn in the in-app browser -> verify: no source editing, keyboard cancellation and successful partial archive with the locked file retained.

## 验证结果

- 在 a8476e026 基线上通过本机内置浏览器与真实 API 重现 Papertrail 的 viewport-height 报错。新增浏览器回归用例在该基线上因请求缺少固定视口参数失败。
- 同一项目和同一历史 Codex 回复在修复后点击 Preview HTML 即可打开。与原始 332 行、8411 字节内容逐字一致。未重新生成或修改 HTML。只读展开源码时，视口高度由 583 变为 397，收起后恢复。
- 实测 794 × 710 预览中 10vh 对应 71 像素，364 × 664 中 5vh 对应 33.1875 像素。确认归档后内容变短，面板高度维持 583。Tab、Shift+Tab、Esc、回车、剩余锁定项焦点、零选择禁用及状态文本均通过。
- 相对 a8476e026 执行 dev-verify plan 与 run，10 个确定性用例、Web 类型与单元通过。另跑 24 个 Python 预览与保护用例。生产构建与包体积检查通过。Podman Chromium 执行 main-agent-response 与 cloud-start 共 29 例通过。自动高度拦截和固定视口的 CSP、沙箱、引用策略、文件及大小限制保留。
- 本机报告 zaofu-preview-vh/index.html 内嵌 9 张实测截图和原版独立演示，已验证原图切换、归档和重置。未验证远程部署或其他浏览器引擎。
