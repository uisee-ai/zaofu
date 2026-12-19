import { useId, useRef, useState } from "react";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText } from "../main-bot/useAgentTeam";
import type { Board, Post } from "./SwarmBoard";
import type { Swarm } from "./ChannelSwarm";

export function SwarmControls({board,swarm,project,refresh,updateGoal,done}:{
  board:Board; swarm:Swarm; project:string; refresh:()=>Promise<void>; updateGoal?:string; done?:()=>void;
}) {
  const l=useTeamText();
  const pause=board.pause;
  const question=board.clarification;
  const members=Object.keys(board.names).filter(id=>!board.retired?.includes(id));
  const authors=members.filter(id=>![board.coordinator,board.verifier].includes(id));
  const [selected,select]=useState(authors);
  const [goal,edit]=useState(updateGoal ?? board.goal);
  const [model,choose]=useState("");
  const [member,pick]=useState(pause?.member||authors[0]);
  const [replacement,replace]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState("");
  const request=useRef<{digest:string;id:string}>();
  async function send(action:string,fields:Record<string,unknown>) {
    if(busy) return;
    const spec={action:"swarm_board_"+action,id:board.id,swarm:swarm.id,channel:swarm.channel,topic:swarm.topic,
      revision:board.revision||0,confirmed:true,...fields};
    const digest=JSON.stringify(spec);
    if(request.current?.digest!==digest) request.current={digest,id:teamRequestId()};
    setBusy(true);fail("");
    try {
      const r=await mbFetch<{ok:boolean;reason?:string}>(project,"/threads/"+encodeURIComponent(swarm.parent)+"/team",{
        method:"POST",body:{...spec,request_id:request.current.id},
      });
      if(!r.ok) throw new Error(r.reason);
      request.current=undefined;
      if(action==="change") done?.();
      choose("");
    } catch(e){fail(String(e));}
    finally {await refresh();setBusy(false);}
  }
  const canReplace=!!pause && authors.includes(pause.member);
  const modelField=<label>{l("模型 ID","Model ID")}
    <input data-testid="swarm-model" value={model} maxLength={160} onChange={e=>choose(e.target.value)}
      placeholder={board.models?.[member]||l("使用当前模型","Current model")}/></label>;
  return <div className="zs-controls">
    {error && <p role="alert">{error}</p>}
    {question ? <section className="zs-check" data-testid="swarm-clarification">
      <b>#{question.number} · {l("请确认业务规则","Decision needed")}</b><p>{question.question}</p>
      <label>{l("将答复写入完整目标","Include your decision in the full goal")}
        <textarea data-testid="swarm-goal-change" rows={5} value={goal} maxLength={600} onChange={e=>edit(e.target.value)}/></label>
      <small>{l("全部作者将按新目标重做并重新复核，原审批不转移。",
        "All authors will be replanned and reviewed. Previous approvals do not carry over.")}</small>
      <button data-testid="swarm-resolve" className="zs-send" disabled={busy||!goal.trim()||goal.length>600||goal.trim()===board.goal}
        onClick={()=>void send("change",{goal:goal.trim(),resolution:question.version})}>{l("确认规则并重新派工","Confirm and replan")}</button>
    </section> : pause ? <section data-testid="swarm-paused" className="zs-check">
      <b>@{board.names[pause.member]} · {pause.kind==="quota" ? l("额度或调用频率受限","Quota or rate limit")
        :pause.kind==="cancelled" ? l("成员已中止","Member cancelled") : l("回合中断","Turn interrupted")}</b>
      <small>{l("派工已暂停。可在限额恢复后重试，或指定同一工具可用的模型。重试不沿用审批。",
        "Dispatch paused. Retry after recovery or choose a supported model. Approvals are never reused.")}</small>
      {pause.at && pause.retry_after && <small data-testid="swarm-retry-time">
        {l("服务建议重试时间","Suggested retry time")} · {new Date(1000*(pause.at+pause.retry_after)).toLocaleString()}
      </small>}
      {modelField}
      {canReplace && <label>{l("替补名称，留空重试原成员","Replacement name, blank to retry")}
        <input data-testid="swarm-replacement" maxLength={40} value={replacement} onChange={e=>replace(e.target.value)}/></label>}
      {replacement.trim() && <small>{l("替补使用新的会话和原工作范围。未完成的工作将重新分配。",
        "Use a fresh thread and the original scope. Replan unfinished assignments.")}</small>}
      <button data-testid="swarm-recover" className="zs-send" disabled={busy}
        onClick={()=>void send("recover",{member:pause.member,turn:pause.turn,model:model.trim(),
          replace:!!replacement.trim(),name:replacement.trim()})}>{replacement.trim() ? l("确认替换并继续","Replace and continue")
            : l("确认重试","Confirm retry")}</button>
    </section> : <>
      <details open={updateGoal!==undefined || undefined} data-testid="swarm-edit">
        <summary>{l("修改目标与分工","Revise goal and assignments")}</summary>
        <label>{l("完整的新目标","Complete revised goal")}
          <textarea data-testid="swarm-goal-change" rows={4} value={goal} maxLength={600} onChange={e=>edit(e.target.value)}/></label>
        <small>{l("勾选需重做的作者。未核准的工作会自动重做，未勾选的已核准版本将保留。正在运行的旧回复不会被采纳。",
          "Replan selected and unverified work. Keep unchecked approvals. Discard late replies to the old goal.")}</small>
        {authors.map(mid=><label key={mid} className="zs-inline"><input type="checkbox" checked={selected.includes(mid)||!board.verified?.[mid]}
          disabled={!board.verified?.[mid]} onChange={e=>select(e.target.checked ? [...selected,mid]:selected.filter(m=>m!==mid))}/>
          @{board.names[mid]}</label>)}
        <button data-testid="swarm-goal-apply" className="zs-send" disabled={busy||!goal.trim()||goal.length>600||!selected.length}
          onClick={()=>void send("change",{goal:goal.trim(),affected:selected})}>{l("确认修改并重新派工","Apply and replan")}</button>
      </details>
      <details><summary>{l("成员模型","Member models")}</summary>
        <select data-testid="swarm-model-member" value={member} onChange={e=>{pick(e.target.value);choose("");}}>
          {members.map(id=><option key={id} value={id}>@{board.names[id]} · {board.models?.[id]||l("默认","Default")}</option>)}
        </select>
        {modelField}
        <small>{l("从下一次派工开始使用，保留同一成员会话。请使用当前执行工具支持的模型。",
          "Use a supported model on the next dispatch in this member's conversation.")}</small>
        <button data-testid="swarm-model-apply" disabled={busy||!model.trim()}
          onClick={()=>void send("model",{member,model:model.trim()})}>{l("确认切换","Confirm switch")}</button>
      </details>
    </>}
  </div>;
}

