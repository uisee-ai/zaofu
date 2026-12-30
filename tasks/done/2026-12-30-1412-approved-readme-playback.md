# 修复双语首页演示预览

> 状态: done

在 1225 分支修复 GitHub README 的视频预览并推送。复用已确认的 84 秒影片，保留本地报告。

- 确认远端素材 -> verify: 分支包含选定的原片，区分文件详情页、下载响应与预览。
- 更新双语入口 -> verify: 首页可直接查看由原片截取的动态预览，提供完整视频入口和独立下载链接。
- 回归与推送 -> verify: 验证预览解码、两份 README、公开导出、唯一 MP4 和 reports 忽略状态，推送前复核远端基线。

> 实现 commit: beca9e28 docs: make the ZaoFu demo playable from both READMEs

## 复核

- 基线为 dev_nightly_1225 的 af17b72a。已将实现推送到同一远端分支并核对提交。GitHub 的中英文 README 在无痕 WebKit 中均加载了 704 × 396 动图，标题与动图都指向同一播放页，各保留一个原片下载入口。
- 动图取自原片，71 帧、约 8.88 秒。完整播放链接使用第三方 HTML Preview 展示仓库内的 watch.html。WebKit 线上实测从本仓库读取原片，起播后跳转至 58.5 秒并继续播放，读到总时长 84 秒、分辨率 1920 × 1080。
- 原片未变。公开导出中唯一的 MP4 与仓库原片逐字节一致，双语 README、动图、封面与播放器也一致。根目录与嵌套 reports 均命中忽略规则，仓库跟踪列表和公开导出均无报告。
- dev-verify.py plan 和 run 覆盖本批次，25 项通过。manual-docs.py check、手册测试 15 项及公开导出测试 1 项通过。macOS 导出检查临时兼容 realpath -m。未执行全套测试、真实模型调用及其他浏览器测试。
