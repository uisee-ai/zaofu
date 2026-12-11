import { Plus } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
// Kanban 列容器 —— 从 App.tsx BoardWorkbench 抽出(WEB-KANBAN-EXTRACT slice 4,docs/design/67 §4.1)。
// 纯展示:列头 + task-list 渲染 TaskCard;拖拽 handler 由 BoardWorkbench 作 props 传入,
// commit 仍走 gate(doc 31)。本组件不持 truth、不做转换判断。
import type { PointerEvent } from "react";
import type { Task } from "../../api/types";
import type { BoardColumnConfig } from "./board";
import { TaskCard } from "./TaskCard";

export function BoardColumn({
  projectId,
  column,
  tasks,
  selectedTaskId,
  dragTaskId,
  onPointerDown,
  onSelect,
  onNewTask,
  onArchiveVerified,
}: {
  projectId?: string;
  column: BoardColumnConfig;
  tasks: Task[];
  selectedTaskId: string | null;
  dragTaskId: string;
  onPointerDown: (event: PointerEvent<HTMLElement>, taskId: string) => void;
  onSelect: (taskId: string) => void;
  onNewTask: () => void;
  onArchiveVerified?: () => void;
}) {
  const { t } = useUiPreferences();
  return (
    <section
      aria-label={`${column.title} column`}
      className={`board-column status-${column.id} tone-${column.tone} ${
        tasks.length ? "has-tasks" : "is-empty"
      } ${dragTaskId ? "drop-ready" : ""}`}
      data-column-id={column.id}
      data-task-count={tasks.length}
    >
      <div className="column-header">
        <span className="column-title">
          <span className="column-accent-dot" aria-hidden="true" />
          <h3>{t(column.title)}</h3>
        </span>
        <span className="count">{tasks.length}</span>
        {column.id === "done" && tasks.length > 0 && onArchiveVerified && (
          <button
            className="workbench-control"
            type="button"
            data-testid="archive-all-verified"
            onClick={onArchiveVerified}
          >
            {t("Archive All Verified")}
          </button>
        )}
        <button className="column-add" type="button" aria-label={`${t("New task")} · ${t(column.title)}`} onClick={onNewTask}><Plus size={14} aria-hidden="true" /></button>
      </div>
      <div className="task-list">
        {tasks.map((task) => (
          <TaskCard
            key={task.id}
            projectId={projectId}
            task={task}
            selected={task.id === selectedTaskId}
            dragging={task.id === dragTaskId}
            onPointerDown={onPointerDown}
            onSelect={onSelect}
          />
        ))}
        <button className="board-add-task" type="button" onClick={onNewTask}><Plus size={14} aria-hidden="true" />{t("Add task")}</button>
      </div>
    </section>
  );
}
