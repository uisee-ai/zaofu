import { connectionStatusView, toolbarMode } from "../src/components/workspace/workspaceToolbarModel.js";
import type { Snapshot } from "../src/api/types.js";

for (const page of ["chat", "channels", "settings"] as const) {
  if (toolbarMode(page) !== "quiet") throw new Error("Unexpected refresh control on " + page);
}
for (const page of ["board", "project", "task", "workflows"] as const) {
  if (toolbarMode(page) !== "refresh") throw new Error("Missing refresh control on " + page);
}
for (const page of ["traces", "behavior-loop", "observability", "delivery-trace", "runs"] as const) {
  if (toolbarMode(page) !== "monitor") throw new Error("Missing stream status on " + page);
}

const active = {
  activeProjectId: "demo", error: null, liveState: "live" as const, snapshot: null, snapshotRequired: true,
};
function expectState(change: Partial<Parameters<typeof connectionStatusView>[0]>, label: string) {
  const result = connectionStatusView({ ...active, ...change });
  if (result.label !== label) throw new Error("Expected " + label + ", received " + result.label);
}

expectState({}, "snapshot pending");
expectState({snapshotRequired:false}, "synced");
expectState({snapshot: {runtime:{}} as Snapshot}, "synced");
expectState({snapshotRequired:false, liveState:"connecting"}, "stream pending");
expectState({liveState:"reconnecting"}, "Reconnecting");
expectState({liveState:"degraded"}, "Interrupted");
expectState({liveState:"live", error:"failed"}, "degraded");
expectState({setupRequired:true}, "Project needs initialization");
expectState({activeProjectId:""}, "no project");
expectState({archived:true, liveState:"reconnecting"}, "archived");
expectState({snapshot: {runtime:{runtime_state:"archived"}} as unknown as Snapshot}, "archived");
console.log("Workspace toolbar and connection checks passed");
