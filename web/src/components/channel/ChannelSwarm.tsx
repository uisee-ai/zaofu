import { useTeamPolling } from "../main-bot/useTeamPolling";
import { useCallback, useRef, useState } from "react";
import { ArrowUpRight, Check, CircleAlert, GitBranch, History, LockKeyhole, Moon, Orbit, Send } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText, type SwarmLink, type SwarmTarget } from "../main-bot/useAgentTeam";
import "../main-bot/Swarm.css";
import { SwarmBoard, type Board } from "./SwarmBoard";

type Turn = {turn_id:string; state:string; active:boolean; created:string; accepted:boolean;
  message?:string; answer?:string; mode?:string};
type Person = {id:string; name:string; backend:string; role:string; branch:string; checkout_id:string;
  history:Turn[]; pending:string};
export type Swarm = SwarmLink & {members: Person[]; boards?: Board[]; workflow_options?:{routeId:string;configDigest:string}[]};
type Open = (target:SwarmTarget)=>void;
const last = (p:Person) => p.history[p.history.length-1];

// The coordinator holds new results while waiting for a decision. The durable turn
// can already be complete, but its answer has not been incorporated into the board.
function displayTurns(swarm: Swarm): Swarm {
  const [board, ...history] = swarm.boards ?? [];
  if (board?.phase !== "pending" || !(board.pause || board.clarification)) return swarm;
  const posts = board.posts.map(post => {
    if (post.state !== "running" || !post.turn_id || post.superseded) return post;
    const turn = swarm.members.find(member => member.id === post.target)?.history.at(-1);
    return turn?.turn_id === post.turn_id && turn.state === "completed" && turn.active === false
      ? {...post, state: "awaiting_resume"} : post;
  });
  return {...swarm, boards: [{...board, posts}, ...history]};
}

export function useSwarmTopic(project:string,channel:string,topic:string,enabled:boolean) {
  const scope=JSON.stringify([project,channel,topic]);
  const drafts = useRef(new Map<string,string>());
  const [feed,setFeed]=useState<{scope:string; rows?:Swarm[]; error?:string}>();
  const [choice,choose]=useState<{scope:string; id:string}>();
  const params=new URLSearchParams(window.location.search);
  const linked=params.get("channel")===channel && params.get("thread")===topic && params.get("project")===project
    ? params.get("swarm") : "";
  const selected=choice?.scope===scope ? choice.id : linked;
  const rows=enabled && feed?.scope===scope ? feed.rows : undefined;
  const error=enabled && feed?.scope===scope ? feed.error : "";
  const read=useCallback(async(signal:AbortSignal)=>{
    if (!enabled) return;
    try {
      const result=await mbFetch<{swarms:Swarm[]}>(project,"/channel-teams?"+new URLSearchParams({channel,topic}),{signal});
      if (!signal.aborted) setFeed({scope,rows:result.swarms.map(displayTurns)});
    } catch(e) {
      if (!signal.aborted) setFeed({scope,error:String(e)});
    }
  },[project,channel,topic,scope,enabled]);
  const running=rows?.some(s=>s.boards?.[0]?.phase==="pending" || s.members.some(m=>last(m).active));
  const refresh=useTeamPolling(project, enabled,running?1600:10000,read);
  const swarm=rows?.find(s=>s.id===selected) || (selected ? undefined : rows?.find(s=>!s.archived) || rows?.[0]);
  return {project,drafts:drafts.current,rows,swarm,refresh,error,select:(id:string)=>choose({scope,id})};
}

