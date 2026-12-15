# 更换概览导航图标
> 状态: done

- 将「概览」从小房子换为四格看板 -> verify: check 中英文、展开、折叠及移动端均显示 LayoutDashboard，图标仍为 16px，线宽 1.8，沿用原有选中配色。
- 切换概览并刷新 -> verify: check 菜单顺序、可访问名称、导航高亮及执行监控页签保持正常。

> 实现 commit: 8e9d07aa style: use the dashboard icon for overview navigation

## 验证记录

- 以本批次起点 `40665372` 为基线。聚焦验证通过，包含 10 项指令契约测试、Web 类型检查和单元测试。生产构建、包体预算和字号检查通过。合并前门禁通过，54 项通过、1 项跳过。
- Docker Playwright 使用 Chromium 149 和模拟 API，侧栏与统一概览 9 项通过。核对中英文截图，选中图标与原有高亮一致。折叠侧栏和移动抽屉均保持 16px、线宽 1.8。
- 翻译检查报告 MainBotPage.tsx 中 3 条分叉提示缺少翻译。通过 git archive 在基线上复核，报错完全一致，本次未改这些文案。
- 本地证据见 `reports/overview-icon-20261214T102615Z/`。
