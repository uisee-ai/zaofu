import { useEffect, useState } from "react";
import { getReportHistory, type ArchivedReport } from "../../api/client";
import { LoadingStatus } from "../common/LoadingStatus";
import { label, matches, when } from "./scheduleModel";

type Props = { project: string; zh: boolean; search: string; window: { since?: string; until?: string }; status: string };

export function ReportHistory({ project, zh, search, window, status }: Props) {
  const [expanded, expand] = useState(false);
  const [attempt, retry] = useState(0);
  const [rows, setRows] = useState<ArchivedReport[] | null>();
  useEffect(() => {
    if (!expanded) return;
    const controller = new AbortController();
    setRows(undefined);
    void getReportHistory(project, controller.signal)
      .then(({ runs }) => {
        if (!controller.signal.aborted) setRows(runs);
      })
      .catch(() => {
        if (!controller.signal.aborted) setRows(null);
      });
    return () => controller.abort();
  }, [expanded, project, attempt]);

  const visible = rows?.filter(
    (r) =>
      (!status || r.status === status) &&
      (!window.since || Date.parse(r.at) >= Date.parse(window.since)) &&
      (!window.until || Date.parse(r.at) < Date.parse(window.until)) &&
      matches(search, label(r.automation_id, zh), r.automation_id, r.run_id, r.event_id),
  );
  return (
    <details className="sc-archive" onToggle={(e) => expand(e.currentTarget.open)}>
      <summary>{zh ? "历史报告 · 近 14 天" : "Earlier reports · last 14 days"}</summary>
      {expanded && (
        <>
          <small>{zh ? "仅展示来自自动化以外的历史报告。" : "Saved records from outside Automations."}</small>
          {rows === null ? (
            <div role="alert" className="sc-alert">
              {zh ? "历史报告加载失败" : "Could not load earlier reports"}
              <button onClick={() => retry(attempt + 1)}>{zh ? "重试" : "Retry"}</button>
            </div>
          ) : !visible ? (
            <LoadingStatus>{zh ? "正在加载历史报告…" : "Loading earlier reports…"}</LoadingStatus>
          ) : visible.length ? (
            visible.map((r) => (
              <details key={r.run_id}>
                <summary>
                  <strong>{label(r.automation_id, zh)}</strong> · {when(r.at)}{" "}
                  <span className="sc-badge" data-status={r.status}>{label(r.status, zh)}</span>
                </summary>
                {r.outputs.map((o, index) => <p key={index}>{o.window && o.window + " · "}{o.summary}</p>)}
                {r.failure_reason && <p>{r.failure_reason}</p>}
                <small>{r.run_id} · {r.event_id}</small>
              </details>
            ))
          ) : (
            <p>{zh ? "没有符合条件的历史报告" : "No matching reports"}</p>
          )}
        </>
      )}
    </details>
  );
}
