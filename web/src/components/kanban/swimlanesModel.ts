// Pure deterministic swimlane grouping model for BoardWorkbench (Design 219 §4.4).
import type { Task } from "../../api/types";

export type BoardSwimlaneMode = "none" | "work_type" | "iteration";

export interface SwimlaneBucket {
  id: string;
  title: string;
  tasks: Task[];
}

function inferClientWorkType(task: Task): string {
  if (task.work_type) return task.work_type;
  const contract = task.contract;
  if (contract?.fix_of) return "bugfix";
  const id = (task.id || "").toUpperCase();
  if (id.startsWith("BUG-") || id.startsWith("FIX-")) return "bugfix";
  if (id.startsWith("PRD-") || id.startsWith("TASK-PRD-") || task.is_parent) return "prd";
  if (id.startsWith("TRIAGE-") || id.startsWith("AUDIT-")) return "triage";
  if (id.startsWith("REFACTOR-")) return "refactor";
  return "feat";
}

const WORK_TYPE_ORDER: Record<string, { rank: number; label: string }> = {
  bugfix: { rank: 0, label: "Bugfix / Urgent" },
  prd: { rank: 1, label: "PRD Iterations" },
  feat: { rank: 2, label: "Features" },
  refactor: { rank: 3, label: "Refactors" },
  triage: { rank: 4, label: "Triage / Audits" },
};

export function groupTasksIntoSwimlanes(tasks: Task[], mode: BoardSwimlaneMode): SwimlaneBucket[] {
  if (mode === "none") return [{ id: "all", title: "All", tasks }];
  const map = new Map<string, Task[]>();
  for (const task of tasks) {
    const key = mode === "work_type"
      ? inferClientWorkType(task)
      : String(
          task.contract?.campaign
          || task.contract?.feature_id
          || task.task_card?.execution?.workflow_run_id
          || "standalone",
        );
    map.set(key, [...(map.get(key) || []), task]);
  }
  const entries = [...map.entries()];
  if (mode === "work_type") {
    entries.sort(([a], [b]) => (WORK_TYPE_ORDER[a]?.rank ?? 99) - (WORK_TYPE_ORDER[b]?.rank ?? 99));
    return entries.map(([id, items]) => ({
      id,
      title: WORK_TYPE_ORDER[id]?.label || id,
      tasks: items,
    }));
  }
  entries.sort(([a], [b]) => a.localeCompare(b));
  return entries.map(([id, items]) => ({
    id,
    title: id === "standalone" ? "Standalone / Unscoped" : id,
    tasks: items,
  }));
}
