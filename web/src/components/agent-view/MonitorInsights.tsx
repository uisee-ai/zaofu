import { useMemo, useState } from "react";
import { Activity, ChevronRight, Layers3, Users } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { AgentSummary, MonitorUsage, UsageRow } from "../../api/types";
import { formatDateTime } from "../../lib/uiPreferences";
import { currentExecutions, groupUsage, liveCounts, staleFleet } from "./monitorModel";
import "./monitorInsights.css";

export type MonitorTab = "live" | "usage" | "activity";
interface Props {
  onOverview: () => void;
  tab: MonitorTab;
  select: (view: MonitorTab) => void;
  agents: AgentSummary[];
  usage?: MonitorUsage;
  uncertain: boolean;
  ready: boolean;
}

export function MonitorInsights({ onOverview, tab, select, agents, usage, uncertain, ready }: Props) {
  const { text, language } = useUiPreferences();
  const counts = liveCounts(agents);
  const stale = uncertain || staleFleet(agents);
  return <section className="monitor-insights">
    <div className="monitor-navigation" role="group" aria-label={text("monitor.live")}>
      <button type="button" onClick={onOverview}>{text("overview.home")}</button>
      {([["live", Users], ["usage", Layers3], ["activity", Activity]] as const).map(([name, Icon]) =>
        <button key={name} type="button" aria-pressed={tab === name} onClick={() => select(name)}>
          <Icon size={15} aria-hidden />{text(`monitor.${name}`)}
        </button>)}
    </div>
    {tab === "live" ? <>
      <dl className="monitor-totals">
        {(["running", "waiting", "idle", "unknown"] as const).map(key =>
          <div key={key} data-attention={key === "waiting" && counts.waiting > 0 && !stale}>
            <dt>{text(`monitor.${key}`)}</dt><dd>{!ready || stale ? "—" : counts[key].toLocaleString(language)}</dd>
          </div>)}
      </dl>
      <p className="monitor-caption">{text(stale ? "monitor.last" : "monitor.scope")}</p>
    </> : !usage ? <p className="monitor-caption">{text("monitor.old")}</p> : tab === "activity" ?
      <HeartbeatTimeline usage={usage} /> : <UsagePanel agents={agents} usage={usage} uncertain={stale} />}
  </section>;
}

export function UsagePanel({ agents, usage, uncertain, initialStage }: {
  agents: AgentSummary[]; usage: MonitorUsage; uncertain: boolean; initialStage?: string;
}) {
  const { text } = useUiPreferences();
  const [selected, setSelected] = useState("");
  const runs = useMemo(() => [...new Set(usage.groups.map(row => row.workflow_run_id))], [usage]);
  const scope = selected === "current" || runs.some(id => JSON.stringify(id) === selected) ? selected : "";
  const rows = useMemo(() => {
    if (scope === "current") return uncertain ? [] : currentExecutions(agents, usage).flatMap(item => item.rows);
    return scope ? usage.groups.filter(row => JSON.stringify(row.workflow_run_id) === scope) : usage.groups;
  }, [scope, agents, usage, uncertain]);
  return <>
    <div className="monitor-filter">
      <label>{text("monitor.choose")}
        <select value={scope} onChange={e => setSelected(e.target.value)}>
          <option value="">{text("monitor.all")}</option>
          {usage.active_attempts && <option value="current" disabled={uncertain}>{text("overview.current")}</option>}
          {runs.map(id => <option key={id} value={JSON.stringify(id)}>{id || text("monitor.unbound")}</option>)}
        </select>
      </label>
      <span>{text("monitor.window")}</span>
    </div>
    <UsageBreakdown key={scope} rows={rows} initialStage={initialStage} />
  </>;
}

