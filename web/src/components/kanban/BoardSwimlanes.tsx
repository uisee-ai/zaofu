// Optional Board swimlanes for small-focus views (<= 30 active cards) — Design 219 §4.4.
import type { CSSProperties, PointerEvent } from "react";
import type { Task } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { BOARD_COLUMNS, taskColumn } from "./board";
import type { BoardColumnId } from "./board";
import { BoardColumn } from "./BoardColumn";
import { groupTasksIntoSwimlanes } from "./swimlanesModel";
import type { BoardSwimlaneMode } from "./swimlanesModel";

export type { BoardSwimlaneMode, SwimlaneBucket } from "./swimlanesModel";
export { groupTasksIntoSwimlanes } from "./swimlanesModel";

export function BoardSwimlanes({
  projectId,
  tasks,
  mode,
  selectedTaskId,
  dragTaskId,
  onPointerDown,
  onSelect,
  onNewTask,
  onArchiveVerified,
  onPointerCancel,
  onPointerMove,
  onPointerUp,
}: {
  projectId?: string;
  tasks: Task[];
  mode: BoardSwimlaneMode;
  selectedTaskId: string | null;
  dragTaskId: string;
  onPointerDown: (event: PointerEvent<HTMLElement>, taskId: string) => void;
  onSelect: (taskId: string) => void;
  onNewTask: () => void;
  onArchiveVerified?: () => void;
  onPointerCancel: (event: PointerEvent<HTMLElement>) => void;
  onPointerMove: (event: PointerEvent<HTMLElement>) => void;
  onPointerUp: (event: PointerEvent<HTMLElement>) => void;
}) {
  const { t } = useUiPreferences();
  const lanes = groupTasksIntoSwimlanes(tasks, mode);

  return (
    <div
      className="board-swimlanes"
      onPointerCancel={onPointerCancel}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
    >
      {lanes.map((lane) => {
        const byColumn = Object.fromEntries(
          BOARD_COLUMNS.map((c) => [c.id, [] as Task[]]),
        ) as Record<BoardColumnId, Task[]>;
        for (const task of lane.tasks) {
          byColumn[taskColumn(task)].push(task);
        }
        return (
          <section key={lane.id} className="board-swimlane-group" data-swimlane-id={lane.id}>
            {mode !== "none" && (
              <div className="notice" data-testid={`swimlane-header-${lane.id}`}>
                <strong>{t(lane.title)}</strong> <span className="muted">({lane.tasks.length})</span>
              </div>
            )}
            <div
              className="board-grid"
              style={{ "--board-column-count": BOARD_COLUMNS.length } as CSSProperties}
            >
              {BOARD_COLUMNS.map((column) => (
                <BoardColumn
                  key={`${lane.id}:${column.id}`}
                  projectId={projectId}
                  column={column}
                  tasks={byColumn[column.id]}
                  selectedTaskId={selectedTaskId}
                  dragTaskId={dragTaskId}
                  onPointerDown={onPointerDown}
                  onSelect={onSelect}
                  onNewTask={onNewTask}
                  onArchiveVerified={column.id === "done" ? onArchiveVerified : undefined}
                />
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}
