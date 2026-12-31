import { useEffect, useState } from "react";
import { getEventsPage, getTaskTimeline } from "../../api/client";
import type { EventsPage, Task, TaskTimeline } from "../../api/types";
import { useTr } from "./api";

export function ExecutionHistory({ project, tasks }: { project: string; tasks: Task[] }) {
  const t = useTr();
  const [choice, select] = useState("");
  const current = tasks.find((task) => task.id === choice) ?? tasks[0];
  if (!current) return null;
  return (
    <div className="ix-stack wi-history">
      <div className="ix-row">
        <strong>{t("执行时间线", "Execution timeline")}</strong>
        {!!current.retry_count && (
          <span className="ix-tag">
            {t("重试", "Retries")} · {current.retry_count}
          </span>
        )}
      </div>
      {tasks.length > 1 && (
        <select
          aria-label={t("时间线任务", "Timeline task")}
          value={current.id}
          onChange={(e) => select(e.target.value)}
        >
          {tasks.map((task) => (
            <option key={task.id} value={task.id}>
              {task.id} · {task.title}
            </option>
          ))}
        </select>
      )}
      <Timeline key={JSON.stringify([project, current.id])} task={current} project={project} />
    </div>
  );
}

function Timeline({ project, task }: { project: string; task: Task }) {
  const t = useTr();
  const [data, set] = useState<TaskTimeline>();
  const [pages, browse] = useState<number[]>([]);
  const cursor = pages.at(-1);
  const [batch, setBatch] = useState<EventsPage>();
  const [error, fail] = useState(false);
  const [refresh, reload] = useState(0);
  const [expanded, more] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fail(false);
    if (cursor !== undefined) {
      setBatch(undefined);
      const params = new URLSearchParams({ task_id: task.id, cursor: String(cursor), limit: "50" });
      getEventsPage(params, project, true)
        .then((result) => {
          if (controller.signal.aborted) return;
          if (!Array.isArray(result.items) || result.items.some((e) => e.task_id !== task.id))
            throw Error("Task mismatch");
          setBatch(result);
        })
        .catch(() => {
          if (!controller.signal.aborted) fail(true);
        });
      return () => controller.abort();
    }
    getTaskTimeline(task.id, project, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.task_id !== task.id || !Array.isArray(result.timeline)) throw Error("Task mismatch");
        set(result);
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [task.id, task.status, task.retry_count, task.task_card?.activity?.at, project, refresh, cursor]);
  const full = cursor !== undefined;
  const labels: Record<string, string> = {
    "task.created": t("已创建任务", "Task created"),
    "task.dispatched": t("已派发任务", "Task dispatched"),
    "task.retry_requested": t("已请求重试", "Retry requested"),
    "task.assigned": t("已分配任务", "Task assigned"),
    "task.rework.requested": t("已请求返工", "Rework requested"),
    "task.done.accepted": t("任务已验收", "Task accepted"),
  };
  const events = full
    ? (batch?.items ?? [])
    : [...(data?.timeline ?? [])].sort((a, b) => (b.seq ?? 0) - (a.seq ?? 0) || (b.ts ?? "").localeCompare(a.ts ?? ""));
  return (
    <>
      <div className="ix-row">
        <small>
          {error
            ? t("暂时无法读取时间线", "Timeline unavailable")
            : (full ? batch : data)
              ? (full ? t("第 " + pages.length + " 页", "Page " + pages.length) : t("最近事件", "Recent events")) +
                " · " +
                events.length
              : t("正在读取…", "Loading…")}
        </small>
        <button className="ix-end" onClick={() => reload((n) => n + 1)}>
          {t("刷新记录", "Refresh history")}
        </button>
      </div>
      {full ? (
        <div className="ix-row">
          <button onClick={() => browse([])}>{t("返回最近事件", "Back to latest")}</button>
          <button disabled={pages.length === 1} onClick={() => browse(pages.slice(0, -1))}>
            {t("上一页", "Previous")}
          </button>
          <button
            disabled={!batch || batch.items.length < batch.limit || !batch.next_cursor || batch.next_cursor <= cursor}
            onClick={() => batch?.next_cursor && browse([...pages, batch.next_cursor])}
          >
            {t("下一页", "Next")}
          </button>
        </div>
      ) : (
        data &&
        (data.event_count > events.length || events.length >= 200) && (
          <button onClick={() => browse([0])}>
            {t("从最早事件查看全部记录", "Browse full history from the start")}
          </button>
        )
      )}
      <ol>
        {(full || expanded ? events : events.slice(0, 6)).map((event, i) => {
          const attempt = event.payload?.attempt_id ?? event.payload?.dispatch_id;
          const at = event.ts && Date.parse(event.ts);
          return (
            <li key={event.id || i}>
              <b>{labels[event.type] ?? event.type}</b>
              {labels[event.type] && <small>{event.type}</small>}
              <small>
                {[
                  at ? new Date(at).toLocaleString(t("zh-CN", "en-US")) : "",
                  event.actor,
                  typeof attempt === "string" ? attempt : "",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </small>
            </li>
          );
        })}
      </ol>
      {!full && events.length > 6 && (
        <button onClick={() => more(!expanded)}>
          {expanded ? t("收起", "Show less") : t("显示更多", "Show more") + " · " + (events.length - 6)}
        </button>
      )}
    </>
  );
}
