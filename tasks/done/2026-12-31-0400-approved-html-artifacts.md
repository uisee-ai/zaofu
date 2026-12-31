# Main Agent HTML Preview

> 状态: done
> 实现 commit: 3dcbd0755 feat: preview HTML replies with isolated comparisons and scoped feedback

- P0 紧凑交付卡片，独立预览和源码，简化工具栏及宽屏分栏 -> verify: 原始 HTML 字节一致，保留固定视口、安全校验与脚本隔离。
- P1 设备宽度、放大、高亮、复制和下载 -> verify: Papertrail 的勾选、弹窗、Esc、归档与键盘焦点，原文不混入沙箱前缀。
- P2 历史和对比，向主对话提交反馈 -> verify: 明确版本，不跨项目、分支和线程，保留未发草稿并由用户决定是否发送。
- 本机浏览器复核 -> verify: 以既有 Papertrail 样例验证真实交互，输出带截图的 HTML 报告。

## 验证记录

- 基线 `b624805e`。本机生产构建和体积检查通过，dev-verify 的 Python 契约 10 项、类型和 Web 单测通过。字体与翻译检查通过。仓库门禁 94 项通过、1 项因公开版未含 docs/design 跳过。预览专项 pytest 5 项通过。
- 容器 Chromium 先发现两处 Source 与 Copy source 测试定位冲突。改用精确名称，加入跨工作树迟到响应、草稿隔离及窄屏引用回归。最终四组接口夹具 36 项通过，覆盖文件版本、Markdown、手机宽度、无效响应、复制、下载与回退。
- 本机内置浏览器打开 Papertrail 原始回复，复制和下载 `archive-preview.html`。332 行、8,411 字节，下载与留存样例逐字节相同，SHA-256 `b687b7f593065842901a94beef6dfca75df1d8b4690fc5834265947c26228329`。测试项目 Git 工作区干净。
- 实测 504、844、390 像素宽度，键盘焦点循环、Esc、零选择、锁定、归档跳过与焦点恢复。服务拒绝 2,115,426 字节样例，无残留 iframe。18 段校对保留草稿，未生成 v3，恢复后两侧可独立操作。
- 真实 Codex 两次收到手动发送的预览引用，均复述正确版本、标题与色值。引用可移除，原草稿保留。版本仅保留在当前页面的对话和工作树中，未写回项目。没有测试其他模型、实体手机或其他浏览器引擎。
- 本机报告 `zaofu-artifacts/index.html` 内嵌 20 张原图，已复核筛选、放大、翻页、Esc 和图片一致性。本机模拟已结束，报告独立可读。
