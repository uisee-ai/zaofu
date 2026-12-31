// Exercise the standalone panel without reintroducing the retired dashboard launcher.
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { getSnapshot, getWorkspaceProjects, postAction } from "../src/api/client";
import type { Snapshot } from "../src/api/types";
import { UiPreferencesProvider } from "../src/app/UiPreferences";
import { dashboardActionAccess } from "../src/app/dashboardActionAccess";
import type { AgentPanelMode } from "../src/app/sharedTypes";
import { OrchestratorPanel } from "../src/components/orchestrator/OrchestratorPanel";
import "../src/styles.css";
import "../src/cockpit.css";
import "../src/styles/28-workbench.css";
import "../src/styles/29-workspace-shell.css";

const context = { taskId: "", traceId: "", pddId: "", fanoutId: "", stageId: "", targetRef: "", title: "" };

function PanelFixture() {
  const [mode, setMode] = useState<AgentPanelMode>("docked");
  const [id, setId] = useState(new URLSearchParams(location.search).get("project") || "");
  const [projects, setProjects] = useState<string[]>([]);
  const [snapshot, setSnapshot] = useState<Snapshot>();
  useEffect(() => {
    void getWorkspaceProjects().then(data =>
      setProjects((data.items ?? data.projects ?? []).map(row => row.project_id)));
  }, []);
  useEffect(() => {
    let disposed = false;
    void getSnapshot(id || undefined).then(value => { if (!disposed) setSnapshot(value); });
    return () => { disposed = true; };
  }, [id]);
  if (!snapshot) return null;
  const project = snapshot.project.project_id || id;
  const session = snapshot.runtime?.web_session ?? null;
  const access = dashboardActionAccess(session, !!localStorage.getItem("zf.webActionToken"));
  const accessKey = session?.mode ? JSON.stringify([session.mode, session.username, access.actionReady, 0]) : "";
  return <>
    <select aria-label="Project" value={project} onChange={event => setId(event.target.value)}>
      {projects.map(key => <option key={key}>{key}</option>)}
    </select>
    {mode !== "collapsed" && <div className={`agent-page-shell ${mode}`}>
      <OrchestratorPanel activeProjectId={project} context={context} access={access} accessKey={accessKey} snapshot={snapshot}
        actionResult={null} events={[]} focusSignal={0} panelMode={mode} visible onPanelModeChange={setMode}
        onAction={(name, payload) => postAction(name, payload, project)} onLockSession={() => {}}
        onUnlockSession={async () => ({ ok: false, status: "locked" })} onSaveToken={() => {}} />
    </div>}
  </>;
}

createRoot(document.getElementById("root")!).render(<UiPreferencesProvider><PanelFixture /></UiPreferencesProvider>);