function UsageBreakdown({ rows, initialStage }: { rows: UsageRow[]; initialStage?: string }) {
  const { text, language } = useUiPreferences();
  const [byAgent, setByAgent] = useState(false);
  const { total, groups } = useMemo(() => groupUsage(rows, byAgent ? "role_instance" : "stage_id"), [rows, byAgent]);
  const number = new Intl.NumberFormat(language);
  if (!rows.length) return <p className="monitor-caption" role="status">{text("monitor.missing")}</p>;
  return <>
    <div className="monitor-filter">
      <div className="monitor-total">{text("monitor.total")} <strong>{number.format(total)}</strong></div>
      <label><input type="checkbox" checked={byAgent} onChange={e => setByAgent(e.target.checked)} />{text("monitor.perAgent")}</label>
    </div>
    <p className="monitor-caption">{text("monitor.incomplete")}</p>
    {groups.map(group => <details className="monitor-stage" open={(!byAgent && group.id === initialStage) || undefined} key={JSON.stringify([byAgent, group.id])}>
      <summary>
        <ChevronRight size={14} aria-hidden />
        <strong>{group.id || text("monitor.unbound")}</strong>
        <span className="monitor-meter" aria-hidden><span style={{ width: (total ? group.tokens * 100 / total : 0) + "%" }} /></span>
        <b>{number.format(group.tokens)}</b>
        <small>{total ? (group.tokens / total).toLocaleString(language, {style: "percent", maximumFractionDigits: 1}) : "—"}</small>
      </summary>
      <div className="monitor-entries">
        {group.rows.map(row => <div className="monitor-entry" key={JSON.stringify([row.workflow_run_id, row.operation_id, row.attempt_id, row.stage_id, row.role_instance])}>
          <div><strong>{(byAgent ? row.stage_id : row.role_instance) || text("monitor.unbound")}</strong>
            <span>{row.workflow_run_id || text("monitor.unbound")} · {text("monitor.operation")} {row.operation_id || "—"} · {text("monitor.attempt")} {row.attempt_id || "—"}</span>
            <span>{text("monitor.input")} {number.format(row.input_tokens)} · {text("monitor.output")} {number.format(row.output_tokens)} · {text("monitor.cache")} {number.format(row.cache_read_tokens)} / {number.format(row.cache_creation_tokens + row.cache_creation_1h_tokens)}</span>
          </div>
          <b>{number.format(row.total_tokens)}</b>
        </div>)}
      </div>
    </details>)}
  </>;
}

function HeartbeatTimeline({ usage }: { usage: MonitorUsage }) {
  const { text, preferences } = useUiPreferences();
  const counts = usage.heartbeat_counts;
  const peak = Math.max(0, ...counts.map(value => value ?? 0));
  const [selected, setSelected] = useState<number | null>(null);
  const index = selected ?? counts.length - 1;
  const at = (offset: number) => formatDateTime(new Date(Date.parse(usage.heartbeat_start) + offset * 60000).toISOString(), preferences, true);
  const label = (offset: number) => at(offset) + " · " + (counts[offset] ?? text("monitor.noSamples"));
  return <div className="monitor-history">
    <div className="monitor-filter"><strong>{text("monitor.chart")}</strong>
      <span>{text("monitor.peak")} · {peak || "—"}</span></div>
    {peak > 0 ? <>
      <div className="monitor-samples" aria-hidden>
        {counts.map((count, i) => <span key={i} data-selected={index === i} title={label(i)}
          onPointerEnter={() => setSelected(i)} onPointerDown={() => setSelected(i)}>
          {count != null && <i style={{ height: (100 * count / peak) + "%" }} />}
        </span>)}
      </div>
      <input type="range" min={0} max={counts.length - 1} value={index} aria-label={text("monitor.chart")}
        aria-valuetext={label(index)} onChange={e => setSelected(Number(e.target.value))} />
      <div className="monitor-times"><span>{at(0)}</span><strong>{label(index)}</strong><span>{at(counts.length - 1)}</span></div>
    </> : <p role="status">{text("monitor.noSamples")}</p>}
    <p className="monitor-caption">{text("monitor.chartHint")}</p>
  </div>;
}
