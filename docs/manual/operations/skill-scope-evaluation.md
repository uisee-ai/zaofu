# 核对开发与外部项目的 Skill

[返回手册](../00-index.md) · [发布清单](../../../skills/publication.json) · [设计与验收](../../spec/approved/skill-scope-evaluation.md)

## 先区分使用者

造父自身的评审、验证、Git 和任务生命周期约定从开发镜像发现。默认方法 8 项，另 8 项显式调用。
交付项目的角色和 Channel 从实际配置解析包及其依赖。固定研究的 risk_critic 判断目标项目的风险和反证，
plan-critic 才审查任务图、交付责任与计划裁决。外部项目不需要复制控制器的代码布局和运维流程。
内核仍然校验授权、来源、版本与证据。用户为项目配置的方法由其配置决定。

主对话中需要明确带入文档方法时，把 `$zf-document-reading` 作为首个独立词或末尾选择器。
句中提及和引号内的名称只保留按需定位提示。末尾选择器有歧义时，用反引号引用该名称。
绑定来源、计划上下文或角色声明仍会携带完整方法。没有因此授予新权限。

## 先做离线验证

在含开发依赖的检出根目录运行。用批次起点的提交或独立完整检出作为基线，输出目录必须尚不存在。

```bash
.venv/bin/python scripts/eval-skill-inventory.py --config zf.yaml --json
.venv/bin/python scripts/eval-skill-inventory.py --config zf-prd-v5.yaml --json
.venv/bin/python scripts/eval-developer-skills.py selection
.venv/bin/python scripts/eval-developer-skills.py behavior
.venv/bin/python scripts/eval-skill-content.py --prepare-only \
  --original-root "$BASE_CHECKOUT" --candidate-root "$PWD" --output "$FRESH_OUTPUT"
```

目录检查会验证内置配置的实际安装包和外部空项目中的 Channel 模板。查看 `hygiene_issues`、`tier3_footprint.issues` 和 `delivery_scope.issues`。
检查范围是已识别的本地资源路径和已知退役名，不能代替全部语义审查。
字词重叠仅作提示。只有传入由项目上下文解析的 `--state-dir` 才统计本机观察，缺少观察记为未知。

安装 `skillevaluator`、Codex 和 Claude Code 后可选跑 `scripts/eval-skill-compatibility.py`。
默认检查 PRD v5 的规划、验证和使用 `--changed-skill` 指定方法的角色。未绑定的方法按单包检查。
静态预测单列，不能证明实际读取。

开发题用 `--minimal` 生成只留名称或最小合同的对照，`--answers` 对独立返回的答案判分。
选择题包括外部项目同词反例，单列误触、漏触和方法选错。行为题只给默认开发方法。
交付题 v2 按两个检出的 PRD v5 分别物化，加入不带可选方法的空包对照。三组都受同一只读约束。
`templates.json` 记录安装文件摘要和读法，`prompts.json` 是双语输入。题目答案在被测项目外的 `suite.json`。
当前公开题覆盖 7 个角色位置、21 个场景，两种语言共 126 个输入。准备不调用模型，不计作通过。
新题是开发与回归样本。发布前另留未见任务，按任务计算差异，避免重复计算双语样本。

## 解读真实试验

真实运行仅限获准的隔离 Codex 评估。在相同参数上去掉 `--prepare-only`，显式指定
`--model`、`--reasoning-effort` 和足以覆盖全部试验的 `--max-provider-calls`，并使用新的输出目录。
本机须有匹配的 CLI、授权、Docker 镜像和可执行环境。其他提供方不能以 Codex 结果代替。
工具记录请求的模型与档位。真实模型身份、费用与不可见缓存需要提供方回执，不从入口字节估算。

用 `scripts/eval-skill-content.py --replay --output "$RUN"` 重核已执行的试验。
默认按归档版本选择 v1 或 v2 原题，使用自定义题包时提供相同的 `--suite`。保留 v1 旧题和回放约定。
`replay.json` 将决策、读取和总断言分开。读取只证明工具返回过目标文件头。
`paired` 分别对照原版与空包，列出补救、回退、双方正确、双方错误和未完成的题目。
读取证据缺失不能计入整体通过。超时和无用量的运行单列，档案缺失或被修改则拒绝回放。
不得仅凭公开题、短输入或重复验证减少就自动推广，也不能从这些结果推断完整交付成功率。
