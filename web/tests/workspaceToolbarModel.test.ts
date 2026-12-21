import { connectionStatusView } from "../src/components/workspace/workspaceToolbarModel.js";
import type { Snapshot } from "../src/api/types.js";

const active = {
  activeProjectId: "demo", error: null, liveState: "live" as const, snapshot: null, snapshotRequired: true,
};
function expectState(change: Partial<Parameters<typeof connectionStatusView>[0]>, label: string) {
  const result = connectionStatusView({ ...active, ...change });
  if (result.label !== label) throw new Error("Expected " + label + ", received " + result.label);
}

expectState({}, "snapshot pending");
expectState({snapshotRequired:false}, "Workspace connected");
expectState({snapshot: {runtime:{}} as Snapshot}, "Workspace connected");
expectState({snapshotRequired:false, liveState:"connecting"}, "stream pending");
expectState({liveState:"reconnecting"}, "Reconnecting");
expectState({liveState:"degraded"}, "Interrupted");
expectState({liveState:"live", error:"failed"}, "degraded");
expectState({setupRequired:true}, "Project needs initialization");
expectState({activeProjectId:""}, "no project");
expectState({archived:true, liveState:"reconnecting"}, "archived");
expectState({snapshot: {runtime:{runtime_state:"archived"}} as unknown as Snapshot}, "archived");
console.log("Workspace toolbar and connection checks passed");
