import { useUiPreferences } from "../../app/UiPreferences";
import "../../styles/20-loop-timeline.css";
import { useMemo, useState } from "react";
import { Activity, ChevronDown, ChevronRight, Clock3, Layers3 } from "lucide-react";

import type { LoopViewProjection } from "../../api/types";
import { loopClock } from "./loopClock";
import { LoopAttemptDrawer } from "./LoopAttemptDrawer";
import { LoopPlanComparison } from "./LoopPlanComparison";
import { attemptRange, durationLabel, selectedAttemptIndices, timelineAttemptKey, timelineModel, timelineSegments, timelineTaskKey } from "./loopTimelineModel";

export function LoopTimeline({ view, cursor, openTask, onOpenTask }: {
  cursor?: number;
  view: LoopViewProjection; openTask: string | null; onOpenTask: (key: string | null) => void;
}) {
  const { language, preferences } = useUiPreferences();
  const zh = language === "zh-CN";
  const local = useMemo(() => loopClock(preferences), [preferences]);
  const [compressed, setCompressed] = useState(false);
  const [selection, setSelection] = useState<{ task: string; keys: string[] } | null>(null);
  const tasks = useMemo(() => (view.timeline?.tasks ?? view.tasks).map((task) => ({
    ...task,
    attempts: [...task.attempts.map((attempt) => ({ ...attempt, record_kind: "attempt" as const })),
      ...(task.signals ?? []).map((signal) => ({
        attempt_id: `event:${signal.seq}`, record_kind: "signal" as const,
        started_ts: signal.ts, role: "", terminal: { type: signal.type, ts: signal.ts, seq: signal.seq, reason: signal.reason },
        open: false, counted: false, orphan: true,
      }))],
  })), [view]);
  const model = useMemo(() => timelineModel(tasks, view.run.last_ts, compressed), [tasks, view.run.last_ts, compressed]);
  const rows = useMemo(() => model ? tasks.map((task) => timelineSegments(task, model)) : [], [tasks, model]);
  const attempts = view.timeline?.attempt_count ?? view.tasks.reduce((count, task) => count + task.attempts.length, 0);
  const failures = view.timeline?.failed_attempt_count ?? view.tasks.reduce((count, task) => count + task.fails, 0);
  const timestamp = (value: number) => new Date(value).toISOString();
  const position = model && cursor != null && cursor >= model.start && cursor <= model.observed
    ? model.at(cursor) : undefined;

  return <section className="loop-timeline" aria-label="Loop timeline" data-testid="loop-timeline">
    <header className="loop-timeline-header">
      <div className="loop-timeline-title"><Activity size={17} aria-hidden="true" /><div>
        <h3>{zh ? "任务时间线" : "Loop timeline"}</h3><p>{zh ? "实际执行" : "Actual execution"} · {local.zone}</p>
      </div></div>
      <div className="loop-timeline-stats">
        {model ? <span title="Time between the earliest displayed record and the last observed activity"><Clock3 size={14} />{zh ? "观测时长" : "Observed span"} <strong>{durationLabel(model.observed - model.start)}</strong></span> : null}
        <span title={view.timeline ? "Only identity-bound starts observed in this run; history may be incomplete" : "Legacy records may include auxiliary events"}><Layers3 size={14} />{view.timeline ? (zh ? "已观测尝试" : "Observed attempts") : (zh ? "历史记录" : "Legacy records")} <strong>{attempts}</strong></span>
        {failures > 0 ? <span className="loop-timeline-failures">{view.timeline ? (zh ? "失败尝试" : "Failed attempts") : (zh ? "失败记录" : "Failed records")} <strong>{failures}</strong></span> : null}
        {view.timeline ? <span>{zh ? "其他事件" : "Other events"} <strong>{view.timeline.signal_count}</strong></span> : null}
      </div>
    </header>
    <LoopPlanComparison view={view} />
    {model ? <>
      <div className="loop-timeline-toolbar">
        <span>{local.day(model.start)}{local.day(model.observed) !== local.day(model.start) ? ` – ${local.day(model.observed)}` : ""}</span>
        <div className="loop-timeline-mode" role="group" aria-label="Time scale">
          <button type="button" aria-pressed={!compressed} onClick={() => setCompressed(false)}>{zh ? "实际时间" : "Real time"}</button>
          <button type="button" aria-pressed={compressed} onClick={() => setCompressed(true)}>{zh ? "压缩间隔" : "Compress gaps"}</button>
        </div>
      </div>
      <div className="loop-timeline-scroll" tabIndex={0} aria-label="Task execution timeline">
        <div className="loop-timeline-grid">
          <div className="loop-timeline-axis-row">
            <div className="loop-timeline-column-heading">{zh ? "任务 / 尝试" : "Task / attempts"}</div>
            <div className="loop-v2-timeline-axis" data-testid="loop-time-axis">
              {position != null && <i className="loop-cursor-head" style={{ left: `${position}%` }} aria-hidden="true" />}
              {model.ticks.map((tick) => <span key={tick.x} style={{ left: `${tick.x}%` }}
                data-edge={tick.x < 1 ? "start" : tick.x > 95 ? "end" : undefined} title={timestamp(tick.time)}>
                {model.end - model.start > 86400000 ? `${local.day(tick.time).slice(8, 10)} ` : ""}{local.short(tick.time)}
              </span>)}
            </div>
          </div>
          {tasks.map((task, index) => {
            const taskKey = timelineTaskKey(task);
            const opened = openTask === taskKey;
            const selectedIndices = opened && selection?.task === taskKey ? selectedAttemptIndices(task, selection.keys) : undefined;
            const row = rows[index];
            return <div className={`loop-v2-timeline-task ${opened ? "is-expanded" : ""}`}
              key={taskKey} id={`loop-row-${encodeURIComponent(taskKey)}`} data-testid="loop-task-row">
              <div className="loop-timeline-task-heading">
                <button type="button" className="loop-timeline-task-button" aria-expanded={opened}
                  onClick={() => { setSelection(null); onOpenTask(opened ? null : taskKey); }}>
                  {opened ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  <span><span className="loop-v2-timeline-label" title={task.id}>{task.id}</span>
                    <span className="loop-v2-timeline-meta">{task.stage_id ? `${task.stage_id} · ` : ""}{task.counted} {view.timeline ? (zh ? "次有效尝试" : "observed attempts") : (zh ? "条历史记录" : "legacy records")}{task.fails ? ` · ${task.fails} ${zh ? "次失败" : "failed"}` : ""}{task.signals?.length ? ` · ${task.signals.length} ${zh ? "个其他事件" : "other events"}` : ""}</span>
                  </span>
                </button>
              </div>
              <div className="loop-v2-timeline-track" style={{ height: Math.max(48, row.lanes * 24 + 14) }}>
                {model.ticks.map((tick) => <span key={tick.x} className="loop-timeline-gridline" style={{ left: `${tick.x}%` }} />)}
                {model.gaps.map((gap) => <span key={gap.left} className="loop-timeline-gap"
                  style={{ left: `${gap.left}%`, width: `${gap.width}%` }} title={`${durationLabel(gap.duration)} gap compressed`} />)}
                {position != null && <i className="loop-cursor" style={{ left: `${position}%` }} aria-hidden="true" />}
                <span className="loop-timeline-observed" style={{ left: `${model.at(model.observed)}%` }} aria-hidden="true" />
                {row.segments.map((segment) => {
                  const first = task.attempts[segment.indices[0]];
                  const range = attemptRange(first, model.observed);
                  const group = segment.indices.length > 1;
                  const label = group ? `${segment.indices.length} records · select to inspect`
                    : `${first.record_kind === "signal" ? "Unpaired event" : `Attempt ${segment.indices[0] + 1}`} · ${first.role || "Role unknown"} · ${range.known ? durationLabel(range.end - range.start) : "Duration unknown"} · ${first.terminal?.type || (first.counted ? "Open at last observation" : "Superseded")}`;
                  const point = segment.point || segment.right - segment.left < 0.8;
                  return <button key={segment.indices[0]} type="button" data-testid="loop-seg"
                    className={`loop-timeline-segment is-${segment.state} ${point ? "is-point" : ""} ${group ? "is-group" : ""}`}
                    style={{ left: `${segment.left}%`, width: point ? (group ? 40 : 16) : `${segment.right - segment.left}%`, top: 8 + segment.lane * 24 }}
                    aria-label={label} title={label} aria-pressed={Boolean(selectedIndices && selectedIndices.length === segment.indices.length && selectedIndices.every((value, offset) => value === segment.indices[offset]))}
                    onClick={() => { setSelection({ task: taskKey, keys: segment.indices.map((item) => timelineAttemptKey(task.attempts[item])) }); onOpenTask(taskKey); }}>
                    <span className="loop-timeline-segment-fill" />
                    <span className="loop-timeline-segment-text">{group ? `×${segment.indices.length}` : !point && segment.right - segment.left > 9 ? (first.terminal ? durationLabel(range.end - range.start) : (zh ? "无终态" : "Open")) : ""}</span>
                  </button>;
                })}
              </div>
              {opened ? <LoopAttemptDrawer key={`${index}:${selectedIndices?.join(",") ?? "all"}`} task={task}
                indices={selectedIndices} observed={model.observed} onShowAll={() => setSelection(null)} /> : null}
            </div>;
          })}
          <div className="loop-timeline-end-row"><span>{compressed ? (zh ? "压缩时间" : "Compressed scale") : (zh ? "实际时间" : "Linear time scale")}</span>
            <span>{view.run.latched ? (zh ? "结束" : "End") : (zh ? "最后观测" : "Last observed")} · {local.short(model.observed)} · {local.zone}</span>
          </div>
        </div>
      </div>
      <footer className="loop-timeline-footer">
        <div className="loop-timeline-legend"><span><i className="is-done" />{zh ? "已完成" : "Completed"}</span><span><i className="is-open" />{zh ? "无终态" : "Open"}</span>
          <span><i className="is-fail" />{zh ? "失败" : "Failed"}</span><span><i className="is-uncounted" />{zh ? "其他事件或已替代" : "Other event / superseded"}</span><span>{zh ? "×N 合并记录" : "×N Grouped records"}</span></div>
        <details><summary>{zh ? "时间线说明" : "About this timeline"}</summary><p>{zh ? <>{view.timeline ? "仅统计有明确尝试编号及开始记录的执行，其他事件单独保留。记录可能不完整。" : "部分旧记录无法确认为尝试。"}无终态只代表没有观测到结束记录。短事件或时长未知的事件以点表示，可展开合并记录查看详情。{compressed ? "超过 30 分钟的无执行区间已压缩。" : "当前保留完整等待时间。"}</> : <>{view.timeline ? "Attempts require an observed start with an explicit attempt ID. Other events are retained separately; the observation may be incomplete." : "Legacy records cannot all be confirmed as attempts."} Open means no terminal result was observed; it does not confirm the worker is running. Points represent short events or unknown durations. Striped groups preserve individual records in their details.{compressed ? " Gaps over 30 minutes with no recorded execution are compressed." : " Waiting time remains visible on the linear scale."}</>}</p></details>
      </footer>
    </> : <p className="loop-timeline-empty">{zh ? "本次运行没有可显示的尝试或关联事件。" : "No observed attempts or related events in this run."}</p>}
  </section>;
}
