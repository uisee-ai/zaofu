# Delivery controllers

The project loads its own `zf.yaml`. A template in this repository becomes active only through initialization or a reviewed configuration change. Use the registered controller ID and digest from the current catalog when preparing a proposal. Changing the selected route does not grant execution approval.

| Work | Entry | Source | Execution |
| --- | --- | --- | --- |
| Multi-stage product delivery | `zf project init --kind prd --tier standard` | [PRD](../zf-prd-v5.yaml) | Full planning unless the input contract requests task-map-only planning. Eight implementation and eight verification lanes. |
| Bounded feature needing an independent check | `zf project init --kind prd --tier light` | [PRD Light](../zf-prd-light-v5.yaml) | The orchestrator role compiles a task map. One implementation and one verification lane. |
| Defect needing independent reproduction or review | `zf project init --kind issue` | [Issue](../zf-issue-v5.yaml) | Triage and critique precede one fix lane and an independent verifier. |

Supply the project name, root and input reference for the selected kind. The Web initialization API accepts `kind` and `tier`. An existing project can lack a route. Review a controller proposal before switching its configuration. A dirty Issue handoff still requires a pinned single-writer patch destination.

Main Agent can handle a reversible, low-risk, independently testable request directly within the current write permissions. Reproduce a defect first. Clarify ambiguous scope, respect discussion-only turns and escalate authorization, tenant, migration and dependent changes for review.

Both generated variants share the 5.1 contract. The internal v4 pipeline profile identifiers are compiler interfaces. The kernel owns dispatch. Verification, candidate freezing and product acceptance remain blocking. Light describes the delivery tier and uses fanout topology.

Regenerate with `python scripts/generate-delivery-controllers.py` and check drift with `python scripts/generate-delivery-controllers.py --check`. Run `pytest tests/test_delivery_controllers_v5.py tests/test_project_controller_init.py`. The catalog also includes general workflow, bounded-agent and refactor packages here. Regression-only legacy fixtures are outside discovery.

## Operator recovery

A failed candidate execution may require host assistance on the same frozen commit. Review the manifest and the exact commands before authorizing probes. After correcting the environment or providing receipts, submit the existing `child-rebuild` action to the project actions API with an explicit operator token, idempotency key, reason, workflow run ID, fanout ID, child ID, target operation ID, active attempt ID and failure event ID. The kernel checks the current failed Reader and rechecks the binding when dispatching. Approval requests a new evaluation. A successful probe or request carries no product verdict.

Issue candidates accept the compiled `regression_impact` discovery profile and retain compatibility with `product_completeness`. Both require an independent, wired Reader and the wait-for-all barrier. PRD candidates retain their own discovery policy.

For mandatory browser journeys, confirm before approval that the independent verifier can start the app and exercise the UI on the candidate. If a controlled host must run the browser, review the exact end-to-end command, bind its acceptance IDs and declare each output file in `producer_paths` under `ZF_EVIDENCE_DIR/`. Verify host policy and tooling independently. An external screenshot cannot retroactively add a command to a frozen contract. Missing coverage requires an approved plan revision or an authorized verification environment.
