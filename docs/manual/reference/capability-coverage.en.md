# ZaoFu Capability Coverage Catalog

> Generated from `capability-coverage.yaml`; do not edit by hand.
> This maps release-facing capabilities to manual/code/test evidence; it is not a module inventory.

Last manually verified: `2026-08-26`.

| Capability | Status | Manual | Implementation | Tests |
|---|---|---|---|---|
| `standalone-dashboard`<br>Standalone installation, sign-in and project command checks | `implemented` | [`install.md`](../getting-started/install.md)<br>[`install.en.md`](../getting-started/install.en.md) | `install.sh`<br>`tools/install_herdr.py`<br>`src/zf/web/project_sandbox.py` | `tests/test_install_script.py`<br>`tests/test_install_herdr.py`<br>`tests/test_cli_web_access.py` |
| `project-bootstrap`<br>Project initialization and bootstrap | `implemented` | [`01-quickstart.md`](../01-quickstart.md)<br>[`20-project-bootstrap-workflow-ignition.md`](../20-project-bootstrap-workflow-ignition.md)<br>[`01-quickstart.en.md`](../01-quickstart.en.md)<br>[`20-project-bootstrap-workflow-ignition.en.md`](../20-project-bootstrap-workflow-ignition.en.md) | `src/zf/cli/project.py`<br>`src/zf/core/workspace/project_admission.py` | `tests/test_cli_project_init_source.py`<br>`tests/test_project_admission.py` |
| `main-agent-prd-review`<br>Main Agent chat, PRD review and route matching | `implemented` | [`01-quickstart.md`](../01-quickstart.md)<br>[`first-verified-delivery.md`](../getting-started/first-verified-delivery.md)<br>[`01-quickstart.en.md`](../01-quickstart.en.md)<br>[`first-verified-delivery.en.md`](../getting-started/first-verified-delivery.en.md) | `web/src/components/main-bot/MainBotPrdPanel.tsx`<br>`src/zf/web/main_bot_prd_actions.py` | `tests/test_main_bot_spec009.py` |
| `team-swarm`<br>Team assignments and Swarm review | `implemented` | [`team.md`](../workflows/team.md)<br>[`team.en.md`](../workflows/team.en.md) | `web/src/components/main-bot/SwarmLaunch.tsx`<br>`src/zf/web/main_bot_providers.py`<br>`src/zf/web/main_bot_swarm_evidence.py` | `tests/test_main_bot_swarm_board.py`<br>`tests/test_main_bot_swarm_evidence.py` |
| `channel-to-prd`<br>Multi-Agent Channel clarification to PRD | `implemented` | [`channel-to-prd.md`](../workflows/channel-to-prd.md)<br>[`15-channel-collaboration.md`](../15-channel-collaboration.md)<br>[`channel-to-prd.en.md`](../workflows/channel-to-prd.en.md)<br>[`15-channel-collaboration.en.md`](../15-channel-collaboration.en.md) | `src/zf/runtime/channel_contracts.py`<br>`src/zf/runtime/channel_discussion.py` | `tests/test_channel_templates.py`<br>`tests/test_channel_discussion_driver.py` |
| `controlled-workflow-start`<br>Task-bound controlled Workflow start | `implemented` | [`controlled-workflow-start.md`](../workflows/controlled-workflow-start.md)<br>[`controlled-workflow-start.en.md`](../workflows/controlled-workflow-start.en.md) | `src/zf/runtime/workflow_start.py`<br>`src/zf/cli/workflow.py` | `tests/test_workflow_start_service.py` |
| `task-map-kernel-dispatch`<br>Task Map compilation and Kernel dispatch | `implemented` | [`13-plan-task-map-orchestrator-dispatch.md`](../13-plan-task-map-orchestrator-dispatch.md)<br>[`13-plan-task-map-orchestrator-dispatch.en.md`](../13-plan-task-map-orchestrator-dispatch.en.md) | `src/zf/runtime/task_map.py`<br>`src/zf/runtime/product_delivery.py`<br>`src/zf/runtime/orchestrator_dispatch.py` | `tests/test_task_map.py`<br>`tests/test_product_delivery.py` |
| `controlled-workflow-synthesis`<br>Controlled Workflow synthesis and freeze | `partial` | [`04-harness-runtime.md`](../04-harness-runtime.md)<br>[`13-plan-task-map-orchestrator-dispatch.md`](../13-plan-task-map-orchestrator-dispatch.md)<br>[`controlled-workflow-start.md`](../workflows/controlled-workflow-start.md)<br>[`04-harness-runtime.en.md`](../04-harness-runtime.en.md)<br>[`13-plan-task-map-orchestrator-dispatch.en.md`](../13-plan-task-map-orchestrator-dispatch.en.md)<br>[`controlled-workflow-start.en.md`](../workflows/controlled-workflow-start.en.md) | `src/zf/runtime/workflow_synthesis_generic.py`<br>`src/zf/runtime/workflow_start.py` | `tests/test_generic_workflow.py`<br>`tests/test_workflow_synthesis.py` |
| `role-provider-session-lifecycle`<br>Role-scoped Provider session and on-demand lifecycle | `partial` | [`02-zf-yaml-control-plane.md`](../02-zf-yaml-control-plane.md)<br>[`architecture.md`](../architecture.md)<br>[`02-zf-yaml-control-plane.en.md`](../02-zf-yaml-control-plane.en.md)<br>[`architecture.en.md`](../architecture.en.md) | `src/zf/runtime/provider_session_config.py`<br>`src/zf/runtime/role_lifecycle_runtime.py` | `tests/test_provider_session_config.py`<br>`tests/test_role_lifecycle_runtime.py` |
| `web-terminal-pty`<br>Web Terminal real Coding Agent PTY | `partial` | [`24-web-terminal.md`](../24-web-terminal.md)<br>[`24-web-terminal.en.md`](../24-web-terminal.en.md) | `src/zf/web/terminal_routes.py`<br>`src/zf/web/terminal_service.py`<br>`src/zf/web/terminal_usage.py`<br>`web/src/components/terminal/TerminalDrawer.tsx`<br>`web/src/components/agent-view/terminalUsageRows.ts` | `tests/test_web_terminal_runtime.py`<br>`tests/test_web_terminal_routes.py`<br>`tests/test_web_terminal_usage.py`<br>`web/tests/web-terminal.spec.ts`<br>`web/tests/terminalUsageRows.test.ts`<br>`web/tests/web-terminal-real-usage.spec.ts` |
| `orchestrator-semantic-control`<br>Orchestrator Agent semantic checkpoints | `partial` | [`architecture.md`](../architecture.md)<br>[`04-harness-runtime.md`](../04-harness-runtime.md)<br>[`13-plan-task-map-orchestrator-dispatch.md`](../13-plan-task-map-orchestrator-dispatch.md)<br>[`architecture.en.md`](../architecture.en.md)<br>[`04-harness-runtime.en.md`](../04-harness-runtime.en.md)<br>[`13-plan-task-map-orchestrator-dispatch.en.md`](../13-plan-task-map-orchestrator-dispatch.en.md) | `src/zf/runtime/orchestrator_agent_policy.py`<br>`src/zf/runtime/orchestrator_agent_reactor.py` | `tests/test_orchestrator_agent_policy.py`<br>`tests/e2e/test_orchestrator_agent_semantic_control_mock_e2e.py` |
| `task-pipeline-v4`<br>Task Pipeline v4 and elastic Stage Workers | `partial` | [`02-zf-yaml-control-plane.md`](../02-zf-yaml-control-plane.md)<br>[`13-plan-task-map-orchestrator-dispatch.md`](../13-plan-task-map-orchestrator-dispatch.md)<br>[`18-product-fanout-real-e2e.md`](../18-product-fanout-real-e2e.md)<br>[`02-zf-yaml-control-plane.en.md`](../02-zf-yaml-control-plane.en.md)<br>[`13-plan-task-map-orchestrator-dispatch.en.md`](../13-plan-task-map-orchestrator-dispatch.en.md)<br>[`18-product-fanout-real-e2e.en.md`](../18-product-fanout-real-e2e.en.md) | `src/zf/runtime/task_pipeline_runtime.py`<br>`src/zf/runtime/task_pipeline_reconciler.py` | `tests/test_task_pipeline_profile.py`<br>`tests/test_task_pipeline_rollout.py`<br>`tests/test_task_pipeline_fault_matrix.py` |
| `research-generation-five-workflow-terminal`<br>Research generation and five-Workflow terminal acceptance | `partial` | [`18-product-fanout-real-e2e.md`](../18-product-fanout-real-e2e.md)<br>[`18-product-fanout-real-e2e.en.md`](../18-product-fanout-real-e2e.en.md) | `src/zf/runtime/research_generation.py`<br>`src/zf/runtime/control_actions_product.py` | `tests/test_control_actions_research.py`<br>`tests/e2e/test_five_workflow_terminal_runner.py` |
| `bounded-agent-swarm`<br>Bounded multi-Agent swarm and elastic Workers | `implemented` | [`architecture.md`](../architecture.md)<br>[`13-plan-task-map-orchestrator-dispatch.md`](../13-plan-task-map-orchestrator-dispatch.md)<br>[`18-product-fanout-real-e2e.md`](../18-product-fanout-real-e2e.md)<br>[`architecture.en.md`](../architecture.en.md)<br>[`13-plan-task-map-orchestrator-dispatch.en.md`](../13-plan-task-map-orchestrator-dispatch.en.md)<br>[`18-product-fanout-real-e2e.en.md`](../18-product-fanout-real-e2e.en.md) | `src/zf/runtime/fanout.py`<br>`src/zf/runtime/agent_view_runtime.py`<br>`src/zf/runtime/role_lifecycle_runtime.py` | `tests/test_reader_fanout_runtime.py`<br>`tests/test_writer_fanout_runtime.py`<br>`tests/test_role_lifecycle_runtime.py` |
| `delivery-observability`<br>Delivery, Runs, Graph, and Loop observability | `implemented` | [`observe-delivery.md`](../operations/observe-delivery.md)<br>[`06-web-observability-e2e.md`](../06-web-observability-e2e.md)<br>[`observe-delivery.en.md`](../operations/observe-delivery.en.md)<br>[`06-web-observability-e2e.en.md`](../06-web-observability-e2e.en.md) | `src/zf/runtime/delivery_trace.py`<br>`web/src/components/delivery-trace/DeliveryTracePage.tsx` | `tests/test_delivery_trace.py`<br>`tests/test_web_delivery_trace.py` |
| `provider-native-operations-observability`<br>Provider native telemetry, Runtime Logs, and Operations metrics | `partial` | [`21-metrics-observability-operations.md`](../21-metrics-observability-operations.md)<br>[`22-provider-native-telemetry.md`](../22-provider-native-telemetry.md)<br>[`21-metrics-observability-operations.en.md`](../21-metrics-observability-operations.en.md)<br>[`22-provider-native-telemetry.en.md`](../22-provider-native-telemetry.en.md) | `src/zf/runtime/provider_telemetry.py`<br>`src/zf/runtime/runtime_logs.py`<br>`src/zf/runtime/operations_metrics.py`<br>`src/zf/runtime/otlp_exporter.py`<br>`src/zf/runtime/observability_alerts.py`<br>`src/zf/web/observability.py`<br>`web/src/components/observability/OperationsPanel.tsx` | `tests/test_provider_telemetry.py`<br>`tests/test_otlp_exporter.py`<br>`tests/test_observability_alerts.py`<br>`tests/test_web_operations_observability.py` |
| `goal-dossier`<br>Goal Dossier delivery sign-off | `implemented` | [`observe-delivery.md`](../operations/observe-delivery.md)<br>[`observe-delivery.en.md`](../operations/observe-delivery.en.md) | `src/zf/runtime/goal_dossier.py`<br>`src/zf/runtime/goal_dossier_delivery.py` | `tests/test_goal_dossier.py`<br>`tests/test_goal_dossier_owner_delivery.py` |
| `goal-coverage`<br>Claim-centered Goal Coverage | `implemented` | [`observe-delivery.md`](../operations/observe-delivery.md)<br>[`observe-delivery.en.md`](../operations/observe-delivery.en.md) | `src/zf/runtime/goal_coverage_graph.py`<br>`src/zf/runtime/task_map_goal_coverage.py` | `tests/test_goal_coverage_graph.py` |
| `long-run-continuation`<br>Long-horizon Run continuation and recovery | `implemented` | [`recover-long-running-run.md`](../operations/recover-long-running-run.md)<br>[`recover-long-running-run.en.md`](../operations/recover-long-running-run.en.md) | `src/zf/runtime/run_continuation.py`<br>`src/zf/runtime/task_attempt_runtime.py` | `tests/test_run_continuation.py`<br>`tests/test_task_attempt_recovery.py` |
| `artifact-query-handoff`<br>Artifact query, required read, and Agent handoff | `implemented` | [`context-handoff-artifacts.md`](../operations/context-handoff-artifacts.md)<br>[`context-handoff-artifacts.en.md`](../operations/context-handoff-artifacts.en.md) | `src/zf/runtime/artifact_query/service.py`<br>`src/zf/runtime/artifact_query/handoff.py` | `tests/test_artifact_query_service.py`<br>`tests/test_artifact_query_consumers.py` |
| `autoresearch`<br>Autoresearch diagnosis and isolated repair | `implemented` | [`10-autoresearch-usage.md`](../10-autoresearch-usage.md)<br>[`10-autoresearch-usage.en.md`](../10-autoresearch-usage.en.md) | `src/zf/autoresearch/orchestrator.py`<br>`src/zf/autoresearch/self_repair.py` | `tests/test_autoresearch_orchestrator.py`<br>`tests/test_autoresearch_self_repair.py` |
| `evidence-bound-self-evolution`<br>Evidence-bound self-evolution and capability accumulation | `partial` | [`23-self-evolution-learning.md`](../23-self-evolution-learning.md)<br>[`23-self-evolution-learning.en.md`](../23-self-evolution-learning.en.md) | `src/zf/runtime/evolution_automation.py`<br>`src/zf/runtime/evolution_automation_support.py`<br>`src/zf/runtime/evolution_coordinator.py`<br>`src/zf/runtime/evolution_learning.py`<br>`src/zf/runtime/evolution_skill.py`<br>`src/zf/runtime/evolution_skill_automation.py`<br>`src/zf/runtime/evolution_skill_campaign.py`<br>`src/zf/runtime/evolution_skill_feedback.py`<br>`src/zf/runtime/evolution_skill_measurement.py`<br>`src/zf/runtime/evolution_skill_overlay.py`<br>`src/zf/runtime/evolution_skill_optimizer.py`<br>`src/zf/runtime/evolution_skill_optimizer_agent.py`<br>`src/zf/runtime/evolution_skill_optimizer_automation.py`<br>`src/zf/runtime/evolution_skill_optimizer_contracts.py`<br>`src/zf/runtime/evolution_skill_provider.py`<br>`src/zf/runtime/evolution_skill_source.py`<br>`src/zf/runtime/evolution_skill_trajectory.py`<br>`src/zf/runtime/evolution_trial_runner.py` | `tests/test_evolution_runtime.py`<br>`tests/test_evolution_learning.py`<br>`tests/test_evolution_environment.py`<br>`tests/test_evolution_skill_overlay.py`<br>`tests/test_evolution_skill_optimizer.py`<br>`tests/test_evolution_skill_optimizer_closure.py`<br>`tests/test_evolution_skill_trajectory.py`<br>`tests/test_evolution_skill_trust.py`<br>`tests/e2e/test_skill_evolution_production_e2e.py`<br>`tests/e2e/test_self_evolution_unattended_e2e.py` |
| `feishu-ai-native`<br>Feishu AI-native collaboration loop | `implemented` | [`19-feishu-ai-native-direct-bridge.md`](../19-feishu-ai-native-direct-bridge.md)<br>[`19-feishu-ai-native-direct-bridge.en.md`](../19-feishu-ai-native-direct-bridge.en.md) | `src/zf/integrations/feishu/lark_cli.py`<br>`src/zf/integrations/feishu/project_group_binding.py`<br>`src/zf/runtime/feishu_projection_sidecar.py`<br>`src/zf/runtime/feishu_inbound_sidecar.py` | `tests/test_feishu_ai_native_loop_e2e.py`<br>`tests/test_feishu_project_group_binding.py`<br>`tests/test_feishu_projection_sidecar.py`<br>`tests/test_workspace_feishu_bridge.py` |
| `automations`<br>Daily, weekly, and Project automations | `implemented` | [`11-feishu-automation-kanban-sync.md`](../11-feishu-automation-kanban-sync.md)<br>[`11-feishu-automation-kanban-sync.en.md`](../11-feishu-automation-kanban-sync.en.md) | `src/zf/runtime/automation_projection.py`<br>`src/zf/integrations/feishu/automation_renderer.py` | `tests/test_automation_projection.py`<br>`tests/test_automation_metrics.py` |
| `supervisor-inspection`<br>Supervisor inspection and attention triage | `implemented` | [`12-supervisor-inspection-usage.md`](../12-supervisor-inspection-usage.md)<br>[`12-supervisor-inspection-usage.en.md`](../12-supervisor-inspection-usage.en.md) | `src/zf/runtime/supervisor_inspection.py`<br>`src/zf/runtime/supervisor_control_loop.py` | `tests/test_supervisor_inspection.py`<br>`tests/test_supervisor_control_loop.py` |