export function ChannelSwarm({feed,open,enabled}:{
  feed:ReturnType<typeof useSwarmTopic>; open:Open; enabled:boolean;
}) {
  const l=useTeamText();
  const {project,rows,error,swarm,select,refresh}=feed;
  if (!enabled) return <p>{l("请先解锁操作会话","Unlock the operator session first.")}</p>;
  if (error) return <p role="alert">{error}</p>;
  if (!rows) return <p>{l("正在读取成员…","Loading agents…")}</p>;
  if (!rows.length) return <div className="zs-drawer">
    <strong>{l("此话题尚未关联助手","No agents linked to this topic")}</strong>
    <p>{l("在主对话用 /assign 委托后关联频道，或用 /swarm 选择此话题。","Link a subagent from chat or choose this topic when starting /swarm.")}</p>
  </div>;
  return <section className="zs-drawer" data-testid="channel-swarm">
    {(rows.length>1 || !swarm) && <select aria-label={l("选择协作","Select collaboration")} value={swarm?.id || ""} onChange={e=>{
      select(e.target.value);
      const url=new URL(window.location.href);
      url.searchParams.delete("member");
      url.searchParams.set("swarm",e.target.value);
      window.history.replaceState(window.history.state,"",url);
    }}>
      {!swarm && <option disabled value="">{l("请选择协作","Select a collaboration")}</option>}
      {rows.map(s=><option key={s.id} value={s.id}>{s.label} · {s.id.slice(-6)}{s.archived && l(" · 已归档"," · Archived")}</option>)}
    </select>}
    {swarm && <Roster key={swarm.id} drafts={feed.drafts} {...{project,swarm,open,enabled,refresh}}/>}
  </section>;
}

function Roster({project, swarm, open, enabled, refresh, drafts}:{
  project:string; swarm:Swarm; open:Open; enabled:boolean; refresh:()=>Promise<void>;drafts:Map<string,string>;
}) {
  const l=useTeamText();
  const active=swarm.members.filter(m=>last(m).active);
  const member=new URLSearchParams(window.location.search).get("member");
  const linked=swarm.members.find(m=>m.id===member);
  const [board,showBoard]=useState(!!swarm.boards?.length && !linked);
  const [selected,pick]=useState(linked?.id || active[0]?.id || swarm.members[0]?.id);
  const person=swarm.members.find(m=>m.id===selected);
  function openMember(id?:string) {
    if (id && !swarm.members.some(m=>m.id===id)) return;
    showBoard(!id);
    if (id) pick(id);
    const url=new URL(window.location.href);
    if (id) url.searchParams.set("member",id);
    else url.searchParams.delete("member");
    url.searchParams.set("swarm",swarm.id);
    window.history.replaceState(window.history.state,"",url);
  }
  const status=(m:Person)=>m.pending ? l("待审批","Pending") : last(m).active ? l("执行中","Running") :
    last(m).state==="completed" ? l("休眠","Idle") : l("已中断","Interrupted");
  return <>
    <div className="zs-channel-heading"><div className="zs-line"><strong>{swarm.label}</strong>
      <span>{swarm.archived ? l("已归档","Archived") : active.length ? l("运行中","Active") : <><Moon size={13}/>{l("休眠","Idle")}</>}</span>
    </div>
    <div className="zs-mode">
      <button type="button" data-testid="swarm-board-open" aria-pressed={board} onClick={()=>openMember()}>
        <Orbit size={15}/>{l("共享看板","Shared board")}</button>
      <button type="button" aria-pressed={!board} onClick={()=>openMember(person?.id)} disabled={!person}>
        <LockKeyhole size={14}/>{l("私密追问","Private")}</button>
    </div></div>
    {!board && <div className="zs-people">{swarm.members.map(m=><button key={m.id} data-testid="swarm-member" aria-pressed={m===person}
      onClick={()=>openMember(m.id)}>
      <b>@{m.name}</b><small>{status(m)} · {m.history.length} {l("轮","turns")}</small>
    </button>)}</div>}
    {board ? <SwarmBoard onMember={openMember} {...{swarm,project,enabled,refresh}}/> : person && <MemberView key={person.id} {...{person,swarm,project,open,refresh,enabled,drafts}}/>}
  </>;
}

