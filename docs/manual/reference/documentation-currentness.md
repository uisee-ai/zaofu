# 维护与发布检查

[English](documentation-currentness.en.md) · [参考资料](README.md)

先确认实际入口、用户能看到的结果和失败后的恢复方法。用中英文分别写清操作，在各自的手册首页或已收录的专题页添加入口。

## 更新功能清单

在 [capability-coverage.yaml](capability-coverage.yaml) 维护功能标识、状态、双语文档、代码和测试路径，以及启用、核验、回退和权限边界。只有具备真实调用入口和回归证据的功能才能标为 `implemented`。再从仓库根目录运行下面的维护脚本。

```bash
uv run python scripts/manual-docs.py generate
uv run python scripts/manual-docs.py check
```

生成器只更新中英文功能覆盖清单。检查会比对生成结果、核实清单路径和手册导航，检查本地链接、架构说明、已有命令示例的参数及[执行测试矩阵](command-validation-matrix.yaml)。这些静态检查不会发起模型调用或执行外部操作。

## 发布一个功能

用[发布模板](release-capability-template.md)记录实际操作和检验方法，按发布的功能指定 `--surface`，多个功能可以重复指定。示例验证模板本身，正式发布时改用真实发布说明。运行时和浏览器行为还需要单独验证。

```bash
uv run python scripts/manual-docs.py release-check \
  --release-notes docs/manual/reference/release-capability-template.md \
  --surface controlled-workflow-start
```
