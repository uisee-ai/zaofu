# 统一 yoke 技能目录并验证真实 PRD

> 状态: done
>
> 实现 commit: a481a033 feat: unify workflow skill sources and portable installs under yoke
>
> 80946b34 fix: clarify admissible verification evidence when tool hooks are empty
>
> 9d034ba5 fix: resolve historical skill evaluations and current fixtures from their source catalogs
>
> 631e17d9 fix: bind terminal dossier task maps to the admitted plan snapshot

[批准范围](../../docs/spec/approved/yoke-skill-source.md) · [分发与评测指南](../../docs/manual/operations/skill-scope-evaluation.md)

- [x] 统一源码 -> verify: 56 个包集中在 `yoke/`，旧根目录仅 53 个相对链接。迁移时 127 个包内文件及发布清单与原 SHA-256 一致，另改索引。Verify 角色卡和参考说明在后续提交单改。
- [x] 分类兼容 -> verify: 开发镜像各保留 12 个可自动发现和 4 个仅显式调用的方法。保留原有本地覆盖和历史逻辑引用。三代规格评测基线均可重建，开发技能的附件可在隔离目录复现。
- [x] 安装与投递 -> verify: 7 份配置与共享 profile 已改用 yoke。完全不带旧目录的快照可以安装全部 6 个控制器，42 项定向测试通过。PRD、Issue、Lite 5.2 分别安装 8、4、4 项，其中分别有 5、3、3 项在至少一个角色必读。默认完整 PRD 版本仍为 5.1。没有自动迁移已有项目。
- [x] 真实运行 -> verify: 两轮真实 Codex 使用相同需求、安装 YAML 和独立验收脚本。两轮各拆成两个串行任务，每轮两次交接均校验摘要。第二轮实测分发 5 个不同方法。下游基线与已集成上游版本一致。
- [x] 收尾 -> verify: 独立检出复测、事件回放、模拟端到端、相关自动档和前哨检查均完成。临时运行环境已关闭并清理。未推送。

## 现场与修复

首轮 `wfint-prd-20261219100733252144` 在候选验收阶段一路通过、一路因缺少工具原始输出而弃权。两次分诊后转人工诊断，未发布到样例主分支。修正指引仅说明当前合同允许的记录方式，保留原始证据和授权要求。原始中英对照两版均为 24/28，澄清可写权限后两版均为 32/32，不能主张模型准确率提高。

复测 `wfint-prd-20261219103726725177` 在 25 分 02 秒完成，两个任务分别核验，候选两路验证通过。独立复查无 P0/P1 缺口，Judge 关闭 4 项必需声明。交付事件 `evt-3ab1f70df4e9`、结算 `evt-0d896d354b09`、目标完成 `evt-789a99b23943` 相互对应。示例提交 `e254ec6` 与其样例主分支交付提交 `0e4b9fb` 文件树相同，仅四个约定文件。候选和交付均通过 7 项项目测试和 17 项独立检查。

交付后档案因项目相对任务图引用报错。按运行、代际、最新内核准入与摘要绑定不可变计划包后，同一终态的 1,095 条事件前缀只读回放从 unknown 变为 ready，未改写历史。隔离的实际档案服务重试成功，再次执行跳过。未再启动第三轮真实 PRD。

## 验证边界

以 `71b1fe21` 为迁移基线，目录与指引自动档 4,289 通过、10 跳过，Web 类型与单元检查通过。前哨 55 通过、1 跳过，流程冒烟 10 通过，tmux 模拟 5 通过。评测夹具聚焦 106 通过。档案修复聚焦 245 通过，另跑 4 项模拟端到端通过。不同层有重叠。66 条跨客户端装载预测为静态检查，未跑 Claude、Issue、Lite 真实模型交付、浏览器或全量发布测试。

两轮分别记录 531,707 与 549,863 个未缓存输入 token，输出 54,873 与 57,011。两轮实际终点不同，未建立节省用量或因果提升的证据。本地日志与核验结果见 `reports/yoke-migration-20261219/README.md`，该目录不纳入版本控制。
