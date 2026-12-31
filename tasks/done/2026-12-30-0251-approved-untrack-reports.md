# 仅在本地保留生成报告

> 状态: done

用户要求在最新的 dev_nightly_1225 中忽略 reports 目录，移除分支中已跟踪的报告。保留本地报告、历史提交和其他工作树。README 和影片只出方案，均不包含在本次提交。

- 核对远端和分支基线 -> verify: 本地与远端一致，工作树干净，列出已跟踪报告并记录校验值。
- 检查忽略范围，移除 Git 跟踪 -> verify: 根目录和子目录的新增报告均匹配忽略规则，索引不含 reports 下的文件。
- 复核提交范围和本地文件 -> verify: 55 项历史报告逐份校验通过，改动仅限报告索引、忽略规则和本任务。

> 实现 commit: d2570efb chore: keep generated reports out of version control

## 验收结果

- 同步基线为 ce32457e。已有 reports/ 规则，现统一与构建产物归类。根目录及嵌套目录的 git check-ignore 均匹配。
- 提交树和索引的 reports/ 路径均为零。55 个原跟踪文件的本地 SHA-256 逐一核对一致。历史任务仍保留原链接，新检出需要在清理前的历史版本读取这些报告，可用 git show ce32457e:reports/文件路径。
- 原工作树已有运行账本，按验证脚本提示另用隔离检出，对照相同 Git 树执行 dev-verify.py plan 与 run --base HEAD，10 项通过。另执行 test_manual_docs.py、test_main_agent_skill_delivery.py、test_task_doc.py，64 项通过。未调用真实 Provider、浏览器或渲染器。
