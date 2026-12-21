import { useEffect, useId, useState, type ReactNode } from "react";
import { Brain, ChevronRight, FileSearch, Terminal } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotRenderedTurn, MainBotTurnPart } from "./types";
import { activityLabel, commandProgram, responseStatus, showResponseActivity } from "./responseStatus";
import "./ResponseActivity.css";

function LiveAction({ part, quiet }: { part?: MainBotTurnPart; quiet?: boolean }) {
  const { t } = useUiPreferences();
  if (!part || /think|reason/.test(part.kind)) {
    return <><Brain size={16} aria-hidden />{t("Thinking")}</>;
  }
  if (part.kind === "status") return <span>{t("Progress update")}</span>;
  if (part.command) {
    const program = commandProgram(part.command);
    const verb = part.status === "failed" ? t("Failed {program}")
      : part.status === "completed" ? t("Ran {program}") : quiet || ["cancelled", "unknown"].includes(part.status || "")
          ? t("Last command · {program}") : t("Running {program}");
    return <><Terminal size={16} aria-hidden />
      <span>{verb.replace("{program}", program || t("command"))}</span></>;
  }
  return <><FileSearch size={16} aria-hidden />
    <span>{part.file_path || t(activityLabel(part))}{part.status === "failed" && " · " + t("Failed")}</span></>;
}

export function ResponseActivity({ turn, children }: { turn: MainBotRenderedTurn; children: ReactNode }) {
  const { t, language } = useUiPreferences();
  const details = useId();
  const [expanded, setExpanded] = useState(false);
  const [now, setNow] = useState(Date.now);
  const { label, tone, elapsed } = responseStatus(turn, now);
  const active = tone === "active";
  useEffect(() => {
    if (!active || !turn.startedAt) return;
    const tick = () => setNow(Date.now());
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [active, turn.startedAt]);

  if (!showResponseActivity(turn)) return null;
  const hasDetails = turn.parts.length > 0;
  const latest = turn.parts.at(-1);
  const commands = turn.parts.filter(part => part.command);
  const failed = turn.parts.filter(part => part.status === "failed").length;
  const note = active && [...turn.parts].reverse().find(part => part.kind === "status");
  const last = Math.max(Date.parse(turn.startedAt || "") || 0,
    ...turn.parts.map(part => Date.parse(part.created_at || "") || 0));
  const quiet = !!last && now - last >= 20000;
  const ended = Date.parse(turn.endedAt || "");
  const timestamp = !active && Number.isFinite(ended)
    ? new Date(ended).toLocaleTimeString(language, { hour: "2-digit", minute: "2-digit", hour12: false }) : "";
  const toggle = (content: ReactNode) => (
    <button type="button" className="mb-response-line" data-testid="mb-response-toggle"
      aria-expanded={expanded} aria-controls={details} onClick={() => setExpanded(open => !open)}>
      {content}
      <ChevronRight size={14} aria-hidden />
    </button>
  );
  const separator = tone === "failed" || (tone === "stopped" && !turn.stoppedByUser) ? " · " : " ";
  const status = <span>{elapsed ? t(label) + separator + elapsed : t(label)}</span>;
  return (
    <div className={`mb-response is-${tone}`} data-testid="mb-response">
      <div className="mb-response-header">
        {hasDetails && !active ? toggle(status)
          : <div className="mb-response-line" role="status" aria-live={active ? "off" : "polite"}>{status}</div>}
        {(commands.length > 1 || failed > 0) && <span className="mb-command-count">
          {commands.length > 1 && t("{count} commands").replace("{count}", String(commands.length))}
          {failed > 0 && <strong>{(commands.length > 1 ? " · " : "") + (failed === 1 ? t("1 action failed") : t("{count} actions failed").replace("{count}", String(failed)))}</strong>}
        </span>}
        {timestamp && <time dateTime={turn.endedAt}>{timestamp}</time>}
      </div>
      {note && !expanded && <p className="mb-progress-note">{note.content}</p>}
      {active && (latest || !turn.content || quiet) && (
        <div className="mb-response-latest" data-testid="mb-response-latest">
          {latest ? toggle(<LiveAction part={latest} quiet={quiet} />) : !quiet && <LiveAction />}
          {quiet && <small>{t("Last update {seconds}s ago").replace("{seconds}", String(Math.floor((now - last) / 1000)))}</small>}
        </div>
      )}
      {hasDetails && <div id={details} hidden={!expanded}>
        {expanded && children}
      </div>}
    </div>
  );
}