## Release Smoke Metadata

### `standalone-dashboard` - Standalone installation, sign-in and project command checks

- **Activation**: Run the standalone installer in its source checkout.
- **Readback**: Check readiness, sign in and probe project isolation separately from model access.
- **Rollback**: Stop the owned Dashboard session or review the removal plan in the original checkout.
- **Authority**: Local login grants a workspace session. Provider access and project permissions are checked separately.

### `project-bootstrap` - Project initialization and bootstrap

- **Activation**: Inspect the server path in Add Project, or use `zf project init` with the chosen project template.
- **Readback**: Verify the Project registry, generated context, and cold-start validation.
- **Rollback**: Remove only the newly registered Project through sanctioned workspace actions; preserve its source tree and configured state for audit.
- **Authority**: Initialization creates Project/control-plane state only; it does not create a Task or start a Workflow.

### `main-agent-prd-review` - Main Agent chat, PRD review and route matching

- **Activation**: Publish a draft in Chat and review the latest revision before Confirm & match.
- **Readback**: Check the approval, task ID, route preview and pending proposal in Work items.
- **Rollback**: Request a revision, withdraw an eligible draft or defer the route before launch.
- **Authority**: Confirmation can bind a task and match routes. Launch requires its own approval.

### `team-swarm` - Team assignments and Swarm review

