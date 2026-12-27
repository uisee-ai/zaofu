import assert from "node:assert/strict";
import { buildStudio, dependencies, difference, initialTask, loopAttempts, placeTasks, planHistory } from "../src/components/workflow/studioModel.js";
import { workflowReturn } from "../src/lib/monitoringLinks.js";
import { studioFixture } from "./workflowStudio.fixture.js";

const { graph, loop, extra, records, ending } = studioFixture();
const history = planHistory(graph, "ROOT", [...records, extra].reverse());
const [a, b, c] = history.versions;
assert.deepEqual(history.versions.map(v => v.seq), [4, 9, 18]);
assert.equal(b.independent, true);
assert.equal(difference(a.tasks.get("C"), b.tasks.get("C")), "retired");
assert.equal(difference(a.tasks.get("C-R1"), c.tasks.get("C-R1")), "new");
assert.equal(difference(b.tasks.get("B"), c.tasks.get("B")), "reopen");
assert.equal(difference(a.tasks.get("A"), c.tasks.get("A")), "same");
assert.deepEqual(history.created.get("C-R1")?.up, ["B"]);
assert.deepEqual(b.tasks.get("C-R1")?.up, ["A"]);
for (const payload of [{ pdd_id: "other" }, { task_map_digest: "wrong" }, { task_map_ref: "other" }]) {
  assert.equal(planHistory(graph, "ROOT", [...graph.timeline, { ...extra, payload: { ...extra.payload, ...payload } }]).versions.length, 2);
}
const refs = loopAttempts(graph, loop);
assert.equal(refs.length, 1);
assert.equal(loopAttempts(graph, { ...loop, project_id: "other" }).length, 0);
assert.equal(loopAttempts(graph, { ...loop, run: { ...loop.run, run_id: "other" } }).length, 0);
const other = studioFixture().loop;
other.timeline!.tasks[0].attempts[0].terminal!.seq = 14;
assert.equal(loopAttempts(graph, other).length, 0);
const model = (seq: number) => buildStudio(graph, "ROOT", {
  operationTokens: { verify: 0 },
}, [...refs, { ...refs[0], trace_id: "other" }], [{ ...ending, seq }]);
const studio = model(15);
const task = initialTask(studio);
assert.equal(task.id, "C-R1");
assert.equal(task.tries.length, 1);
assert.equal(task.tries[0].operation?.id, "verify");
assert.equal(task.tries[0].operation?.tokens, 0);
assert.equal(task.ops[1].tokens, null);
assert.equal(initialTask(model(14)).tries[0].operation, undefined);
const current = dependencies(studio, history, false);
assert.deepEqual(current.up.get("C-R1"), ["A"]);
assert.deepEqual(dependencies(studio, history, true).up.get("C-R1"), ["B"]);
assert.deepEqual(placeTasks(studio.list, current, task.id, true).map(x => x.task.id).sort(), ["A", "C", "C-R1"]);
const back = workflowReturn("p", new URLSearchParams("request=req&expected_run=r&workflow_graph=stages&workflow_node=task:C-R1&workflow_section=plan"));
assert.match(back, /graph=stages&node=task%3AC-R1&section=plan/);
console.log("Workflow studio history, attempt attribution, dependency and navigation tests passed");
