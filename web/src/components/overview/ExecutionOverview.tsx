import { useMemo, useState, type CSSProperties } from "react";
import {
  ArrowUpRight, Blocks, ChartNoAxesGantt, ChevronRight, CircleCheckBig, CodeXml,
  Coins, FlaskConical, History, Inbox, List, MessageCircleQuestion, Pause, ScanEye, Users, X,
} from "lucide-react";
import type { AgentMonitoring } from "../../api/client";
import type { RecentEvent, Task } from "../../api/types";
import type { PageId } from "../../app/sharedTypes";
import { useUiPreferences } from "../../app/UiPreferences";
import { formatTime, formatTokens } from "../../lib/format";
import { WorkerDetailsDialog } from "../agent-view/AgentFleetTable";
import { currentExecutions, groupUsage, type Execution } from "../agent-view/monitorModel";
import { persistTraceFilters, writeTraceSelection } from "../traces/traceModel";

interface Props {
  data: AgentMonitoring | null;
  unavailable: string;
  roster: boolean;
  openRoster: () => void;
  tasks: Task[];
  done: number | null;
  total: number;
  events: RecentEvent[];
  eventStatus: string;
  open: (page: PageId) => void;
  openTask: (id: string) => void;
  openUsage: (stage?: string) => void;
}

const period = 30 * 60_000;
const icons = [CodeXml, FlaskConical, ScanEye, Blocks];
function stageStyle(stage: string) {
  if (/test|verif|qa/i.test(stage)) return 1;
  if (/review|crit|judge/i.test(stage)) return 2;
  if (/plan|design/i.test(stage)) return 3;
  if (/build|dev|implement/i.test(stage)) return 0;
  return 4;
}

function compact(value: number | null) {
  if (value == null) return "—";
  if (value >= 1_000_000) return `${Number((value / 1_000_000).toFixed(2))}M`;
  if (value >= 1_000) return `${Number((value / 1000).toFixed(1))}k`;
  return String(value);
}

function WorkerIcon({ entry }: { entry: Execution }) {
  const Icon = icons[stageStyle(entry.agent.parent_role || entry.agent.role_type || entry.agent.instance_id)] ?? Users;
  return <span className="ov-avatar" aria-hidden="true"><Icon size={16} /><i /></span>;
}

