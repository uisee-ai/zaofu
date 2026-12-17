import { useEffect, useRef, useState } from "react";
import { Activity, ChartNoAxesColumn, MoreHorizontal, PlayCircle, Settings2, Wrench } from "lucide-react";
import { useTeamText } from "../main-bot/useAgentTeam";

type Destination = "attention" | "reports" | "workflow" | "diagnostics" | "settings";

export function ChannelMore({ open }: { open: (destination: Destination) => void }) {
  const l = useTeamText();
  const [expanded, setExpanded] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const label = l("更多", "More");
  useEffect(() => {
    if (!expanded) return;
    function outside(event: Event) {
      if (!root.current?.contains(event.target as Node)) setExpanded(false);
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [expanded]);
  const items = [
    ["attention", Activity, l("活动", "Activity")],
    ["workflow", PlayCircle, l("工作流", "Workflow")],
    ["reports", ChartNoAxesColumn, l("报告", "Reports")],
    ["diagnostics", Wrench, l("高级诊断", "Diagnostics")],
    ["settings", Settings2, l("频道设置", "Channel settings")],
  ] as const;
  return <div className="channel-more" ref={root} onKeyDown={event => {
    if (expanded && event.key === "Escape") {
      event.stopPropagation();
      setExpanded(false);
      trigger.current?.focus();
    }
  }}>
    <button type="button" ref={trigger} className="channel-tool-button" aria-expanded={expanded}
      title={label} data-testid="channel-more" onClick={() => setExpanded(!expanded)}>
      <MoreHorizontal size={18} />
    </button>
    {expanded && <div className="channel-more-options" role="group" aria-label={label}>
      {items.map(([key, Icon, title]) => <button type="button" key={key} data-testid={"channel-more-" + key}
        onClick={() => {
          setExpanded(false);
          trigger.current?.focus();
          open(key);
        }}>
        <Icon size={15} />{title}
      </button>)}
    </div>}
  </div>;
}
