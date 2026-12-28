# Maintain and release the manual

[简体中文](documentation-currentness.md) · [References](README.en.md)

Start with a real entry point, an observable result and a recovery path. Write both language versions and link each from its manual index or a reachable topic.

## Update coverage

Edit [capability-coverage.yaml](capability-coverage.yaml) to record the ID, status, bilingual guides, implementation, tests, activation, readback, rollback and authority. Use `implemented` only for a feature with a real caller and regression evidence. Run the maintenance scripts from the repository root.

```bash
uv run python scripts/manual-docs.py generate
uv run python scripts/manual-docs.py check
```

Generation updates only the two coverage catalogs. The check verifies generated content, coverage paths, manual navigation, local links, architectural constraints, existing command examples and the [execution test matrix](command-validation-matrix.yaml). It performs static checks without contacting model providers or running external actions.

## Announce a capability

Use the [release template](release-capability-template.md) to record the actions and checks. Repeat `--surface` for each feature. This example validates the template itself. For a release, supply the actual release notes and validate runtime and browser behavior separately.

```bash
uv run python scripts/manual-docs.py release-check \
  --release-notes docs/manual/reference/release-capability-template.md \
  --surface controlled-workflow-start
```