function WorkerDetail({ entry, task, close, open, openTask }: {
  entry: Execution; task?: Task; close: () => void; open: Props["open"]; openTask: Props["openTask"];
}) {
  const { text, t } = useUiPreferences();
  const { agent, state, taskId, rows, attempt, tokens } = entry;
  const detail = [
    [t("Provider"), [agent.backend, agent.model].filter(Boolean).join(" · ")],
    [text("overview.run"), attempt?.workflow_run_id],
    [text("monitor.operation"), attempt?.operation_id],
    [text("monitor.attempt"), attempt?.attempt_id],
    [text("overview.stage"), [...new Set(rows.map(row => row.stage_id).filter(Boolean))].join(", ") || task?.workflow_phase || task?.phase],
    [text("overview.started"), formatTime(attempt?.started_at)],
    [text("overview.waitingSince"), state === "waiting" && formatTime(attempt?.waiting_since)],
    [text("overview.heartbeat"), formatTime(agent.last_heartbeat)],
  ];
  const trace = () => {
    const traceId = task?.links?.trace || "";
    persistTraceFilters({ query: traceId ? "" : taskId || agent.instance_id, status: "all", duration: "all", role: "", backend: "" });
    writeTraceSelection(traceId);
    open("traces");
  };
  return <WorkerDetailsDialog onClose={close}>
    <section className="ov-detail">
      <div className="ov-between">
        <h2>{agent.instance_id}</h2>
        <button className="icon-button" type="button" aria-label={t("Close")} onClick={close}><X size={16} /></button>
      </div>
      <p>{text(`monitor.${state}`)} · {agent.parent_role || agent.role_type}</p>
      {taskId && <button type="button" className="ov-link" onClick={() => openTask(taskId)}>
        {taskId} {task?.title}<ArrowUpRight size={14} />
      </button>}
      {agent.needs_input_reason && <p>{agent.needs_input_reason}</p>}
      <dl>{detail.map(([key, value]) => value && <div key={String(key)}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
      <h3>{text("overview.attempt")} · {tokens === null ? "—" : formatTokens(tokens)}</h3>
      {!rows.length && <p>{text("overview.noBinding")}</p>}
      {rows.map(row => <div key={row.stage_id} className="ov-usage-row">
        <strong>{row.stage_id || text("monitor.unbound")}</strong>
        <p>{text("monitor.input")} {formatTokens(row.input_tokens)} · {text("monitor.output")} {formatTokens(row.output_tokens)}</p>
        <p>{text("monitor.cache")} {formatTokens(row.cache_read_tokens)} / {formatTokens(row.cache_creation_tokens + row.cache_creation_1h_tokens)}</p>
      </div>)}
      <button type="button" className="ov-link" onClick={trace}>{text("overview.trace")} <ArrowUpRight size={14} /></button>
    </section>
  </WorkerDetailsDialog>;
}

function Lane({ entry, task, now, timeline, select }: {
  entry: Execution; task?: Task; now: number; timeline: boolean; select: () => void;
}) {
  const { text } = useUiPreferences();
  const { agent, taskId, attempt, tokens, state } = entry;
  const stage = entry.rows[0]?.stage_id || task?.workflow_phase || task?.phase || agent.parent_role || agent.role_type;
  const begin = Date.parse(attempt?.started_at || "");
  const wait = Date.parse(attempt?.waiting_since || "");
  const waiting = state === "waiting";
  const timed = timeline && begin <= now && (!waiting || (wait >= begin && wait <= now));
  const offset = (stamp: number) => Math.max(0, 100 * (1 - (now - stamp) / period));
  const track = timed ? { "--start": `${offset(begin)}%`, "--end": `${waiting ? offset(wait) : 100}%` } as CSSProperties : undefined;
  const name = task?.title || taskId || agent.parent_role || agent.role_type;
  const context = [agent.instance_id, text(`monitor.${state}`), taskId, task?.title, stage, formatTime(attempt?.started_at),
    waiting && formatTime(attempt?.waiting_since), tokens == null ? "" : `${formatTokens(tokens)} Token`].filter(Boolean).join(" · ");
  return <button type="button" className="ov-lane" data-state={state} data-tone={stageStyle(stage || "")}
    title={context} aria-label={context} onClick={select}>
    <span className="ov-who"><WorkerIcon entry={entry} /><b>{agent.instance_id}{!timeline && agent.backend && <small>{agent.backend}</small>}</b></span>
    <span className="ov-track" data-timed={timed} style={track}>
      {timed && <span className="ov-strip" aria-hidden="true"><i />{waiting && <em />}</span>}
      <span className="ov-lane-title">{task?.title && <small>{taskId}</small>}{name}</span>
      {(waiting || !timed) && <span className="ov-status">{waiting && <Pause size={12} />}{timeline && !timed && state === "running" ? text("overview.noTiming") : text(`monitor.${state}`)}</span>}
    </span>
    <span className="ov-numeric">{compact(tokens)}<ChevronRight size={13} /></span>
  </button>;
}

export function ExecutionOverview({ data, unavailable, roster, openRoster, tasks, total, done, events, eventStatus, open, openTask, openUsage }: Props) {
  const { text, language, preferences, t } = useUiPreferences();
  const [mode, setMode] = useState<"timeline" | "list" | "events">(roster ? "list" : "timeline");
  const [selected, setSelected] = useState("");
  const usage = data?.execution_usage;
  const all = useMemo(() => data && !unavailable ? currentExecutions(data.agents, usage) : [], [data, unavailable]);
  const running = all.filter(row => row.state === "running");
  const waiting = all.filter(row => row.state === "waiting");
  const idle = all.filter(row => row.state === "idle").length;
  const unknown = all.filter(row => row.state === "unknown");
  const work = [...running, ...waiting, ...unknown];
  const first = waiting[0];
  const current = all.find(row => row.agent.instance_id === selected);
  const taskMap = useMemo(() => new Map(tasks.map(task => [task.id, task])), [tasks]);
  const stages = useMemo(() => groupUsage(usage?.groups ?? [], "stage_id"), [usage]);
  const now = Date.parse(data?.generated_at || "");
  const minutes = Math.floor((now - Date.parse(first?.attempt?.waiting_since || "")) / 60_000);
  const waitLabel = minutes >= 0 ? text("overview.elapsed").replace("{minutes}", minutes ? String(minutes) : "<1")
    : first?.agent.instance_id || text("overview.none");
  const clock = new Intl.DateTimeFormat(language, { hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    timeZone: preferences.timeZone === "system" ? undefined : preferences.timeZone });
  const hasUsage = stages.groups.length > 0;
  const visible = mode === "list" ? all : work.slice(0, 8);
  const summary = [[waiting.length, text("monitor.waiting")], [idle, text("monitor.idle")], [unknown.length, text("monitor.unknown")]]
    .filter(([n]) => n).map(pair => pair.join(" ")).join(" · ");
  return <div className="ov-work" data-testid="overview-executions">
    {!roster && <div className="ov-stats ov-paper">
      <button type="button" onClick={() => open("board")}>
        <span><CircleCheckBig />{text("overview.done")}</span>
        <strong>{done ?? "—"}{done != null && <small> / {total}</small>}</strong>
        <small>{done != null && total > 0 ? <><progress value={done} max={total} aria-label={text("overview.done")} />{Math.round(done * 100 / total)}%</> : "—"}</small>
      </button>
      <button type="button" onClick={openRoster}>
        <span><Users />{text("overview.running")}</span>
        <strong>{unavailable ? "—" : <>{running.length}<small> / {all.length}</small></>}</strong>
        <small>{unavailable ? "—" : summary || text("overview.instances")}</small>
      </button>
      <button type="button" onClick={() => waiting.length > 1 ? openRoster() : first ? setSelected(first.agent.instance_id) : open("inbox")}>
        <span><Inbox />{text("overview.review")}</span>
        <strong data-alert={Boolean(first)}>{unavailable ? "—" : waiting.length}</strong>
        <small>{unavailable ? "—" : waitLabel}</small>
      </button>
      <button type="button" onClick={() => openUsage()} title={hasUsage ? `${formatTokens(stages.total)} Token` : text("monitor.missing")}>
        <span><Coins />{text("monitor.total")}</span>
        <strong>{compact(hasUsage ? stages.total : null)}</strong><small>{text("overview.window")}</small>
      </button>
    </div>}
    <section className="ov-paper ov-activity">
      <div className="ov-between ov-pad">
        <div className="ov-inline"><h3>{text(roster ? "overview.instances" : "overview.execution")}</h3>{mode === "timeline" && <small>{text("overview.period")}</small>}</div>
        {roster ? <button type="button" className="ov-link" onClick={() => open("agents")}>{text("overview.manage")} <ArrowUpRight size={14} /></button> : <div className="ov-switch" role="group" aria-label={text("overview.execution")}>
          {([["timeline", ChartNoAxesGantt], ["list", List], ["events", History]] as const).map(([key, Icon]) =>
            <button type="button" key={key} aria-pressed={mode === key} onClick={() => setMode(key)}><Icon size={14} />{text(`overview.${key}`)}</button>)}
        </div>}
      </div>
      {mode === "events" ? <div className="ov-events">{events.length ? events.map((event, i) => {
        const info = <><time>{formatTime(event.ts)}</time><b>{String(event.type || "Event").replaceAll(".", " · ")}</b><span>{event.task_id || event.actor}</span></>;
        return event.task_id ? <button key={i} type="button" onClick={() => openTask(event.task_id!)}>{info}</button> : <div key={i}>{info}</div>;
      }) : <p>{t(eventStatus)}</p>}</div> : <>
        <div className="ov-axis"><span>{t("Agent")}</span><div>
          {mode === "timeline" && Number.isFinite(now) ? Array.from({ length: 7 }, (_, i) =>
            <span key={i}>{clock.format(now - period + i * period / 6)}</span>) : t("Task")}
        </div><span>{text("overview.attempt")}</span></div>
        {visible.length ? visible.map(entry => <Lane key={entry.agent.instance_id} entry={entry} task={taskMap.get(entry.taskId)}
          now={now} timeline={mode === "timeline"} select={() => setSelected(entry.agent.instance_id)} />)
          : <p className="ov-pad">{unavailable || text("overview.empty")}</p>}
      </>}
      <div className="ov-between ov-foot">
        <small>{unavailable ? "—" : <>{running.length} {text("monitor.running")} · {waiting.length} {text("monitor.waiting")}</>}</small>
        {mode === "events" ? <button type="button" className="ov-link" onClick={() => open("traces")}>{t("Traces")} <ArrowUpRight size={14} /></button>
          : roster ? <button type="button" className="ov-link" onClick={() => openUsage()}>{text("overview.usage")} <ArrowUpRight size={14} /></button>
          : <button type="button" className="ov-link" onClick={openRoster}>{text("overview.instances")} · {unavailable ? "—" : all.length}<ArrowUpRight size={14} /></button>}
      </div>
    </section>
    {!roster && <div className="ov-pair">
      <section className="ov-paper ov-pad">
        <div className="ov-between"><h3>{text("overview.review")}</h3>
          {waiting.length === 1 && <button className="ov-link" type="button" onClick={() => setSelected(first.agent.instance_id)}>{text("overview.inspect")} <ArrowUpRight size={14} /></button>}
        </div>
        {first ? waiting.map(item => <button key={item.agent.instance_id} type="button" className="ov-request" onClick={() => setSelected(item.agent.instance_id)}>
          <MessageCircleQuestion size={20} /><span><b>{item.agent.needs_input_reason || taskMap.get(item.taskId)?.title || text("overview.wait")}</b>
          <small>{[item.taskId, item.agent.instance_id, item.attempt?.waiting_since && formatTime(item.attempt.waiting_since)].filter(Boolean).join(" · ")}</small></span>
        </button>) : <p>{unavailable || text("overview.none")}</p>}
      </section>
      <section className="ov-paper ov-pad">
        <div className="ov-between"><h3>{text("overview.stages")}</h3>
          <button type="button" className="ov-link" onClick={() => openUsage()}>{text("overview.window")} <ArrowUpRight size={14} /></button>
        </div>
        {hasUsage ? <>
          <div className="ov-distribution" aria-hidden="true">{stages.groups.map(g => <i key={g.id} data-tone={stageStyle(g.id)} style={{ flex: g.tokens }} />)}</div>
          <div className="ov-legend">{stages.groups.slice(0, 4).map(g => <button key={g.id} type="button" data-tone={stageStyle(g.id)}
            title={`${g.id || text("monitor.unbound")} · ${formatTokens(g.tokens)}`} onClick={() => openUsage(g.id)}>
            <i /><span>{g.id || text("monitor.unbound")}</span><b>{compact(g.tokens)}</b>
          </button>)}</div>
          {stages.groups.length > 4 && <button type="button" className="ov-link" onClick={() => openUsage()}>{t("View all")} · {stages.groups.length}</button>}
        </> : <p>{unavailable || text(usage ? "monitor.missing" : "monitor.old")}</p>}
      </section>
    </div>}
    {current && <WorkerDetail entry={current} task={taskMap.get(current.taskId)} close={() => setSelected("")} open={open} openTask={openTask} />}
  </div>;
}
