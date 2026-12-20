import { useEffect, useId, useState, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotRenderedTurn } from "./types";
import { responseStatus, showResponseActivity } from "./responseStatus";
import "./ResponseActivity.css";

export function ResponseActivity({ turn, children }: { turn: MainBotRenderedTurn; children: ReactNode }) {
  const { t } = useUiPreferences();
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
  const latest = active && !expanded ? turn.parts.at(-1) : undefined;
  const operation = latest && (/think|reason/.test(latest.kind) ? t("Thinking")
    : latest.command || latest.file_path || latest.summary || latest.title || latest.tool_name);

  const status = <>
    {tone !== "settled" && <i aria-hidden="true" />}
    <span role="status">{t(label)}</span>
    {elapsed && <span>{tone === "settled" ? " " : " · "}{elapsed}</span>}
    {hasDetails && <ChevronRight size={14} aria-hidden="true" />}
  </>;
  return (
    <div className={`mb-response is-${tone}`} data-testid="mb-response">
      {hasDetails ? (
        <button type="button" className="mb-response-line" data-testid="mb-response-toggle"
          aria-expanded={expanded} aria-controls={details} onClick={() => setExpanded(open => !open)}>
          {status}
        </button>
      ) : <div className="mb-response-line">{status}</div>}
      {operation && <div className="mb-response-latest" data-testid="mb-response-latest" title={operation}>
        {operation}
      </div>}
      {hasDetails && <div id={details} hidden={!expanded}>
        {expanded && children}
      </div>}
    </div>
  );
}