- **Activation**: Check the Team provider, shared goal, member count and selected checkouts before confirming dispatch.
- **Readback**: Inspect board posts, handoffs and verifier evidence for the intended revision.
- **Rollback**: Close the form before dispatch or withhold subsequent write approval and inspect existing worktrees.
- **Authority**: The selected provider must support Team permissions. Writes require separate worktrees and explicit checks.

### `channel-to-prd` - Multi-Agent Channel clarification to PRD

- **Activation**: Create/select a Channel, add authorized members, and explicitly choose Discuss or Finalize.
- **Readback**: Confirm conversation mode, discussion rounds, draft generation, and exact Owner confirmation in Channel history.
- **Rollback**: Reject or supersede the draft before Owner confirmation; do not delete the conversation ledger.
- **Authority**: Ordinary messages do not auto-fanout; Finalize/Owner confirm publishes a PRD/Task source but never starts a Workflow.

### `controlled-workflow-start` - Task-bound controlled Workflow start

- **Activation**: Query active Task routes, preview, propose, then apply the exact proposal with operator authorization.
- **Readback**: Confirm `workflow.invoke.requested` binds the same Task, route, objective, parameters, and proposal event.
- **Rollback**: Reject/supersede an unapplied proposal, or use the Run's sanctioned cancel/recovery action after admission.
- **Authority**: Plan and route selection are not approval; provider Agents never receive the action token.

