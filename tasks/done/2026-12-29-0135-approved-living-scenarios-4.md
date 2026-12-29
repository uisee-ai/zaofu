# living-scenarios 4.0 从图片和地图到可复验的驾驶仿真

> 状态: done
> 实现 commit: 59725f11 feat: ground living scenarios in photos and maps with replayable fleet comparisons

用户批准继续打磨 Skill，范围为 P0–P2。保留 3.0 的摄影指南、离线样例和非驾驶用途。没有新提供的现场数据，采用合成机场与可替换输入。场景采用通用名称「示例机场」，航站楼标为 AIRPORT · T2。明确几何、传感器、语言解析与运营估算的适用边界。

- P0 照片地面标定与路线建图 -> verify: 基准与保留点误差、输入拒绝、GeoJSON 和 GPX 米制转换、断路与替代路线。
- P1 现实与感知切换 -> verify: 同一时刻、同一相机、同一几何体，核对遮挡、切换及回退。
- P2 语言干预与可逆对照 -> verify: 中英文指令、时序、安全失败、基线差异、可导入导出和可重放性。
- 验证与交付 -> verify: Node 检查、Skill 目录及 Main Agent 读取回归、内置浏览器操作，归档证据并提交状态。
## 验证与结论

- 基线为本批次起点 `4ff51a25`。在同起点的隔离检出用逐文件比对确认 14 个路径一致。执行 `python scripts/dev-verify.py run --base 4ff51a25 --tests tests/test_main_agent_skill_delivery.py --keep-going`，103 通过、2 跳过（缺外部 Skill 样本及设计文档）。补充 Main Agent、来源和发布测试 64 通过、1 跳过，测试集有交集。Skill 元数据无警告，目录 57 项、0 问题，既有按需发布范围不变。
- 运行 `node scripts/check-apron.mjs` 校验 117 个合成投影点、独立控制点、道路输入、4 个种子、逐帧重放、双语事件、冲突拒绝、不可达、恢复与晚封路。种子 6307 下第 45 秒，基线、仅封路、封路加雨分别到达 5、4、1 辆。原有 `scripts/check.mjs`、`scripts/replay.mjs references/bridge.json` 和时序稳定性 10 项检查均通过。
- macOS 内置浏览器回环验收。用旧版 AERIS 合成桥面文件实际导入、四角加途经点标定、回投、导出及重导。另测 GPX 与 GeoJSON、封路绕行、俯视及跟车。18 秒固定视角从 0 到 100% 逐 25% 切换并归零。验证同秒编辑重绘，两次撤销后采样区域 JPEG 一致。倒回 12、6、5.95 秒核对雨、封路、直接路线。1280 与 390 像素宽度确认通用场景名和布局。
- 本地证据在 `reports/living-scenarios-4/20261229/`，含离线 AERIS.html、report.html、10 张浏览器截图、配方、日志、回执与 SHA256SUMS。重新打包 HTML 字节一致，报告链接和 ZIP 校验通过。生成物未纳入源码。
- 限制为单平面近似、照片与地图独立导入、可见表面感知示意和受限语法。未测现场精度、车辆动力学、物理雷达或真实在线模型。可选的外部兼容性检查未运行。