export function SwarmGraph({board,posts}:{board:Board;posts:Post[]}) {
  const l=useTeamText();
  const arrow=useId().replaceAll(":","");
  const count=new Map<string,number>();
  const nodes=new Set<string>();
  for(const p of posts) {
    const source=p.sender||"main";
    nodes.add(source);nodes.add(p.target);
    const k=source+" "+p.target;
    count.set(k,(count.get(k)||0)+1);
  }
  const ids=[...nodes], height=Math.max(196,ids.length*30);
  const pos=ids.map((id,i)=>{
    const angle=2*Math.PI*i/ids.length-Math.PI/2;
    return {id,x:166+114*Math.cos(angle),y:height/2+(height/2-23)*Math.sin(angle)};
  });
  const name=(id:string)=>board.names[id]||"Main";
  return <details className="zs-graph" data-testid="swarm-graph">
    <summary>{l("协作关系","Collaboration graph")} · {posts.length}</summary>
    <svg viewBox={"0 0 332 "+height} role="img" aria-label={l("看板派工与交接次数","Board assignments and handoffs")}>
      <defs><marker id={arrow} markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto" markerUnits="userSpaceOnUse">
        <path d="M0,0 L6,3 L0,6 Z" fill="currentColor"/></marker></defs>
      {[...count].map(([key,n])=>{
        const [from,to]=key.split(" "),a=pos[ids.indexOf(from)],b=pos[ids.indexOf(to)];
        const dx=b.x-a.x,dy=b.y-a.y,d=Math.hypot(dx,dy)||1;
        const gap=Math.min(.37,1/Math.max(Math.abs(dx)/41,Math.abs(dy)/17));
        return <path key={key} d={"M"+a.x+","+a.y+" Q"+((a.x+b.x)/2-18*dy/d)+","+((a.y+b.y)/2+18*dx/d)
          +" "+(b.x-dx*gap)+","+(b.y-dy*gap)} fill="none" stroke="currentColor" opacity=".7"
          strokeWidth={Math.min(5,1+Math.log2(n))} markerEnd={"url(#"+arrow+")"}/>;
      })}
      {pos.map(({id,x,y})=><g key={id} transform={"translate("+x+" "+y+")"}>
        <rect x="-38" y="-13" width="76" height="26" rx="7" fill="var(--surface-2)" stroke="currentColor"/>
        <text textAnchor="middle" y="4" fontSize="11" fill="currentColor">{name(id).slice(0,9)}</text>
      </g>)}
    </svg>
    {[...count].map(([key,n])=><div className="zs-line" key={key}><small>{key.split(" ").map(name).join(" → ")}</small><b>{n}</b></div>)}
  </details>;
}
