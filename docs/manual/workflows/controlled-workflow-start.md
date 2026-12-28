# 审批一次工作流

[English](controlled-workflow-start.en.md) · [工作流](README.md) · [跟做快捷搜索](quick-search.md)

**确认需求、允许启动、批准合并是三个不同的决定。** 审阅时，先用任务编号找对方案，再看这次操作会改变什么。

## 在工作台审阅

1. 在 **Chat** 审阅当前 PRD，点 **Confirm & match**。记下任务编号。已有任务时，从 **Work items → Workflows** 找到相应的请求。
2. 选择项目提供的可用路线，点击 **Preview Workflow**。检查目标、输入、执行顺序、角色和验收条件。缺少路线时，先检查项目配置与必要输入。
3. 点击 **Prepare execution plan**。在 **Needs attention** 找到相同的任务，打开 **Execution plan**。核对 **Revision**、**Scope** 和 **Launch impact**。预览和生成方案都不会启动开发。
4. 范围有误时，点 **Ask Agent to revise**，明确要改的文件与需要补充的测试。新版本出现后重新检查。不要把访问令牌写进修订请求。

[![预览角色分工和验证步骤，点击看生成方案的过程](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

## 启动前读懂按钮

| 页面提示 | 授权的影响 |
| --- | --- |
| **Run parameters only** · **Approve and start** | 使用当前方案的参数发起运行。先看交付策略，部分路线会自动合并。 |
| **Approve config and start** | 还可能将 `zf.yaml` 提交到本地 Git。核对 **Raw YAML**、基线提交和目标分支。若页面提示配置已提交，先比较实际配置和请求状态。 |
| **Merge requires separate approval after startup** | 验证通过后，合并仍需单独审批。 |
| **Report only** | 保留报告和候选版本，不合并到目标分支。 |

只有有权启动的操作者才能批准当前版本。内核检查任务、路线、参数和方案的绑定。运行期间需要变更范围或步骤时，通过新的规划或方案重新审阅。自定义流程只能组合已注册的操作。

## 怎样知道真的开始了

在 **Activity** 里查找同一任务的运行编号和首次尝试。若 [Traces](../06-web-observability-e2e.md) 里只有 `workflow.request.proposed`，说明已生成提案。`workflow.invoke.requested` 表示已请求执行。还要查看实际调度和验证记录。

若页面报告启动失败，先解决诊断中列出的环境问题。出现 **Retry original request** 时可用它重试已审批的请求。已有运行记录时先检查进度，避免重复发起。

## 验收通过后批准本地合并

以轻量 PRD 和 Issue 为例。交付方式为 `ship_candidate` 且下面两个开关都关闭时，先等 **Verify** 和 **Judge** 通过，再从收件箱或工作流打开合并审批。

- `runtime.git.auto_ship_on_judge_passed`
- `runtime.git.auto_ship_on_candidate_complete`

核对本地目标分支、候选提交和测试结果。在 **Approval evidence** 记录批准依据，勾选确认后点 **Approve local merge**。候选或审批记录变化后，请重新打开待办。尚未决定时，可以保留待审批状态。

启用任一自动交付开关时，检查预览中的自动合并提示。`report_only` 不执行合并。标为 `post_delivery` 的检查要在交付后完成。需要签认时，逐项核验后再点 **Confirm delivery**。

[核对已合入的版本](../getting-started/first-verified-delivery.md) · [项目接入](../20-project-bootstrap-workflow-ignition.md) · [任务图与调度](../13-plan-task-map-orchestrator-dispatch.md)
