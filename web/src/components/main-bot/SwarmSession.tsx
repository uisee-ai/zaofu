import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { useSwarmTopic } from "../channel/ChannelSwarm";
import { SwarmDecision, needsDecision } from "../channel/SwarmDecision";
import { type AgentTeam, useTeamText } from "./useAgentTeam";
import { SwarmEvidenceSummary } from "../channel/SwarmEvidenceSummary";
import { SwarmUsage } from "../channel/SwarmBoard";
import { SwarmAvatar } from "./TeamIdentity";

function useLinkedBoard(team:AgentTeam) {
  const active=team.swarms.filter(s=>!s.archived);
  const draft=team.swarmDraft;
  const candidates=draft?.intent==="update" ? active.filter(s=>s.phase==="pending") : active;
  // Linking a subagent to a topic must not displace the most recent actual board.
  const defaultBoard=active.find(s=>s.phase==="pending" && (s.attention || s.armed===false)) ?? active.find(s=>s.phase==="pending") ?? active.find(s=>s.phase) ?? active[0];
  const link=(draft ? candidates : team.swarms).find(s=>s.id===team.openedSwarm)
    ?? (draft && (draft.intent==="update" || draft.intent==="review")
      ? (candidates.length===1 ? candidates[0] : undefined) : defaultBoard);
  const {rows,error,refresh}=useSwarmTopic(team.project,link?.channel||"",link?.topic||"",!!link);
  const swarm=rows?.find(s=>s.id===link?.id && s.parent===team.parent);
  const board=swarm?.boards?.[0];
  useEffect(()=>{
    if(board && !swarm?.archived && (board.acceptance ? "accepted" : board.phase)!==link?.phase) void team.refresh();
  },[board?.phase,board?.acceptance?.at,link?.phase,swarm?.archived,team.refresh]);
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

export function SwarmDigest({team,open,quote}:{quote:(text:string)=>void;team:AgentTeam;open:()=>void}) {
  const session=useSwarmSession();
  const l=useTeamText();
  const [opened,setReview]=useState("");
  if(!session?.board || !session.swarm || session.swarm.archived) return null;
  const {board,swarm,refresh}=session;
  const members=Object.entries(board.names).filter(([id])=>!board.retired?.includes(id));
  const replies=[...board.posts].reverse().filter(p=>!p.superseded && p.answer);
  const latest=replies.find(p=>!p.answer?.trim().startsWith("{"));
  const preview=(text:string)=>text.replace(/\[([^\]\n]+)\]\([^)]+\)/g,"$1")
    .replace(/\*\*|\x60/g,"").replace(/^#+\s+/gm,"").trim();
  const review=replies.find(p=>p.target===board.verifier && ["design_review","team_verify","verify"].includes(p.stage));
  const note=review?.answer && !review.answer.trim().startsWith("{") && !board.summary?.includes(review.answer) ? preview(review.answer) : "";
  const version=board.version;
  const expanded=!!version && opened===version;
  const status=board.acceptance ? l("已验收","Accepted") : board.phase==="summarized" ? l("已汇总，待验收","Summarized · Awaiting acceptance") : board.phase==="reviewed" ? l("复核完成，待验收","Reviewed · Awaiting acceptance")
    : board.phase==="blocked" ? l("已阻塞","Blocked") : board.phase==="stopped" ? l("已停止","Stopped")
    : !board.armed ? l("等待重新授权","Awaiting authorization")
    : board.pause ? l("派工暂停","Paused") : needsDecision(board) ? l("待你确认","Decision needed") : l("协作中","In progress");
  return <div className="zs-digest" data-testid="swarm-digest">
    {board.goal.length>90 ? <details className="zt-brief" key={board.id}>
      <summary>Swarm · {board.goal.slice(0,42)}…</summary>
      <p>{board.goal}</p></details> : <div className="zs-request"><b>Swarm</b> {board.goal}</div>}
    <button className="zs-team-link" type="button" data-testid="summary-swarm-open" onClick={()=>{team.viewSwarm(swarm.id);open();}}>
      <span>{members.map(([id,name])=><SwarmAvatar key={id} name={name}/>)}</span>
      {members.length} {l("位成员","members")} · {board.round && "v"+board.round+" · "}{status}<ArrowUpRight size={15}/>
    </button>
    {board.lite && <small>Lite · {l("只读汇总，未独立复核","Read-only summary, no independent review")}</small>}
    <SwarmUsage board={board}/>
    {board.phase==="pending" && board.armed && board.posts.some(p=>p.check_lease && p.state==="running") &&
      <small role="status">{l("正在核对重启前的回合状态，期间不会重复派发。","Checking interrupted turns before dispatching again.")}</small>}
    {board.phase==="pending" && !board.armed && <div className="zt-signoff">
      <small>{l("保留已完成回合","Completed turns retained")} · {replies.length} · {board.mode==="ask" ? l("只读","Read only") : l("隔离开发，测试另行确认","Isolated development, approve tests separately")}</small>
      <button className="zt-primary" disabled={team.busy} onClick={async()=>{
        if(await team.act({action:"swarm_board_resume",id:board.id,swarm:swarm.id,channel:swarm.channel,
          topic:swarm.topic,confirmed:true})) await refresh();
      }}>{l("重新授权并继续","Reauthorize and resume")}</button>
      {team.error && <small role="alert">{team.error}</small>}
    </div>}
    {needsDecision(board) ? <div className="zs-drawer zs-board" tabIndex={-1} id="zs-chat-decision">
      <SwarmDecision key={[board.id,board.revision,board.pause?.turn,board.clarification?.version].join("/")}
        {...{swarm,board,project:team.project,refresh}} enabled chat/>
    </div> : <div className="zs-last">
      {board.phase==="reviewed" && <b><ShieldCheck size={15}/>{board.mode==="ask" ? l("只读评审 · 未执行测试","Read-only review · No tests run")
        : l("已独立复核 · 未合并","Independently reviewed · Not merged")}</b>}
      {!expanded && <p>{board.summary ? preview(board.summary.split("\n\n")[0]) : board.reason || (latest ?
        "@"+board.names[latest.target]+" · "+preview(latest.answer || "") : "")}</p>}
      {board.phase==="reviewed" && note &&
        <small className="zs-review-note">@{board.names[board.verifier]} · {note.length>160 ? note.slice(0,159)+"…" : note}</small>}
      {board.acceptance && <small className="zt-saved" data-testid="team-receipt">
        {l("验收回执","Accepted")} · v{board.round || 1} · {new Date(board.acceptance.at).toLocaleString()} · {l("未合并","Not merged")}</small>}
      {board.summary && version && <div className="zt-signoff" key={version}>
        <button className={board.acceptance?"zt-quiet":"zt-primary"} data-testid="team-review"
          aria-expanded={expanded} onClick={()=>setReview(expanded ? "" : version)}>
          {expanded ? l("收起交付","Collapse") : board.acceptance ? l("查看交付","View delivery") : l("查看并验收","Review delivery")} · v{board.round || 1}
        </button>
        <button className="zt-quiet" onClick={()=>quote(l("Swarm 交付","Swarm delivery")+" · v"+(board.round||1)+"\n> "+board.summary.replaceAll("\n","\n> "))}>
          {l("引用到主对话","Quote in main chat")}</button>
        {expanded && <section>
          <SwarmEvidenceSummary board={board}/>
          {swarm.boards?.slice(1).filter(b=>b.summary).map(b=><details key={b.id}>
            <summary>{l("历史版本 · 只读","History · Read only")} · {b.round ? "v"+b.round : new Date(b.created).toLocaleString()}</summary>
            {b.acceptance && <small>{l("已验收","Accepted")} · {new Date(b.acceptance.at).toLocaleString()}</small>}
            <SwarmEvidenceSummary board={b}/></details>)}
          {!board.acceptance && <>
            <small>{l("只记录这一版，不合并或发布。","Records this version only. No merge or release.")}</small>
            {team.error && <div role="alert">{team.error}</div>}
            <button data-testid="team-accept" className="zt-primary" disabled={team.busy} onClick={async()=>{
              if(await team.act({action:"swarm_board_accept",id:board.id,swarm:swarm.id,channel:swarm.channel,
                topic:swarm.topic,version,confirmed:true})) await refresh();
            }}>{l("验收","Accept")} v{board.round || 1}</button>
            <button className="zt-quiet" onClick={()=>{
              if(board.lite) team.suggestSwarm("lite "+board.goal,"launch");
              else { team.suggestSwarm(board.goal,"review");team.viewSwarm(swarm.id,true); }
              open();
            }}>{l("修改目标再派一轮","Revise in a new round")}</button>
          </>}
        </section>}
      </div>}
      {board.summary && !version && <button className="zt-quiet" onClick={()=>{
        team.viewSwarm(swarm.id);open();
        requestAnimationFrame(()=>{
          const summary=document.querySelector<HTMLDetailsElement>(".zs-main-board .zs-summary");
          if(summary){summary.open=true;summary.scrollIntoView({block:"start"});}
        });
      }}>{l("查看完整交付","Read full delivery")}<ArrowUpRight size={14}/></button>}
    </div>}
  </div>;
}
