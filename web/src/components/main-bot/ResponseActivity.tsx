import { useEffect, useId, useState, type ReactNode } from "react";
import { Brain, ChevronRight } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotRenderedTurn } from "./types";
import { recoveredCalls, responseStatus, runningActions, showResponseActivity } from "./responseStatus";
import { ResponseSteps } from "./ResponseSteps";
import "./ResponseActivity.css";

export function ResponseActivity({ turn }: { turn: MainBotRenderedTurn }) {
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
  const running = runningActions(turn);
  const commands = turn.parts.filter(part => part.command).length;
  const recovered = recoveredCalls(turn.parts);
  const failedParts = turn.parts.filter(part => part.status === "failed" && !recovered.has(part));
  const failed = failedParts.length;
  const pastAttempts = turn.state === "completed" && failedParts.every(part =>
    part.tool_name === "read_skill" || part.tool_name === "project_shell");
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
        {timestamp && <time dateTime={turn.endedAt}>{timestamp}</time>}
      </div>
      <div id={details} hidden={!active && !expanded} className="mb-response-process">
        {expanded && (commands > 1 || failed > 0 || recovered.size > 0) && <div className="mb-command-count">
          {commands > 1 && t("{count} commands").replace("{count}", String(commands))}
          {failed > 0 && <span className="mb-action-failed">{(commands > 1 ? " · " : "") +
            (pastAttempts ? t("Response completed with {count} failed attempts").replace("{count}", String(failed))
              : failed === 1 ? t("1 action failed") : t("{count} actions failed").replace("{count}", String(failed)))}</span>}
          {recovered.size > 0 && <span className="mb-retried">
            {(failed || commands > 1 ? " · " : "") + t("{count} succeeded on retry").replace("{count}", String(recovered.size))}
          </span>}
        </div>}
        {(active || expanded) && <ResponseSteps turn={turn} running={running} />}
        {active && !turn.content && (!running.length || quiet) && (
          <div className="mb-response-latest" data-testid="mb-response-latest" aria-live={quiet ? "off" : "polite"}>
            {!running.length && <><Brain size={16} aria-hidden /><span>{t("Thinking")}</span></>}
            {quiet && <small>{t("Last update {seconds}s ago").replace("{seconds}", String(Math.floor((now - last) / 1000)))}</small>}
          </div>
        )}
      </div>
    </div>
  );
}
