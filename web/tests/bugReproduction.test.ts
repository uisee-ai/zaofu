import { analysisObjective, matchingRegression, reproductionDraft, type BugInput } from "../src/components/main-bot/bugReproduction.js";
import type { ReviewCheck } from "../src/components/main-bot/reviewModel.js";

const sample: BugInput = {
  source: "description", evidence: "Total shows 10", steps: "Select price 7\nEnter quantity 3", expected: "Total 21",
  head: "current", tree: "revision-one", checkoutId: "worktree-a",
};
const result = reproductionDraft(sample);
for (const field of ["Total shows 10", "Select price 7", "Enter quantity 3", "Total 21", "revision-one", "worktree-a"]) {
  if (!result.includes(field)) throw new Error("Missing input or worktree context");
}
const log = reproductionDraft({ ...sample, source: "log", evidence: "TOKEN=private\nAuthorization: Bearer private\nAssertionError: 10" });
if (log.includes("private") || !log.includes("AssertionError")) throw new Error("Unexpected log redaction");
const empty = { ...sample, steps: "", evidence: "", expected: "" };
if (reproductionDraft(empty)) throw new Error("No evidence provided");
if (!reproductionDraft({ ...empty, screenshot: "cart.png" }).includes("cart.png")) throw new Error("Screenshot missing");
const annotation = reproductionDraft({ ...empty, pageAnnotation: "观察到  Total 10\n预期  Total 21\n复现说明  price 7" });
for (const value of ["Total 10", "Total 21", "price 7"]) {
  if (!annotation.includes(value)) throw new Error("Annotation context missing");
}

const failure: ReviewCheck = {
  id: "one", status: "failed", tree: "before", head: "a", stale: true, path: "order.test.cjs",
  command: "node --test order.test.cjs", blob: "test", summary: "10 != 21", previous_failure_id: "", created_at: "",
};
const pass = { ...failure, status: "passed", id: "two", previous_failure_id: "one", stale: false, tree: "after" };
if (matchingRegression([pass, failure], "after", "a").length !== 1) throw new Error("Missing before/after pair");
for (const mismatch of [{ status: "timeout" }, { tree: "old" }, { head: "different" }, { blob: "changed" },
  { command: "other" }, { path: "other" }, { stale: true }, { previous_failure_id: "" }]) {
  if (matchingRegression([{ ...pass, ...mismatch }, failure], "after", "a").length) throw new Error("False regression match");
}
const objective = analysisObjective({ ...sample, source: "log", evidence: "TOKEN=private\nError: 10", screenshot: "order.png" });
if (objective.includes("private") || !objective.includes("Error: 10") || !objective.includes("order.png")) {
  throw new Error("The analysis must use only the selected, sanitized material");
}
const advice = {
  kind: "bug" as const, head: sample.head, tree: sample.tree, version: "1", artifact_ref: { ref: "advice.json" },
  advice: { steps: ["Confirm total on checkout"], questions: ["Tax included?"], tests: ["Three items equal 21"] },
};
const analyzed = reproductionDraft(sample, advice);
for (const field of ["Confirm total on checkout", "Tax included?", "Three items equal 21", "advice.json"]) {
  if (!analyzed.includes(field)) throw new Error("Missing analysis evidence");
}
if (reproductionDraft(sample, { ...advice, tree: "stale" })) throw new Error("Stale steps accepted");
console.log("bugReproduction.test.ts OK");
