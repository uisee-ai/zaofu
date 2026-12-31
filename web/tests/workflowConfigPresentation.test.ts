import { actionPresentation } from '../src/components/agent-session/actionPresentation.js';
import { actionImpactRows, taskCreationImpact } from '../src/components/agent-session/previewRegistry.js';

const proposal = actionPresentation('workflow-config-propose');
if (proposal.completedLabel !== 'Configuration request recorded · no YAML created') {
  throw new Error('An intent-only receipt must not claim YAML was created');
}
const rows = actionImpactRows('workflow-config-propose', { objective: 'Prepare PRD v4' });
if (!rows.some(row => row.label === 'next' && row.value.includes('no YAML'))) {
  throw new Error('The confirmation must explain that no candidate or Preview is created');
}
if (actionPresentation('workflow-config-validate').completedLabel !== 'Validation requested · result pending') {
  throw new Error('A validation request is not a validation result');
}
for (const [execution_mode, label] of [["direct", "eligible for automatic dispatch"], ["workflow", "Track only"]]) {
  const impacts = actionImpactRows("create-task", { execution_mode });
  if (!impacts.some((item) => item.value.includes(label))) throw new Error("Missing execution consequence");
}
const workflow = { execution_mode: "workflow", contract: { constraints: ["Workflow version: PRD 5.2"] } };
const preview = taskCreationImpact({ ...workflow, prepare_workflow: true });
if (preview.version !== "PRD 5.2" || preview.confirm !== "Create and prepare preview"
    || taskCreationImpact(workflow).confirm !== "Register task only"
    || taskCreationImpact({ ...workflow, workflow_plan: {} }).confirm === "Register task only"
    || taskCreationImpact({ execution_mode: "direct" }).confirm !== "Allow automatic dispatch") {
  throw new Error("The confirmation must describe the task execution mode and version");
}
console.log('workflowConfigPresentation.test.ts OK');
