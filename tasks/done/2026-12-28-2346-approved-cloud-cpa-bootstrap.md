> 状态: done

# 云端实例从个人登录切换到 CPA

- 用旧个人登录的安装目录启动已批准的 CPA 配置 -> verify: check 新机器在线验证、授权与两处绑定保持一致、历史身份保留。
- 篡改绑定或拒绝迁移、写入中断后重试 -> verify: check 拒绝未授权替换、正常修复可重入。
- AI 站点经所有者停机和审批启动 -> verify: check 原工作卷、工作台和 Main Agent 的托管登录。

> 实现 commit: ede7518f fix: migrate a fenced cloud installation to approved direct CPA during bootstrap

## 复核记录

- 以 4ff51a25 为共同基线，聚焦运行启动绑定、CPA 客户端、模型目录、项目准入、受管执行及看板目录测试，76 项通过。覆盖迁移授权、旧身份校验和写入中断后的重试。预合并检查 89 项通过、1 项跳过。
- AI 站点已通过管理员审批和所有者启停，在原个人工作卷上完成托管 CPA 的安装身份迁移。后续再次升级镜像后，原数据卷 UID 保持一致，工作台 Main Agent 显示 Codex 已配置。复核见同目录的 2026-12-29-0315-approved-cpa-effort.md。
