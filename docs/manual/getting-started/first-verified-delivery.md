# 审核 PRD 与执行轻量工作流

[English](first-verified-delivery.en.md) · [先接入项目](../01-quickstart.md) · [工作项与 Loop](../06-web-observability-e2e.md)

下面用单词计数器演示从需求到执行方案的全过程。你可以直接粘贴 Markdown，先走到 **Awaiting approval**，无需等待模型生成需求。示例保留了一个需要修改的范围问题。**请停在审批前**，先核对自己项目的实际路径。 准备在全新项目中实际执行时，可直接看[轻量 PRD 示例](#6-另跑一个轻量-prd)。

## 1. 发布一个版本

在项目的 **Chat** 中新建对话。点击右上角 **More chat actions** 的省略号，选择 **View requirements**。在右侧的 **PRD** 页点击 **Publish**。标题可以留空，由一级标题推断。把下面的内容粘到 **PRD Markdown**，点 **Publish revision**。

```markdown
# Word counter

## Goal
Count words on standard input using Python 3. Print one integer and a newline.

## Acceptance criteria
- AC-1. Empty input prints 0.
- AC-2. Two words separated by repeated spaces print 2.

## Scope
Use src/counter.py and tests/test_counter.py. No new dependencies.

## Verification
python3 -m unittest discover -s tests
```

[![PRD 发布表单中的可选路径和 Markdown 正文](../assets/tour/prd-publish.png)](../assets/tour/prd.mp4)

如果仓库已有 `docs/prd/*.md`，可在文件列表中选 **Preview and pin**。发布后应能看到带版本号的草稿。关闭页面后找不到草稿时，打开 **Conversations** 选回发布时的对话。不同会话各自保留需求记录。

## 2. 确认需求，核对生成的任务

从 **Reviews in this chat → Review requirements** 打开阅读器。用 **Full text** 或 **Source** 逐项检查输入、输出、验收条件与允许修改的路径。需要改动时选 **Request changes**。若审批按钮不可用，先刷新 **PRD**，重新审阅最新草稿。

[![PRD 阅读器中的版本、验收条件与 Confirm & match](../assets/tour/prd-review.png)](../assets/tour/match.mp4)

在这个测试项目中，点击 **Confirm & match** 后，卡片变成 **Approval recorded**，出现一个 `TASK-PRD-…` 编号和 **Workflow Route Match**。在 **Tasks** 的 **Todo** 列可以找到同名任务，点开能读到两条验收条件。此时还没有启动工作流。

[观看确认与匹配](../assets/tour/match.mp4) · [查看路线卡片](../assets/tour/match-matched.png) · [查看任务和交接单](../assets/tour/task.mp4)

## 3. 先预览，再生成方案

| 路线卡片 | 适用场景 |
| --- | --- |
| **Implement the approved requirements** | 目标和验收条件已明确。示例项目推荐 `delivery:prd:standard`。 |
| **Research first** | 要先调查现状和风险。先确认项目提供的研究路线和预期报告。 |
| **Hold for now** | 保留任务，稍后再选路线。 |

选择第一项，点击 **Preview Workflow**。按任务编号核对目标、范围、执行者、验收条件和复核者。展开 **Nodes, triggers and roles** 查看各阶段的关系。可选路线取决于当前项目的 `zf.yaml`。

[![路线预览中的 Scope、执行者和阶段列表](../assets/tour/workflow-preview.png)](../assets/tour/workflow.mp4)

**本例需要复核范围。** PRD 提到了 `src/counter.py` 和 `tests/test_counter.py`，预览中 **Scope** 却显示 `docs/prd/`。录屏继续点 **Prepare execution plan** 来查看差异，在 **Approve config and start** 前停止。遇到这种情况，请用 **Ask Agent to revise** 要求修正路径，核对新版本的任务范围及配置差异，确认两条验收条件仍然保留。

## 4. 离开对话后继续审阅

打开 **Work items → Workflows → Needs attention**，选择刚才的目标。应看到 **Awaiting approval**、**Not started** 和两条验收条件。检查 **Execution plan**、**Execution graph**、**Raw YAML** 及启动影响。若显示 **Commits zf.yaml to local Git**，启动会提交本地配置。先检查 `git status --short`，不要夹带无关变更。

[![工作流方案的阶段、启动影响和审批按钮](../assets/tour/work-items-proposal.png)](../assets/tour/work-items.mp4)

命令行也能核对路线和最近事件。在项目根目录运行，替换任务编号。

```bash
zf workflow routes --task TASK-ID
zf status
zf events --last 3
```

在 [Loop 和 Traces](../06-web-observability-e2e.md) 中，`workflow.request.proposed` 表示已有提案。此时没有工作者尝试是预期现象。

## 5. 获准执行后如何验收

以下步骤需要正确的范围、可用的模型账号、预算和执行授权。上面的方案录像停在审批前。下一节在另一个仓库用范围明确的需求启动执行。

1. 复核刚才的版本并完成项目要求的启动审批。观察 **Activity** 中的实际执行和 **Inbox** 中待处理的问题。若后续计划还有审批要求，请继续逐项核对。
2. 在 **Artifacts** 中找到产物与验证记录。核对实现和检查针对同一候选版本。若项目要求本地合并，再单独查看[合并审批](../workflows/controlled-workflow-start.md)。
3. 在要验收的版本执行以下命令。前两条应分别输出 `0` 和 `2`，测试应覆盖两种输入。发现失败时保留失败命令、实际输出和版本信息，转到[恢复指南](../operations/recover-long-running-run.md)。

```bash
python3 src/counter.py </dev/null
printf 'red  blue' | python3 src/counter.py
python3 -m unittest discover -s tests
```

## 6. 另跑一个轻量 PRD

这是独立的本机 Codex 示例。上面范围有误的方案继续保留在待审批状态。请先配置 Git 身份，登录 Codex CLI，并使用与工作台一致的工作区。下面的命令会新建仓库和初始提交。若目录已存在，请换一个新目录再继续。

```bash
mkdir -p "$HOME/zf-lab" &&
mkdir "$HOME/zf-lab/counter-proof" &&
cd "$HOME/zf-lab/counter-proof" &&
cat > counter.md <<'PRD'
# Count words on stdin

Count words in standard input. A word is a run of non-whitespace characters.
Write the count as a decimal integer on a line of its own. Do not print a prompt.

## Acceptance examples

| Input | Output |
|---|---|
| empty | 0 |
| `red  blue   green` | 3 |
| `sun\tmoon\nstar  sky` | 4 |

Use Python 3 and the standard library. The entry point will be `src/counter.py`.

## Scope and verification

Implement only src/counter.py and tests/test_counter.py. Use Python's str.split() with no arguments and unittest. Verify the three examples using subprocess. No dependencies, network, CLI options, or other changes. Use python3 -m unittest discover -s tests.
PRD
```

在新仓库中初始化单通道项目并预览路线。初始化请求可能显示为 **Draft**。请确认 Git 已跟踪 `counter.md`、工作树干净，且预览选中 `delivery:prd:light`。核对权限、两个允许修改的路径、验证命令和预算。

```bash
zf project init --name counter-proof --kind prd --tier light \
  --from counter.md --git-init --root "$PWD" --stack python \
  --backend codex --workspace-register
zf validate
git status --short
git ls-files -- counter.md
zf workflow run --kind prd --from counter.md \
  --scope=src/counter.py --scope=tests/test_counter.py \
  --verification 'python3 -m unittest discover -s tests' --format json
```

**执行会消耗模型额度并允许修改项目。** 仅在批准这个示例后，由操作者在私有终端设置环境变量 `ZF_WORKFLOW_ACTION_TOKEN`。下方的 `--authorization-token` 必须与它一致。其他本机进程可能看到展开后的参数，请勿将令牌提供给智能体或写入仓库及共享日志。查询进度时不要重复执行 `--apply`。

```bash
zf workflow run --kind prd --from counter.md \
  --scope=src/counter.py --scope=tests/test_counter.py \
  --verification 'python3 -m unittest discover -s tests' \
  --apply --authorization-ref operator:local-demo \
  --authorization-token "${ZF_WORKFLOW_ACTION_TOKEN:?}" --format json
zf goal show
zf kanban --all
```

记下 `request_id`，核对 `status`、`runtime_start` 和 [Loop 中的执行记录](../06-web-observability-e2e.md#跟踪运行中的-prd)。若新目录需要确认信任，可以用 `zf attach orchestrator` 查看助手原始提示。先核对仓库和钩子，再做决定。在 tmux 中先按 **Ctrl+B**，再按 **D** 脱离会话。

## 7. 核对交付版本

在录像里的 `counter-proof` 项目中，`TASK-COUNTER` 和 `PRD-COUNTER` 最终都到达 `done`。目标完成后，项目运行时仍可能处于活动状态。在项目目录中核对交付结果。

1. 打开 **Work items → Workflows → Completed**，对照 CLI 返回的请求编号，再打开 **Artifacts**，找到 **Shipped commit · main** 和 **Completion receipt**。
2. 打开同一次运行的 **Loop**。在 `PRD-COUNTER` 这一行依次点 **verify-lane-0** 和 **judge-prd**，核对来源事件 `verify.child.completed` 和 `judge.child.completed`。顶部显示 **Goal complete**。**Evidence** 里可以找到跟踪编号和事件编号。
3. 运行 `git rev-parse main`。此次隔离仓库的结果与 `ship.completed` 记录的最终提交一致，交付差异只有 `src/counter.py` 和 `tests/test_counter.py`。其他交付策略可能只生成报告，或还需审批。请先核对项目策略。

[![已完成 PRD 的 Artifacts 列出交付到 main 的提交与完成回执](../assets/tour/outcome-artifacts.png)](../assets/tour/outcome.mp4)

[观看交付核验](../assets/tour/outcome.mp4) · [查看 Loop 的最终评审](../assets/tour/outcome-final.png)

审阅两个文件后，在**交付版本的工作树**中运行以下命令。四次调用应依次输出 `0、3、4、0`，每个结果独占一行。最后一条在三个原始用例外增加了纯空白输入。

```bash
python3 -m unittest discover -s tests -v
python3 src/counter.py </dev/null
printf 'red  blue   green' | python3 src/counter.py
printf 'sun\tmoon\nstar  sky' | python3 src/counter.py
printf ' \t\n' | python3 src/counter.py
```

候选版本和交付后的分支都通过了三个单元测试和四项输出检查。可对照[另一次设置了时限的运行](../06-web-observability-e2e.md#跟踪运行中的-prd)，查看任务通过但父级未完成的情况。