### `task-map-kernel-dispatch` - Task Map compilation and Kernel dispatch

- **Activation**: Publish an accepted artifact package with task-map/source-index/coverage, then admit its Run.
- **Readback**: Inspect canonical Task contracts, wave readiness, TaskAttempt, dispatch token, and evidence chain.
- **Rollback**: Produce a new artifact/task-map generation and controlled replan; never hand-edit existing canonical Tasks.
- **Authority**: Agents own semantic decomposition; the Kernel owns deterministic validation, readiness, dispatch, and transitions.

### `controlled-workflow-synthesis` - Controlled Workflow synthesis and freeze

- **Activation**: Build a typed static-safe FlowSpec/proposal from the requirement, then approve the exact Task-bound proposal.
- **Readback**: Inspect the frozen effective config, route, artifact package, Task Map generation, and invoke causation.
- **Rollback**: Reject or supersede the proposal before admission, or cancel the admitted Run and create a new immutable generation.
- **Authority**: Agents own semantic synthesis; the Kernel validates and freezes registered operations, schemas, references, and side effects. Runtime-authored dynamic graph fragments remain deferred.

### `role-provider-session-lifecycle` - Role-scoped Provider session and on-demand lifecycle

- **Activation**: Configure supported `provider_session` options and an eager, resident, or on-demand role lifecycle in `zf.yaml`.
- **Readback**: Verify normalized Provider options, immutable session digest, RoleSession identity, activation, idle retirement, and preserved workdir/affinity.
- **Rollback**: Restore the prior role config in a new runtime generation; retire only idle processes whose workdir and session evidence remain preserved.
- **Authority**: Lifecycle owns process and pane placement only; it cannot mutate Task truth, transfer one Task's conversation to another, or make the orchestrator role on-demand.

