# Open Run 白屏修复与复验

> 状态: active

限定独立验收分支。第二次标准工作流的运行详情在收到轻量快照时白屏，当前任务验证该入口并恢复可读状态。

- step -> verify: 新旧运行分别从工作流的 Run Controls 进入 Open Run，记录浏览器错误和截图。
- step -> verify: 用容器内 Playwright 复现空对象快照，区分未加载、已确认无运行和可读详情。
- step -> verify: 重新构建后用同一真实项目复测，不改动执行状态或事件。
