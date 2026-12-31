import { useState, type ComponentProps } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import { OrchestratorRoute } from "../../app/lazyRoutes";

type Props = Omit<ComponentProps<typeof OrchestratorRoute>, "visible" | "panelMode" | "onPanelModeChange" | "taskThread">;

export function TaskConversation({ defer, ...props }: Props & { defer: boolean }) {
  const { t } = useUiPreferences();
  const [opened, setOpened] = useState(false);
  // Keep chat accessible during a slow task read without racing two replays.
  if (defer && !opened && !props.focusSignal) return <div className="reader-conversation">
    <button type="button" className="workbench-control" onClick={() => setOpened(true)}>
      {t("Task conversation")}
    </button>
  </div>;
  return <div className="reader-conversation">
    <OrchestratorRoute {...props} visible panelMode="docked"
      taskThread={`task:${props.context.taskId}`} onPanelModeChange={() => {}} />
  </div>;
}