### `web-terminal-pty` - Web Terminal real Coding Agent PTY

- **Activation**: Install and qualify Herdr and the target Provider CLI. The Dashboard host capability is enabled by default and can be explicitly disabled; select a registered Project, then create a session from its derived provider menu.
- **Readback**: Verify capability availability, Project-scoped provider projection, PTY interaction, reconnect, multi-tab behavior, and per-tab usage rows.
- **Rollback**: While the capability remains enabled, explicitly stop only the affected terminal sessions; then disable the host capability and restart Web. Directly disabling the capability does not terminate an already-running CLI; preserve registry and usage receipts for diagnosis.
- **Authority**: Terminal bytes are an ephemeral interaction plane; create, rename, takeover, and stop remain token-gated side effects and never mutate Task or Workflow truth.

### `orchestrator-semantic-control` - Orchestrator Agent semantic checkpoints

- **Activation**: Explicitly select `semantic_control` and an allowed checkpoint/pilot profile; otherwise retain `exception_advisor`.
- **Readback**: Inspect the OA operation, required reads, typed decision, admission verdict, resulting graph delta or narrative, and exact Run lineage.
- **Rollback**: Return the profile to `exception_advisor` or shadow in a new Run; preserve prior OA operations and decisions for audit.
- **Authority**: OA owns semantic proposals at bounded checkpoints; Kernel/WRC retains schema, currentness, Task readiness, leases, dispatch, transitions, and side effects. P15 real canary remains HOLD.

