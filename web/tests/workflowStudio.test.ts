import assert from "node:assert/strict";
import { buildStudio, dependencies, difference, initialTask, loopAttempts, placeTasks, planHistory, statusText } from "../src/components/workflow/studioModel.js";
import { CARD_HEIGHT, CARD_WIDTH, ROW_STEP, routeEdges } from "../src/components/workflow/studioLayout.js";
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
const zh = (label: string) => label;
assert.deepEqual(["backlog", "succeeded", "error", "other"].map(s => statusText(s, zh)), ["待办", "成功", "错误", "other"]);

function layout(list: typeof studio.list) {
  const links = dependencies({ ...studio, list, tasks: new Map(list.map(t => [t.id, t])) }, undefined, false);
  return placeTasks(list, links, "", false);
}
const card = (id: string, up: string[] = [], supersedes: string[] = []) => ({ ...task, id, up, supersedes });
const lanes = layout([card("A"), card("B"), card("C", ["B"]), card("D", ["A"])]);
assert.deepEqual(lanes.map(p => p.task.id), ["A", "B", "D", "C"]);
assert.equal(lanes[0].position.y, lanes[2].position.y);
const revised = layout([card("A"), card("B", ["A"]), card("C", ["A"]), card("D", ["A"], ["B"])]);
assert.deepEqual(revised.map(p => p.task.id), ["A", "B", "D", "C"]);
assert.equal(revised[2].position.y - revised[1].position.y, ROW_STEP);
const prior = revised[1].position;
const anchor = prior.x + CARD_WIDTH / 2;
assert.equal(routeEdges(revised)("B", "D", true), `M ${anchor} ${prior.y + CARD_HEIGHT} L ${anchor} ${prior.y + ROW_STEP}`);

// Straight, skipped-column, return and revision links all avoid the middle card.
const chain = layout([card("A"), card("B", ["A"]), card("C", ["A", "B"])]);
const path = routeEdges(chain);
const { x, y } = chain[1].position;
for (const link of [path("A", "C", false), path("C", "A", false), path("A", "C", true)]) {
  assert.match(link, /^M .* Q /);
  const points = Array.from(link.matchAll(/(-?\d+) (-?\d+)/g), m => [Number(m[1]), Number(m[2])]);
  const crossings = points.filter(([px], i) => i > 0 && (px < x) !== (points[i - 1][0] < x));
  assert.equal(crossings.length, 1);
  assert.ok(crossings[0][1] < y || crossings[0][1] > y + CARD_HEIGHT);
}
assert.ok(path("A", "B", false).startsWith(`M ${CARD_WIDTH} ${CARD_HEIGHT / 2} L ${x} `));
assert.equal(path("A", "unknown", false), "");
const cyclic = layout([card("X", ["Y"]), card("Y", ["X"])]);
assert.equal(cyclic.length, 2);
assert.match(routeEdges(cyclic)("X", "Y", false), /^M .* Q /);

const back = workflowReturn("p", new URLSearchParams("request=req&expected_run=r&workflow_graph=stages&workflow_node=task:C-R1&workflow_section=plan"));
assert.match(back, /graph=stages&node=task%3AC-R1&section=plan/);

const fallback = studioFixture().graph;
delete fallback.nodes[1].data.blocked_by;
fallback.edges = ["B", "A", "B"].map((target, i) => ({
  id: "edge-" + i, source: "task:C", target: "task:" + target, relation: "depends_on", views: [],
}));
const rebuilt = buildStudio(fallback, "ROOT", { operationTokens: {} }, [], []);
assert.deepEqual(rebuilt.tasks.get("B")?.up, ["C"]);
assert.deepEqual(rebuilt.tasks.get("A")?.up, []);
assert.deepEqual(rebuilt.tasks.get("C-R1")?.ops.map(o => o.id), ["verify", "integration"]);
console.log("Workflow studio history, attempt attribution, layout, dependency and navigation tests passed");
