import { useState } from "react";
import type { LoopViewTask } from "../../api/types";
import { time, ms, useLabels } from "./model";
import { EvidenceLink } from "./LoopReview";

export function SignalList({ rows, params }: { rows: NonNullable<LoopViewTask["signals"]>; params: URLSearchParams }) {
  const l = useLabels();
  const [type, filter] = useState(""),
    [risk, flag] = useState(false),
    [date, day] = useState("");
  const [limit, more] = useState(40);
  const dates = new Set<string>(),
    types = new Set<string>();
  const events = rows
    .map((s) => {
      const timestamp = ms(s.ts),
        stamp = time(timestamp, "full");
      const d = stamp.split(" ")[0];
      dates.add(d);
      types.add(s.type);
      return { s, d, stamp };
    })
    .filter(
      ({ s, d }) =>
        (!type || s.type === type) &&
        (!date || date === d) &&
        (!risk || /(failed|blocked|error|timed_out|deadlettered|rejected|cancelled|warning|expired)/i.test(s.type)),
    )
    .sort((a, b) => b.s.seq - a.s.seq);
  return (
    <div className="mo-events">
      <select
        aria-label={l("事件类型", "Event type")}
        value={type}
        onChange={(e) => {
          filter(e.target.value);
          more(40);
        }}
      >
        <option value="">{l("全部类型", "All types")}</option>
        {[...types].sort().map((t) => (
          <option key={t}>{t}</option>
        ))}
      </select>
      <div className="mo-switch">
        <select
          aria-label={l("事件日期", "Event date")}
          value={date}
          onChange={(e) => {
            day(e.target.value);
            more(40);
          }}
        >
          <option value="">{l("全部日期", "All dates")}</option>
          {[...dates].sort().map((d) => (
            <option key={d}>{d}</option>
          ))}
        </select>
        <button
          aria-pressed={risk}
          onClick={() => {
            flag(!risk);
            more(40);
          }}
        >
          {l("仅异常", "Issues only")}
        </button>
        <small>
          {events.length} / {rows.length}
        </small>
      </div>
      {events.slice(0, limit).map(({ s, stamp }) => (
        <div key={s.seq} className="mo-signal">
          <small>{stamp}</small>
          {s.id ? (
            <EvidenceLink params={params} item={{ ...s, id: s.id, trace_id: s.trace_id || "" }} />
          ) : (
            <span>
              #{s.seq} · {s.type}
            </span>
          )}
          {s.reason ? (
            <small>
              {s.reason === "unpaired or auxiliary event"
                ? l("未配对或辅助事件", s.reason)
                : s.reason === "additional terminal observation"
                  ? l("额外的结束记录", s.reason)
                  : s.reason}
            </small>
          ) : null}
        </div>
      ))}
      {events.length > limit ? (
        <button className="mo-link" onClick={() => more(limit + 40)}>
          {l("加载更多", "Load more")} · {events.length - limit}
        </button>
      ) : null}
      {!events.length ? <p>{l("没有匹配事件", "No matching events")}</p> : null}
    </div>
  );
}

export function SignalTask({ task, params }: { task: LoopViewTask; params: URLSearchParams }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        {task.id}　{task.signals?.length}
      </summary>
      {open && task.signals ? <SignalList rows={task.signals} params={params} /> : null}
    </details>
  );
}