### `task-pipeline-v4` - Task Pipeline v4 and elastic Stage Workers

- **Activation**: Use a `preferred: false` v4 canary and explicitly select shadow or an approved blocking pilot; v3 remains the default.
- **Readback**: Correlate Task pipeline and operation generations, Task Workspace, Stage Worker placement, Impl/Verify receipts, Candidate integration, and Goal Closure.
- **Rollback**: Start a fresh Run on the v3 profile or default-off shadow mode; preserve v4 attempts, workspaces, receipts, and terminal evidence.
- **Authority**: v4 changes scheduling and placement, not Task/Event/Store/Artifact or Stage semantic contracts. Implementation is complete, but rollout remains NO-GO.

### `research-generation-five-workflow-terminal` - Research generation and five-Workflow terminal acceptance

- **Activation**: Run suite preflight, freeze an isolated family case, and start exactly one approved Workflow against the frozen implementation and Project identity.
- **Readback**: Verify generation binding, exact family terminal, Task/Run/Operation/Attempt/Role evidence, artifact lineage, and Docker Playwright capture when required.
- **Rollback**: Supersede or cancel a stale Research generation and clean only its isolated runtime after preserving the terminal evidence bundle.
- **Authority**: The immutable generation and read-only runner observe canonical facts; they do not create Tasks, emit business success, or become another scheduler. Real-Provider 5/5 remains pending.

