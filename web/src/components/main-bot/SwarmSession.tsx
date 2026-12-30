import { createContext, useContext, useEffect, type ReactNode } from "react";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { useSwarmTopic } from "../channel/ChannelSwarm";
import { SwarmDecision, needsDecision } from "../channel/SwarmDecision";
import { type AgentTeam, useTeamText } from "./useAgentTeam";
import { SwarmAvatar } from "./TeamIdentity";

function useLinkedBoard(team:AgentTeam) {
  const active=team.swarms.filter(s=>!s.archived);
  const draft=team.swarmDraft;
  const candidates=draft?.intent==="update" ? active.filter(s=>s.phase==="pending") : active;
  const link=candidates.find(s=>s.id===team.openedSwarm)
    ?? (draft ? (candidates.length===1 ? candidates[0] : undefined) : active.find(s=>s.phase==="pending") ?? active[0]);
  const {rows,error,refresh}=useSwarmTopic(team.project,link?.channel||"",link?.topic||"",!!link);
  const swarm=rows?.find(s=>s.id===link?.id && s.parent===team.parent && !s.archived);
  const board=swarm?.boards?.[0];
  useEffect(()=>{
    if(board && board.phase!==link?.phase) void team.refresh();
  },[board?.phase,link?.phase,team.refresh]);
  return {link,swarm,board,error,refresh,loaded:!!rows};
}
type Session=ReturnType<typeof useLinkedBoard> & {showDecision:()=>void};
const Context=createContext<Session|null>(null);
export const useSwarmSession=()=>useContext(Context);

export function SwarmSession({team,children,showChat}:{team:AgentTeam;children:ReactNode;showChat:()=>void}) {
  const data=useLinkedBoard(team);
  function showDecision(){
    showChat();
    requestAnimationFrame(()=>{
      const el=document.getElementById("zs-chat-decision");
      el?.focus({preventScroll:true});
      el?.scrollIntoView({block:"center"});
    });
  }
  return <Context.Provider value={{...data,showDecision}}>{children}</Context.Provider>;
}

export function SwarmDigest({team,open}:{team:AgentTeam;open:()=>void}) {
  const session=useSwarmSession();
  const l=useTeamText();
  if(!session?.board || !session.swarm || session.swarm.archived) return null;
  const {board,swarm,refresh}=session;
  const members=Object.entries(board.names).filter(([id])=>!board.retired?.includes(id));
  const replies=[...board.posts].reverse().filter(p=>!p.superseded && p.answer);
  const latest=replies[0];
  const preview=(text:string)=>text.replace(/\[([^\]\n]+)\]\([^)]+\)/g,"$1")
    .replace(/\*\*|\x60/g,"").replace(/^#+\s+/gm,"").trim();
  const review=replies.find(p=>p.target===board.verifier && ["design_review","team_verify","verify"].includes(p.stage));
  const note=review?.answer && !board.summary?.includes(review.answer) ? preview(review.answer) : "";
  const status=board.phase==="reviewed" ? l("复核完成，待验收","Reviewed · Awaiting acceptance")
    : board.phase==="blocked" ? l("已阻塞","Blocked") : board.phase==="stopped" ? l("已停止","Stopped")
    : !board.armed ? l("等待重新授权","Awaiting authorization")
    : board.pause ? l("派工暂停","Paused") : needsDecision(board) ? l("待你确认","Decision needed") : l("协作中","In progress");
  return <div className="zs-digest" data-testid="swarm-digest">
    <div className="zs-request"><b>/swarm</b> {board.goal}</div>
    <button className="zs-team-link" type="button" data-testid="summary-swarm-open" onClick={()=>{team.viewSwarm(swarm.id);open();}}>
      <span>{members.map(([id,name])=><SwarmAvatar key={id} name={name}/>)}</span>
      {members.length} {l("位成员","members")} · {status}<ArrowUpRight size={15}/>
    </button>
    {needsDecision(board) ? <div className="zs-drawer zs-board" tabIndex={-1} id="zs-chat-decision">
      <SwarmDecision key={[board.id,board.revision,board.pause?.turn,board.clarification?.version].join("/")}
        {...{swarm,board,project:team.project,refresh}} enabled chat/>
    </div> : <div className="zs-last">
      {board.phase==="reviewed" && <b><ShieldCheck size={15}/>{board.mode==="ask" ? l("只读评审 · 未执行测试","Read-only review · No tests run")
        : l("已独立复核 · 未合并","Independently reviewed · Not merged")}</b>}
      <p>{board.summary ? preview(board.summary.split("\n\n")[0]) : board.reason || (latest ?
        "@"+board.names[latest.target]+" · "+preview(latest.answer || "") : "")}</p>
      {board.phase==="reviewed" && note &&
        <small className="zs-review-note">@{board.names[board.verifier]} · {note.length>160 ? note.slice(0,159)+"…" : note}</small>}
      {board.summary && <button className="zt-quiet" onClick={()=>{
        team.viewSwarm(swarm.id);open();
        requestAnimationFrame(()=>{
          const summary=document.querySelector<HTMLDetailsElement>(".zs-main-board .zs-summary");
          if(summary){summary.open=true;summary.scrollIntoView({block:"start"});}
        });
      }}>{l("查看完整交付","Read full delivery")}<ArrowUpRight size={14}/></button>}
    </div>}
  </div>;
}
