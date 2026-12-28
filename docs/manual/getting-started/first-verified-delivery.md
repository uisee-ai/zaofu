# 核对一次真实交付

[English](first-verified-delivery.en.md) · [手册](../00-index.md) · [交付实录](../assets/tour/outcome.mp4)

工作项里有一条任务通过，代码是否已经合入？这篇指南用两次独立的单词计数器运行解释如何判断。要从一份新需求开始，请先看[快捷搜索演示](../workflows/quick-search.md)。

## 验收前先找对版本

录像中的 `counter-proof` 是一个独立示例仓库。Codex 按轻量 PRD 流程完成了 Python 单词计数器。允许修改的文件只有 `src/counter.py` 和 `tests/test_counter.py`。验收标准是按空白分隔单词，每次输出一个整数。

| 输入 | 预期输出 | 用来检查 |
| --- | ---: | --- |
| 空输入 | 0 | 空内容不会算成一个词 |
| `red  blue   green` | 3 | 连续空格只分隔单词 |
| `sun\tmoon\nstar  sky` | 4 | 制表符、换行和空格都生效 |
| 只有空格和制表符 | 0 | 没有单词时结果仍然为零 |

表中的 `\t` 和 `\n` 代表实际的制表符与换行。前三例有自动化测试，第四例是额外的输入输出检查。

## 看懂执行中的任务

在 **Work items → Workflows** 里按状态筛选。打开目标，在 **Activity** 看实际尝试。记下项目、任务编号和运行编号，用它们在 **Loop** 里找到同一条时间线。

[![单个任务的实现与验证尝试，父级需求单独占一行](../assets/tour/verified-verification.png)](../assets/tour/verified.mp4)

另一个项目 `counter-lab` 中，子任务通过后，父级的候选版本验证因 720 秒时限中断。此时只能确认子任务通过。可以打开[运行记录](../06-web-observability-e2e.md#跟踪运行中的-prd)，查清超时发生的位置。

## 核对交付版本

1. 切到 `counter-proof`，打开 **Work items → Workflows → Completed**，选择已完成的计数器需求。复查自己的项目时，换成相应的名称与编号。
2. 打开 **Artifacts**，核对 **Shipped commit · main** 的提交与 **Completion receipt**。需要人工批准合并的项目先看[交付策略](../workflows/controlled-workflow-start.md)。
3. 点击 **View loop timeline**。在 `PRD-COUNTER` 一行打开 `verify-lane-0` 和 `judge-prd`，检查验证和最终评审的来源事件。父级状态为 **Goal complete**。
4. 对比目标分支与交付记录。录像中的目标分支指向记录中的最终提交。只改动了约定的两个文件，候选与交付版本均通过三个单元测试和四项输出检查。

[![产物页列出 main 的合入提交和完成凭据](../assets/tour/outcome-artifacts.png)](../assets/tour/outcome.mp4)

[查看最终评审](../assets/tour/outcome-final.png) · [执行中实录](../assets/tour/running.mp4) · [验收实录](../assets/tour/outcome.mp4)