### `bounded-agent-swarm` - Bounded multi-Agent swarm and elastic Workers

- **Activation**: Select an admitted fanout/lane topology and configure role replicas, autoscale bounds, or on-demand lifecycle in `zf.yaml`.
- **Readback**: Correlate fanout manifests, child attempts, isolated workdirs, aggregate results, Agent pool state, Graph, and Delivery evidence.
- **Rollback**: Pause or cancel through controlled Run actions, supersede the Task Map generation, and retire only idle autoscaled Workers with clean workdirs.
- **Authority**: The Kernel owns readiness, WIP, leases, dispatch, and aggregation; children report typed artifacts/evidence and cannot recursively create canonical Tasks or mutate topology.

### `delivery-observability` - Delivery, Runs, Graph, and Loop observability

- **Activation**: Start Web against the intended Project/state and select a Feature under Delivery.
- **Readback**: Cross-check Overview, Runs, Graph, Loop, Goal Dossier, and Task trace against the event/store/artifact sources.
- **Rollback**: Rebuild or disable the affected read projection; do not mutate canonical state to make the UI look healthy.
- **Authority**: Web/SQLite/Trace/Graph/Loop are read projections and cannot become dispatch truth.

### `provider-native-operations-observability` - Provider native telemetry, Runtime Logs, and Operations metrics

- **Activation**: Opt in through observability config using environment-variable names only; run the runtime tick for exporter/attention work and Web for readback.
- **Readback**: Inspect Operations capability/exporter health, the bounded redacted Runtime Logs API, and token-gated low-cardinality `/metrics`; confirm Delivery facts separately.
- **Rollback**: Disable the relevant observability block in a new runtime generation and retain projections/logs/cursor for audit; never mutate Task/Event/Delivery truth.
- **Authority**: Provider telemetry, logs, metrics, exporter, and alerts are diagnostic projections. They cannot write canonical stores, dispatch providers, or decide a gate/verdict.

### `goal-dossier` - Goal Dossier delivery sign-off

- **Activation**: Open a Run's Goal Dossier after Goal Claims and evidence-producing Tasks exist.
- **Readback**: Verify mandatory Claim coverage, Task terminal state, evidence refs, verdicts, and current generation.
- **Rollback**: Rebuild the dossier projection or supersede stale evidence through a new generation; never edit the rendered dossier.
- **Authority**: Goal Dossier synthesizes owner-readable evidence but does not replace Task/Event/Artifact authorities.

### `goal-coverage` - Claim-centered Goal Coverage

