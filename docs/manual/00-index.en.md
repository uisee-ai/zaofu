# ZaoFu user manual

[简体中文](00-index.md) · [23 videos](showcases/README.en.md) · [Architecture](architecture.en.md) · [CLI index](reference/cli-command-index.en.md)

Start with the word count examples. With a provider account, [check real replies](01-quickstart.en.md#check-a-real-reply) and [verify a delivered PRD](getting-started/first-verified-delivery.en.md#7-verify-the-delivered-commit). Without one, paste the sample PRD and inspect the proposal before approval.

| Start here | What to check |
| --- | --- |
| 1. [Install and connect](getting-started/install.en.md) | `/readyz` returns `{"ok":true}` and the Dashboard opens |
| 2. [Add a project and use the Main Agent](01-quickstart.en.md) | Change the password, verify the project and branch, reference a file in Chat |
| 3. [Discuss in a channel](workflows/channel-to-prd.en.md) or [assign a team](workflows/team.en.md) | Check members, permissions and budget. Skip this step for a solo walkthrough |
| 4. [Publish a PRD and prepare a workflow](getting-started/first-verified-delivery.en.md) | Follow a confirmed revision to the task ID, route, scope and configuration diff |
| 5. [Check Work items, Loop and Traces](06-web-observability-e2e.en.md) | Distinguish pending approval, active execution and verified work |

## More tasks

| Goal | Guide | Check |
| --- | --- | --- |
| Select and start a Workflow for an existing Task | [Controlled Workflow start](workflows/controlled-workflow-start.en.md) | The exact proposal is approved and emits `workflow.invoke.requested` |
| Accept real PRD, Issue, Refactor, General, and Research Workflows | [Five-Workflow real E2E](18-product-fanout-real-e2e.en.md) | The exact Run reaches its family terminal with readable identity, artifacts, and evidence |
| Decide whether a long-running goal is actually complete | [Observe a delivery](operations/observe-delivery.en.md) | Goal, Claims, Tasks, Evidence, Gaps, and Closure explain the result |
| Recover a stalled, failed, or no-progress Run | [Recover a long-running Run](operations/recover-long-running-run.en.md) | The Run advances or converges with evidence to blocked/failed/cancelled |
| Turn verified experience into a revocable reusable capability | [Self-evolution and capability accumulation](23-self-evolution-learning.en.md) | Source Archive, trials, evaluator, canary, and asset lifecycle explain the result |
| Understand context and evidence inheritance across agents | [Context, Artifacts, and Handoff](operations/context-handoff-artifacts.en.md) | You can locate the current contract, required reads, result, and lineage |
| Diagnose Provider, SSE, Runtime Log, OTLP, or system operations signals | [Metrics, Observability, and Operations](21-metrics-observability-operations.en.md) | You can distinguish delivery facts, events, runtime logs, low-cardinality metrics, and exporter health |
| Run a real Claude Code/Codex TUI in the browser | [Web Terminal](24-web-terminal.en.md) | Herdr is available, the Project provider menu is correct, and the CLI can reconnect, observe, and control |
| Connect Feishu, Automations, or a provider | [Integrations](integrations/README.en.md) | External surfaces use projections and controlled actions without creating another truth |
| Look up commands, configuration, or stable contracts | [Reference](reference/README.en.md) | The generated command inventory or a focused reference gives the current entrypoint |
| Develop, review, or validate ZaoFu itself | [Architecture overview](architecture.en.md) | You can separate Kernel, Agent, Store, Artifact, Projection, and orchestration modes |

## Browse By Subject

- [Getting started](getting-started/README.en.md)
- [Concepts](concepts/README.en.md)
- [Workflows](workflows/README.en.md)
- [Operations](operations/README.en.md)
- [Integrations](integrations/README.en.md)
- [Reference](reference/README.en.md)
- [Showcases](showcases/README.en.md)

## Stable Topic Paths

Existing high-traffic numbered pages remain available. New readers should use
the outcome routes above first.

- [01 Complete Quick Start](01-quickstart.en.md)
- [02 `zf.yaml` control plane](02-zf-yaml-control-plane.en.md)
- [03 CLI operations](03-cli-operations.en.md)
- [04 Harness runtime](04-harness-runtime.en.md)
- [05 Skills, workdirs, and Git evidence](05-skills-workdirs-git-evidence.en.md)
- [06 Web Dashboard](06-web-observability-e2e.en.md)
- [07 Troubleshooting](07-troubleshooting.en.md)
- [08 Create Tasks, Assignment Intent, and Agent Collaboration](08-new-task-agent-squad.en.md)
- [09 CLI usage reference](09-zaofu-cli-usage.en.md)
- [10 Autoresearch](10-autoresearch-usage.en.md)
- [11 Feishu Automation, Kanban, and Project collaboration groups](11-feishu-automation-kanban-sync.en.md)
- [12 Supervisor inspection](12-supervisor-inspection-usage.en.md)
- [13 Plan, Task Map, and dispatch](13-plan-task-map-orchestrator-dispatch.en.md)
- [14 Delivery Trace](14-delivery-trace-usage.en.md)
- [15 Channel collaboration](15-channel-collaboration.en.md)
- [16 Real-provider preflight](16-real-codex-provider-preflight.en.md)
- [18 Product fanout and Five-Workflow real E2E](18-product-fanout-real-e2e.en.md)
- [19 Feishu AI-Native Bridge, live conversations, and approvals](19-feishu-ai-native-direct-bridge.en.md)
- [20 Project, bootstrap, and Workflow start](20-project-bootstrap-workflow-ignition.en.md)
- [21 Metrics, Observability, and Operations](21-metrics-observability-operations.en.md)
- [22 Provider Native Telemetry and OTLP](22-provider-native-telemetry.en.md)
- [23 Self-evolution and capability accumulation](23-self-evolution-learning.en.md)
- [24 Web Terminal: real Coding Agent CLI](24-web-terminal.en.md)

## Documentation Status

A design title alone does not prove a capability exists. Every current
capability must have a user guide, a code entrypoint, and test evidence in the
[capability coverage catalog](reference/capability-coverage.en.md). Maintenance and
release rules live in the
[documentation currentness policy](reference/documentation-currentness.en.md).
