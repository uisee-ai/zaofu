# Swarm 与频道话题的连续协作

> 状态: done

[批准范围](../../docs/spec/approved/swarm-channel.md) · 本地 HTML 规格与实测回执保存在 reports/swarm-channel-20261217/。

- 在父聊天派工 -> verify: 未绑定时仍能独立完成，关联新建或已有频道不会再派工。
- 映射明确选择的成员并重开 -> verify: 项目、话题、成员和轮次可追溯，原聊天正文和审批载荷不出现在频道投影。
- 在频道 Swarm 面板定向追问 -> verify: 只新增所选成员的回合，可接续前次结论，默认只读，显式执行保留独立工作树与人工审批。
- 从频道回到父聊天 -> verify: 能定位对应回合、交付和原审批卡。
- 归档并重试旧请求 -> verify: 保留历史，拒绝新派工、错绑、过期轮次和不适用的成员，同一请求只启动一次。
- 本机 zao-test 用 Codex 实测 -> verify: 保存浏览器截图、服务端回执和离线仓库核对，更新 HTML 与归档状态。

> 实现 commit: 3b27f3b7 feat: continue selected Agent team members in a Channel topic

## 验收结果

- 本机以 zao-test 的 integration/offline-v0.2 为起点。Playwright 操作真实 Dashboard，接入 Codex，2 名成员共 8 轮。服务重启后两次追问 QA 均返回 Q7-柏舟。重复请求只返回原 turn，跨话题与归档后的新请求均返回 409。
- 父聊天原卡单次批准后仅 model.mjs 变化，原 4 项与额外 7 个检查均通过，Walkthrough v2 已验收。已批准的成员切回只读后能回答新增参数，净改动为 0。首次拒绝用例因模型给出的上下文不匹配未产生审批；重新申请新文件后生成独立审批，原卡拒绝，文件不存在，已批准补丁不变。
- 主话题归档后不可再发，保留原轮次。已有 v0.3 话题映射两支不同团队，刷新保持选择。普通讨论未触发额外 Swarm 回合。390 × 844 视口实测命中发送按钮。
- 以本批开发前的 fbbfb30a 为基线，dev-verify 通过，Python 164 项，前端类型和单元测试通过。Team 聚焦复跑 21 项通过，构建通过，额外门禁 54 通过、1 跳过。浏览器夹具 65 项中 59 项通过；计划入口 4 项、PRD 处理 2 项在基线同样失败，断言一致，保留为已有问题。
- 本地归档 reports/swarm-channel-20261217/index.html，含 32 张截图，回执见 proof/receipts.json，已核对校验和。测试工作树、临时配置与服务已清理，GitLab 离线。未覆盖全仓、其他模型、远程多账号或跨项目模板。
