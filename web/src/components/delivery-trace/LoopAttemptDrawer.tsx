import { useUiPreferences } from "../../app/UiPreferences";
import { loopClock } from "./loopClock";
import { useMemo, useState } from "react";

import type { LoopViewTask } from "../../api/types";
import { attemptRange, durationLabel } from "./loopTimelineModel";

const ATTEMPT_BATCH_SIZE = 100;

const TONE = {
  accent: "var(--brand, #4477dd)",
  err: "var(--err)",
  faint: "var(--text-tertiary, #889)",
  line: "var(--line)",
  muted: "var(--muted-foreground, #667)",
};

export function LoopAttemptDrawer({ task, indices, observed, onShowAll }: {
  task: LoopViewTask; indices?: number[]; observed: number; onShowAll: () => void;
}) {
  const { preferences, language } = useUiPreferences();
  const zh = language === "zh-CN";
  const local = useMemo(() => loopClock(preferences), [preferences]);
  const [visibleCount, setVisibleCount] = useState(ATTEMPT_BATCH_SIZE);
  const entries = (indices ?? task.attempts.map((_, index) => index)).map((index) => ({ attempt: task.attempts[index], index }));
  const attempts = entries.slice(0, visibleCount);
  const remaining = entries.length - attempts.length;
  const nextBatch = Math.min(ATTEMPT_BATCH_SIZE, remaining);

  return (
    <div
      className="loop-v2-attempt-drawer"
      data-testid="loop-attempt-drawer"
      onClick={(event) => event.stopPropagation()}
    >
      <div className="loop-v2-attempt-heading">
        <strong>{!indices ? (zh ? "执行和事件记录" : "Execution and event history")
          : !indices.length ? (zh ? "选中的记录已不可用" : "Selected records are no longer available")
          : indices.length > 1 ? (zh ? `${indices.length} 条合并记录` : `${indices.length} grouped records`)
          : task.attempts[indices[0]]?.record_kind === "signal" ? (zh ? "未配对事件" : "Unpaired event")
          : `${zh ? "尝试" : "Attempt"} #${indices[0] + 1}`}</strong>
        {indices ? <button type="button" className="loop-timeline-show-all" onClick={onShowAll}>{zh ? `查看全部 ${task.attempts.length} 条记录` : `View all ${task.attempts.length} records`}</button> : null}
      </div>
      <div className="loop-v2-attempt-count" data-testid="loop-attempt-count">
        {zh ? `显示 ${attempts.length} / ${entries.length} 条记录` : `Showing ${attempts.length} of ${entries.length} records`}
      </div>
      {attempts.map(({ attempt, index }) => {
        const range = attemptRange(attempt, observed);
        const fail = attempt.terminal?.type.endsWith(".failed");
        return (
          <div
            className="loop-v2-attempt-row"
            data-testid="loop-attempt-row"
            key={`${attempt.started_ts}:${index}`}
            style={{
              borderTop: index ? `1px solid ${TONE.line}` : undefined,
              fontSize: "var(--text-12)",
              opacity: attempt.record_kind === "signal" || attempt.counted ? 1 : 0.65,
            }}
          >
            <span style={{ fontFamily: "var(--font-mono, monospace)", color: TONE.faint }}>
              {attempt.record_kind === "signal" ? (zh ? "事件" : "Event") : `#${index + 1}${attempt.counted ? "" : (zh ? " · 已替代" : " · superseded")}${attempt.orphan ? (zh ? " · 开始时间未知" : " · unknown start") : ""}`}
            </span>
            <span style={{ color: TONE.muted }}>{attempt.role || "—"}</span>
            <span title={[attempt.started_ts, attempt.terminal?.ts].filter(Boolean).join(" → ")} style={{ color: fail ? TONE.err : attempt.open ? TONE.accent : "var(--text)" }}>
              {attempt.record_kind === "signal" ? `${local.reading(attempt.terminal?.ts || attempt.started_ts)} · ${attempt.terminal?.type || "Event"}` : <>
                {attempt.orphan ? (zh ? "开始时间未知" : "Start unknown") : local.reading(attempt.started_ts) || (zh ? "开始时间未知" : "Start unknown")}{attempt.terminal ? `–${local.reading(attempt.terminal.ts)} · ${attempt.terminal.type}` : (zh ? " · 未观测到终态" : " · OPEN at last observation")}
                <span className="loop-attempt-duration">{range.known ? durationLabel(range.end - range.start) : zh ? "时长未知" : "Duration unknown"}</span>
              </>}
              {attempt.terminal?.reason ? <span style={{ color: TONE.muted }}> · {attempt.terminal.reason}</span> : null}
            </span>
          </div>
        );
      })}
      {remaining > 0 ? (
        <button
          className="loop-v2-attempt-load-more"
          data-testid="loop-attempt-load-more"
          onClick={() => setVisibleCount((current) => Math.min(current + ATTEMPT_BATCH_SIZE, entries.length))}
          type="button"
        >
          {zh ? "加载更多" : "Load more"} ({nextBatch})
        </button>
      ) : null}
    </div>
  );
}
