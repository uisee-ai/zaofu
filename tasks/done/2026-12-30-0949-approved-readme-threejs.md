# 双语首页共用一段造父交互仿真演示

> 状态: done

获准更新中英文 README，仅收录选定的 84 秒普通话 1080p 演示。同步 1225 并保持 reports 仅在本地。

- 更新视频与文字 -> verify: 两份首页的文字入口、预览图指向同一个 MP4，展示实际生成的 Three.js 网页和两次制动对照。
- 核对发布范围 -> verify: 仅一段视频，文件与选定版本逐字节相同，原始 4K、其他视频和本地报告均未加入新版本。
- 复核文档和忽略规则 -> verify: 手册链接及仓库聚焦验证通过，根目录和嵌套 reports 命中忽略规则，保留 1225 原有本地报告。

> 实现 commit: 76afde26 docs: share the ZaoFu Three.js braking demo across both READMEs

## 复核

- 在独立工作树同步到 origin/dev_nightly_1225 的 3b9a0729，保留本地已有的报告清理与 README 修改。以合并后的 ae7eab2b 为本次变更基线。
- 两份首页的导航和预览图指向同一个 assets/readme/zaofu-threejs.mp4。预览图取自第 59.625 秒。两段 42 秒旧视频及旧封面从当前树移出，历史提交保留。
- 公开导出脚本生成的本地快照只含一段视频，共 19,457,256 字节。与选定的 1080p 讲解版逐字节比对通过，H.264 与 AAC 完整解码，时长 84 秒，中文字幕轨存在。未推送或发布。
- 根目录和嵌套 reports 均命中 .gitignore，提交树和导出快照都不含报告，1225 原有 55 份报告在本地校验通过。
- dev-verify.py plan 与 run 针对实现差异执行，24 项通过。manual-docs.py check 及手册测试 14 项通过。公开导出聚焦测试 1 项通过，macOS 验证时仅为 realpath -m 使用临时兼容命令。git diff --check 通过。未改动产品运行逻辑，未执行全套测试、真实模型或浏览器测试。
