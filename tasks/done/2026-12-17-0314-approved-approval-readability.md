> 状态: done

# 主助手文件写入审批可读性
- 回放 gm08 第 26、27 步 -> verify: 首屏说明操作、路径、范围和后果，代码及技术信息按需查看。
- 新建、覆盖、拒绝和提交反馈 -> verify: 保留请求绑定、单次授权和拒绝说明，预览不执行内容。
- 实测桌面和窄屏 -> verify: 主要操作可见，现有其他工具和团队审批仍可用。

> 实现 commit: 4ba54495 fix: explain one-time project writes before main agent approval

- 本地实例 -> verify: 通过 zf init 建立隔离项目，使用生产前端、临时认证、实际审批路由和 ProjectTools。重放 gm08 两份文件提案，2 次单次批准和 1 次带意见拒绝均返回 HTTP 200。网页、测试文件落盘哈希分别与原提案匹配，拒绝覆盖后网页哈希不变，临时项目已清理。
- 浏览器 -> verify: Docker Chromium 下 main-agent-write、main-agent-team、main-agent-recovery 共 13 项通过。另用 agent-browser 和 Playwright 做 3 组截图回放及 1 次本地实例验证。审批只展示已识别的单文件写入，其他请求沿用原卡片。
- 相关检查 -> verify: dev-verify.py plan/run --base 3eee2f6f 通过（10 项 Python 指令合同、Web 类型与单测），受管文件及供应商审批 48 项测试通过。生产构建、包体积、翻译、字号、zf validate --instructions、zf update agents-md --check 通过。
- 报告 -> verify: zaofu-gm08-approval-20261217.html 内嵌 13 张截图。桌面、390 像素窄屏均无横向溢出，取回文件与本地逐字节一致。
- 范围限定于 ZaoFu 前端，未重新调用模型、重跑注册或部署 K3s。覆盖对比突出首末变更之间的范围，不生成内容安全评估。
