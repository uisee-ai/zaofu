import type { Task } from "../src/api/types";
import { BOARD_COLUMNS, BOARD_SOFT_CAP, taskColumn } from "../src/components/kanban/board.js";
import { groupTasksIntoSwimlanes } from "../src/components/kanban/swimlanesModel.js";

function assert(condition: unknown, message: string): void {
  if (!condition) throw new Error(message);
}

const mk = (id: string, status: string, workType?: string, campaign?: string): Task => ({
  id,
  title: id,
  status,
  priority: 1,
  assigned_to: "",
  retry_count: 0,
  blocked_reason: "",
  phase: null,
  created_at: "2026-12-11T00:00:00Z",
  work_type: workType,
  contract: campaign ? { campaign } : undefined,
});

// 1. Verify Design 219 §4.2 column labels and soft cap
assert(BOARD_COLUMNS.find((c) => c.id === "done")?.title === "Verified", "done column titled Verified");
assert(BOARD_COLUMNS.find((c) => c.id === "blocked")?.title === "Blocked / Needs You", "blocked column titled Blocked / Needs You");
assert(BOARD_SOFT_CAP === 30, "board soft cap is 30");
assert(taskColumn(mk("VER-1", "verified")) === "done", "verified status maps to Verified (done) column");

// 2. Verify swimlanes order Bugfix ahead of PRD/Feat
const sample = [
  mk("FEAT-1", "in_progress", "feat", "iter-a"),
  mk("PRD-1", "in_progress", "prd", "iter-a"),
  mk("BUG-1", "ready", "bugfix", "iter-b"),
];
const byType = groupTasksIntoSwimlanes(sample, "work_type");
assert(byType[0].id === "bugfix", "bugfix swimlane pinned first");
assert(byType[1].id === "prd", "prd swimlane second");
assert(byType[2].id === "feat", "feat swimlane third");

const byIter = groupTasksIntoSwimlanes(sample, "iteration");
assert(byIter.map((lane) => lane.id).join(",") === "iter-a,iter-b", "iteration swimlanes grouped cleanly");

console.log("boardSwimlanesAndArchive.test.ts OK");