function MemberView({person, swarm, project, open, refresh, enabled,drafts}:{
  person:Person; swarm:Swarm; project:string; open:Open; refresh:()=>Promise<void>;drafts:Map<string,string>; enabled:boolean;
}) {
  const l=useTeamText();
  const [mode, choose]=useState("ask");
  const draftKey=JSON.stringify([project,swarm.channel,swarm.topic,swarm.id,person.id,person.checkout_id,mode]);
  const [local, update]=useState(() => ({key:draftKey, text:drafts.get(draftKey) || ""}));
  const text=local.key===draftKey ? local.text : drafts.get(draftKey) || "";
  function write(next:string) {
    if(next) drafts.set(draftKey,next);
    else drafts.delete(draftKey);
    update({key:draftKey, text:next});
  }
  const [busy, sending]=useState(false);
  const [error, fail]=useState("");
  const retry=useRef<{key:string;id:string}>();
  const turn=last(person);
  const permitted=enabled && swarm.boards?.[0]?.phase!=="pending" && !busy && !person.pending && !swarm.archived && turn.state==="completed";
  const visit=(row:Turn,approval?:string)=>open({project,parent:swarm.parent,member:person.id,turn:row.turn_id,approval});
  const submit=async()=>{
    if (!text.trim() || !permitted) return;
    const body={action:"swarm_message",channel:swarm.channel,topic:swarm.topic,swarm:swarm.id,mode,
      previous:turn.turn_id,member:person.id,checkout_id:person.checkout_id,message:text.trim()};
    const key=JSON.stringify(body);
    if (retry.current?.key!==key) retry.current={key,id:teamRequestId()};
    sending(true); fail("");
    try {
      const result=await mbFetch<{ok:boolean;reason?:string}>(project,"/threads/"+encodeURIComponent(swarm.parent)+"/team",
        {method:"POST",body:{...body,request_id:retry.current.id}});
      if(!result.ok) throw new Error(result.reason);
      if (drafts.get(draftKey)===text) write("");
      choose("ask"); retry.current=undefined;
    } catch(e) { fail(String(e)); }
    finally { await refresh(); sending(false); }
  };
  const history=(row:Turn)=><article key={row.turn_id} data-testid="swarm-turn">
    <div className="zs-line">
      <small>{new Date(row.created).toLocaleString()} · {row.turn_id.slice(-6)}</small>
      {row.accepted && <span><Check size={13}/>{l("已验收","Accepted")}</span>}
    </div>
    {row.message && <p className="zs-question">{row.mode==="execute" ? l("执行","Run") : l("追问","Ask")} · {row.message}</p>}
    {row.answer && <p>{row.answer}</p>}
    {row.active ? <small>{l("本轮正在进行","In progress")}</small> :
      !row.message && <small>{l("原回合内容仅在父聊天可见","Original exchange stays in the parent chat")}</small>}
    <button className="zs-back" data-testid="swarm-return" onClick={()=>visit(row)}>
      {row.state==="completed" ? l("查看交付记录","Open delivery history") : l("回到父聊天","Go to parent")}<ArrowUpRight size={14}/>
    </button>
  </article>;
  return <>
    <div className="zs-scroll">
    <div className="zs-meta"><GitBranch size={14}/> {person.branch} · {person.backend==="codex-headless" ? "Codex" : "Antigravity CLI"}</div>
    {person.pending && <button className="zs-pending" data-testid="swarm-approval" onClick={()=>visit(turn,person.pending)}>
      <CircleAlert size={15}/>{l("回父聊天审批","Review in parent chat")}<ArrowUpRight size={14}/></button>}
    {person.history.length>1 && <details><summary><History size={14}/> {l("历史回合","Earlier turns")} · {person.history.length-1}</summary>
      {person.history.slice(0,-1).reverse().map(history)}</details>}
    {history(turn)}
    </div>
    {!swarm.archived && <form onSubmit={e=>{e.preventDefault();void submit();}}>
      <div className="zs-chips">
        <strong>@{person.name}</strong>
        <button type="button" disabled={busy} aria-pressed={mode==="ask"} onClick={()=>choose("ask")}>{l("只读追问","Ask · Read only")}</button>
        {person.role!=="review" && <button type="button" data-testid="swarm-execute" disabled={busy} aria-pressed={mode==="execute"}
          onClick={()=>choose("execute")}>{l("执行任务","Execute")}</button>}
      </div>
      <textarea rows={3} disabled={!permitted} value={text} maxLength={4000} data-testid="swarm-message"
        aria-label={"@"+person.name} placeholder={"@"+person.name+"　"+(turn.active ? l("等待本轮结束","Wait for this turn") :
          turn.state!=="completed" ? l("请在父聊天检查中断的回合","Review the interrupted turn in the parent") : l("接着上次聊…","Continue the conversation…"))}
        onChange={e=>write(e.target.value)}/>
      <div className="zs-line">
        <small>{mode==="ask" ? l("仅你可见 · 只唤醒","Private · Only") : l("修改需回父聊天审批","Review changes in parent chat")} @{person.name}</small>
        <button className="zs-send" data-testid="swarm-send" disabled={!permitted || !text.trim()}>
          <Send size={13}/>{mode==="ask" ? l("发送","Send") : l("确认执行","Run task")}</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form>}
  </>;
}
