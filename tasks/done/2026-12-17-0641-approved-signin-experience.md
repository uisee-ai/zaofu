> 状态: done

# 本机账号登录视觉优化
- 统一造父登录视觉 -> verify: check 复用驰马品牌，桌面、窄屏与暗色界面可用，本机用户名密码入口和初始化保留。
- 回归本机登录 -> verify: check 装饰图可加载，其他私有资源仍受保护，密码显隐、错误登录和正确登录通过。

> 实现 commit: 74079e8b feat: refresh local sign-in and add accessible password visibility controls

- 基线 dbc2ab66。桌面和窄屏明暗截图、Docker Chromium 双浏览器 standalone-login 用例通过，涵盖显隐、密码错误、重试、首次 Codex 选择、修改密码与登出。
- dev-verify 确定性测试首次 2,421 项通过，7 项跳过，新增图像路径 POST 用例失败。将插画移出账号操作的 URL 前缀，保持 GET 和 HEAD 的精确路径，复跑 CLI 访问控制及图标测试 18 项均通过。未重跑全部确定性测试。继续运行类型、Web 单元、预合并检查（54 通过，1 跳过）及流程冒烟（10 通过），均通过。
- 构建和包体积检查、两项指令检查通过。重新构建 wheel 并逐字节核对 HTML、插画、图标及登录中间件。图文证据见 zaofu-signin-20261217.html。未推送、合并或更新现有安装。