- **Activation**: Bind mandatory Goal Claims to Task Map tasks, verification producers, and verdict evidence.
- **Readback**: In Delivery Graph, inspect each Claim's covering canonical Tasks, Plan/Implementation/Verification/Closure axes, open Gaps, and generation freshness on the single lightweight coverage surface.
- **Rollback**: Correct the source Task Map/Claim generation and rebuild the graph projection.
- **Authority**: Coverage is derived from canonical contracts and evidence; a green visualization cannot waive missing mandatory proof.

### `long-run-continuation` - Long-horizon Run continuation and recovery

- **Activation**: Enable the profile's continuation/recovery policy and run the normal watcher.
- **Readback**: Inspect continuation decisions, no-progress counters, checkpoints, attempts, and terminal convergence.
- **Rollback**: Pause/cancel through controlled Run actions or restore the prior policy generation; preserve checkpoints and evidence.
- **Authority**: Recovery may retry mechanics automatically, but semantic replan remains proposal/approval driven.

### `artifact-query-handoff` - Artifact query, required read, and Agent handoff

- **Activation**: Publish required artifacts with refs/digests and request a Task/attempt-scoped catalog before work.
- **Readback**: Verify catalog lineage, required-read evidence, hydrated object content, and handoff currentness.
- **Rollback**: Rebuild the query index or publish a superseding artifact generation; never replace required bodies with event previews.
- **Authority**: The query store is rebuildable; artifact/sidecar bodies and canonical refs remain authoritative.

### `autoresearch` - Autoresearch diagnosis and isolated repair

- **Activation**: Trigger a bounded scenario/campaign from a qualifying failure signal or explicit operator request.
- **Readback**: Inspect hypothesis, experiment, score, holdout, artifact refs, and repair proposal/validation.
- **Rollback**: Stop the campaign and remove only its isolated clean worktree after preserving reports; apply nothing without the owner gate.
- **Authority**: Autoresearch diagnoses or prepares candidates; default policy is proposal-only and cannot directly write mainline truth.

### `evidence-bound-self-evolution` - Evidence-bound self-evolution and capability accumulation

- **Activation**: Enable Autoresearch resident and the explicit runtime.evolution policy, then validate the configured sealed evaluator root and credential environment variable name.
- **Readback**: Inspect evolution status, EventLog lineage, attempt/trial/canary artifacts, capability state, and post-reuse usage outcomes.
- **Rollback**: Disable evolution or return it to evaluate_only, then revoke assets through receipt-bound controlled transitions while preserving all evidence.
- **Authority**: Evolution is an evidence and capability lifecycle. It cannot rewrite product Task/Delivery truth; scoped Skill overlays may be auto-revoked, while canonical Skill optimization, replacement, deactivation, or deletion requires an owner-approved source action and parity receipt.

### `feishu-ai-native` - Feishu AI-native collaboration loop

- **Activation**: Configure sanctioned Feishu targets/credentials and start the enabled projection/inbound sidecars.
- **Readback**: Verify outbound topic/thread projection, inbound identity/intent refs, queue status, and event causation.
- **Rollback**: Disable the integration or drain/retry its projection queue; do not delete canonical ZaoFu state.
- **Authority**: Feishu is an interaction/projection surface and must use EventWriter, controlled actions, and sanctioned sidecar writers.

### `automations` - Daily, weekly, and Project automations

- **Activation**: Enable the selected schedule/target in `zf.yaml` and start the runtime/Feishu sidecar.
- **Readback**: Inspect Automations last/next run, generated report artifact, delivery target, and failure diagnostics.
- **Rollback**: Disable the schedule or target and retain prior run/report history for audit.
- **Authority**: Automations may publish reports or intents but cannot bypass canonical stores or controlled external effects.

### `supervisor-inspection` - Supervisor inspection and attention triage

- **Activation**: Enable Supervisor inspection/control-loop policy and run the watcher.
- **Readback**: Inspect findings, attention candidates, owner-visible decisions, and linked evidence.
- **Rollback**: Disable the observer loop or reject its proposal; preserve inspection history.
- **Authority**: Supervisor observes and proposes; it does not kill Workers, rewrite Tasks, or become a second control plane.
