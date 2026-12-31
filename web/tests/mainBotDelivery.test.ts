import { deliverySummary, type Recovery, type Worker } from "../src/components/main-bot/mainBotRecovery.js";

const view: Recovery = {
  project_id: "p", thread_id: "orders", pending: [], runs: [], workers: [], requirements: [], ci: [],
  reviews: [{ checkout_id: "A", head: "new", branch: "main", workspace_tree: "tree", additions: 0,
    deletions: 0, paths: [], file_count: 0, checks: [] }],
};
type Check = Recovery["ci"][number];
const pass: Check = { head: "new", checkout_id: "A", repository: "p", run_id: "new-1", check: "node",
  step: "test", stale: false, status: "passed", evidence_ref: "pass.json" };
const old = { ...pass, run_id: "old-1", head: "old", stale: true, status: "failed", evidence_ref: "failure.json" };
function section(title: string, data: Partial<Recovery>) {
  const sections = deliverySummary({ ...view, ...data }, key => key);
  const found = sections.find(row => row.title === title);
  if (!found) throw new Error("Missing section " + title);
  return found.rows.join("\n");
}
function checkRisk(ci: Check[], expected: boolean, reviews = view.reviews) {
  for (const order of [ci, [...ci].reverse()]) {
    const actual = section("Release risks", { ci: order, reviews }).includes("CI is incomplete");
    if (actual !== expected) throw new Error("Wrong current CI risk " + JSON.stringify(order));
  }
}
checkRisk([pass, old], false);
checkRisk([pass, { ...old, checkout_id: "other" }], false);
checkRisk([old], true);
checkRisk([{ ...pass, checkout_id: "other" }], true);
checkRisk([pass], true, [...view.reviews, { ...view.reviews[0], checkout_id: "B" }]);
checkRisk([pass], true, [{ ...view.reviews[0], unavailable: true }]);
for (const change of [{ check: "lint" }, { step: "integration" }, { repository: "other" }]) {
  checkRisk([pass, { ...old, ...change }], true);
}
for (const change of [{ status: "failed" }, { status: "waiting" }, { status: "needs_evidence" },
  { status: "expired" }, { evidence_ref: "" }]) {
  checkRisk([pass, { ...pass, ...change, run_id: "concurrent" }], true);
}
if (section("CI", { ci: [pass, old] }).includes("failure.json") ||
    !section("Previous CI checks", { ci: [pass, old] }).includes("failure.json") ||
    !section("CI", { ci: [pass, { ...old, check: "lint" }] }).includes("Missing CI check on this revision")) {
  throw new Error("Current and historical CI evidence mixed");
}

const worker: Worker = { operation_id: "op", run_id: "run", task_id: "task", status: "settled", reason: "",
  role: "dev", failed: false, commit: "source-commit", cost_usd: null, event_id: "event",
  stage: "fanout_writer_child", result_schema: "implementation-result.v1", files: ["order.ts"], evidence_ref: "impl" };
const verify = { ...worker, role: "check", stage: "fanout_reader_child", result_schema: "verification-result.v1",
  verdict: "passed", evidence_ref: "verify.json", commit: "candidate" };
const judge = { ...verify, role: "judge", result_schema: "goal-closure-result.v1", evidence_ref: "judge.json" };
const workers = [worker, verify, judge, { ...verify, evidence_ref: "unrelated", result_schema: "discovery-result.v1" }];
const contract = { run_id: "other", task_id: "task", title: "Order", status: "done", blocked: "", files: [] };
if (!section("Release risks", { workers, requirements: [contract] }).includes("run · task · No linked task contract")) {
  throw new Error("A different run supplied the missing task contract");
}
if (section("Release risks", { workers, requirements: [{ ...contract, run_id: "run" }] })
  .includes("No linked task contract")) throw new Error("Bound task contract was ignored");
for (const [title, expected, excluded] of [
  ["Code changes", ["run", "order.ts", "source-commit"], ["verify.json", "judge.json"]],
  ["Workflow verification", ["run", "candidate", "passed", "verify.json"], ["judge.json", "unrelated"]],
  ["Workflow judgment", ["run", "candidate", "passed", "judge.json"], ["verify.json", "unrelated"]],
] as const) {
  const lines = section(title, { workers });
  if (!expected.every(value => lines.includes(value)) || excluded.some(value => lines.includes(value))) {
    throw new Error("Incorrect delivery evidence for " + title);
  }
}
const legacyRef = "artifacts/call-results/control/verification-result.v1/" + "a".repeat(64) + ".json";
const legacy = [{ ...verify, stage: "verify" }, { ...verify, result_schema: undefined, evidence_ref: legacyRef }];
const checks = section("Workflow verification", { workers: legacy });
if (!checks.includes(legacyRef) || !checks.includes("verify.json")) throw new Error("Older evidence missing");
console.log("mainBotDelivery.test.ts OK");
