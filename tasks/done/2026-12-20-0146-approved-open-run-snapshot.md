# Open Run 白屏修复与复验

> 状态: done

限定独立验收分支。第二次标准工作流的运行详情在收到轻量快照时白屏，当前任务验证该入口并恢复可读状态。

- step -> verify: 新旧运行分别从工作流的 Run Controls 进入 Open Run，记录浏览器错误和截图。
- step -> verify: 用容器内 Playwright 复现空对象快照，区分未加载、已确认无运行和可读详情。
- step -> verify: 重新构建后用同一真实项目复测，不改动执行状态或事件。

> 实现 commit: 094bfff7 fix: keep Open Run visible while the full snapshot loads

- 核对生产构建堆栈，空对象无法读取 no_progress.items。未修复时用 Agent Browser 在两个运行重现白屏，容器回归出现一次预期失败。
- Docker 内 Chromium 149.0.7827.55、Playwright 1.59.1，轻量和确认无记录两种快照用例均通过。验证目录 1217-prd52-20261219T171242Z/resumed 保存 before-ui 和 after-ui 的日志与 trace。
- 此批 dev-verify 以 e95aede1 为起点，自动层通过。npm run build 通过。真实隔离 Dashboard 重新进入同一运行 480ff23f97f0839a，显示运行详情，浏览器没有新异常。未修改运行控制和判定逻辑。
