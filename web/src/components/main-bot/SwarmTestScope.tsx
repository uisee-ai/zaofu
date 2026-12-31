import { useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText, type AgentTeam } from "./useAgentTeam";

type Regression = {command:string; blob:string; path:string};
type Scope = {
  writers:{name:string;checkout:string;head:string;tree:string;files:string[];test:Regression}[];
  combined?:Regression; until:number; version:string;
};

export function useTestScope(team:AgentTeam) {
  const l=useTeamText();
  const [offer,set]=useState<{spec:string;scope:Scope;request_id:string}>();
  const [loading,wait]=useState(false);
  const [error,fail]=useState("");
  const reset=()=>{set(undefined);fail("");};
  async function submit(body:Record<string,unknown>) {
    const spec=JSON.stringify(body);
    if(offer && offer.spec===spec && Date.now()<offer.scope.until*1000) {
      const {until,version}=offer.scope;
      return team.act({...body,request_id:offer.request_id,test_scope:{confirmed:true,until,version}});
    }
    const request_id=teamRequestId();
    reset();
    wait(true);
    try {
      const {scope}=await mbFetch<{scope:Scope}>(team.project,team.path,{
        method:"POST",body:{...body,action:"swarm_scope",request_id},
      });
      set({scope,spec,request_id});
    } catch(e) {
      fail(e instanceof Error ? e.message : String(e));
    } finally {wait(false);}
  }
  const scope=offer?.scope;
  const panel=error ? <small role="alert">{error}</small> : scope && <section className="zs-consent" data-testid="test-scope">
    <b>{l("首版测试授权","First revision tests")} · {l("截止","Until")} {new Date(scope.until*1000).toLocaleTimeString()}</b>
    {scope.writers.map(w=><div key={w.checkout}>
      <b>{w.name}</b> · {w.files.join(", ")}
      <code>{w.test.command}</code>
      <details><summary>{w.checkout} · {w.head.slice(0,8)}</summary>
        HEAD {w.head}<br/>tree {w.tree}<br/>blob {w.test.blob}</details>
    </div>)}
    {scope.combined && <div>{l("组合测试","Combined test")}<code>{scope.combined.command}</code>blob {scope.combined.blob}</div>}
    {l("主机将运行含成员改动的项目代码。仅在信任代码时授权，每项最多一次。返工、变更或恢复后需逐项确认。",
      "Runs project code including worker edits on this host. Only approve trusted code. Each test runs once. Changes, retries and resumes need fresh approval.")}
  </section>;
  return {submit,loading,reset,panel,offered:!!offer};
}
