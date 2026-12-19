import { useEffect, useState } from "react";
import { Archive, ArrowLeft, ArrowUpRight, ChevronRight, Hash, Link2, Orbit, X } from "lucide-react";
import { getChannels } from "../../api/client";
import type { ChannelSummary } from "../../api/types";
import { type AgentTeam, type SwarmLink, useTeamText } from "./useAgentTeam";
import { useSwarmTopic } from "../channel/ChannelSwarm";
import { SwarmBoard } from "../channel/SwarmBoard";
import type { MainBotWorkflowPreviewTarget } from "./types";
import { SwarmLaunch, type LaunchOptions } from "./SwarmLaunch";
import "./Swarm.css";

export type OpenWorkflow = (target:MainBotWorkflowPreviewTarget)=>void;

function LinkedBoard({team, link, onWorkflow, keepOpen}: {
  keepOpen:()=>void;
  team: AgentTeam; link:AgentTeam["swarms"][number]; onWorkflow:OpenWorkflow;
}) {
  const l = useTeamText();
  const {rows, error, refresh} = useSwarmTopic(team.project, link.channel, link.topic, true);
  const swarm = rows?.find(s => s.id===link.id && s.parent===team.parent);
  const phase=swarm?.boards?.[0]?.phase;
  useEffect(()=>{
    if (phase && phase!==link.phase) void team.refresh();
  },[phase,link.phase,team.refresh]);
  if (error) return <p role="alert">{error}</p>;
  if (!swarm) return <p>{rows ? l("请刷新关联。","Refresh the link.") : l("读取看板…","Loading board…")}</p>;
  return <section className="zs-drawer zs-main-board" data-testid="main-swarm-board">
    <SwarmBoard swarm={swarm} project={team.project} enabled refresh={refresh} onMember={team.swarmDraft ? undefined : id=>team.focus(id)}
      updateGoal={team.swarmDraft?.intent==="update" ? team.swarmDraft.text : undefined}
      initialGoal={team.swarmDraft?.intent==="review" ? team.swarmDraft.text : undefined} onStarted={()=>{keepOpen();team.clearSwarmDraft();}} onWorkflow={onWorkflow}/>
  </section>;
}

export function SwarmShortcut({link,open,summary=false}:{link:SwarmLink;open:()=>void;summary?:boolean}) {
  const l=useTeamText();
  const status=link.phase==="reviewed" ? l("待验收","Awaiting acceptance") : link.phase==="pending" ? l("进行中","In progress")
    : link.phase==="blocked" ? l("已阻塞","Blocked") : link.phase==="stopped" ? l("已停止","Stopped") : l("已关联","Linked");
  return <button className="zs-shortcut" data-testid={summary?"summary-swarm-open":"main-swarm-open"} onClick={open}>
    <span className="zs-emblem"><Orbit size={20}/></span>
    <span className="zt-grow"><b>{link.label}</b>
      <small>Swarm · {link.roster.length} {l("名成员","members")} · {status}</small></span>
    <span className="zs-enter">{l("打开看板","Open board")}<ChevronRight size={15}/></span>
  </button>;
}

function ChannelLink({link,project}:{link:SwarmLink;project:string}) {
  const l=useTeamText();
  const params=new URLSearchParams({project,page:"channels",channel:link.channel,thread:link.topic,preview:"swarm",swarm:link.id});
  return <a href={"?"+params} data-testid="swarm-open"><Hash size={13}/>{link.archived ? link.label : l("频道","Channel")}<ArrowUpRight size={13}/></a>;
}

export function SwarmWorkspace({team,onWorkflow,...options}:LaunchOptions & {team:AgentTeam;onWorkflow:OpenWorkflow}) {
  const l=useTeamText();
  const draft=team.swarmDraft;
  const update=draft?.intent==="update";
  const candidates=team.swarms.filter(s=>!s.archived && (!update || s.phase==="pending"));
  const launch=draft?.intent==="launch" || (draft?.intent==="review" && !candidates.length);
  const link=candidates.find(s=>s.id===team.openedSwarm) || (draft && candidates.length===1 ? candidates[0] : undefined);
  const back=()=>team.viewSwarm("");
  return <section className="zs-workspace" data-testid="swarm-workspace">
    <div className="zs-crumb">
      <button className="zt-quiet" onClick={back} data-testid="swarm-back"><ArrowLeft size={15}/>{l("团队","Team")}</button>
      <span>/</span><Orbit size={15}/>Swarm
      {!launch && link && <ChannelLink project={team.project} link={link}/>}
    </div>
    {launch && draft ? <SwarmLaunch key={draft.nonce} team={team} {...options}/> :
      link ? <>
        <h2>{link.label}</h2>
        <LinkedBoard key={link.id+":"+draft?.nonce} team={team} link={link} onWorkflow={onWorkflow}
          keepOpen={()=>team.viewSwarm(link.id)}/>
      </> : <>
        <p>{!draft ? l("该关联当前不可用。","This link is unavailable.")
          : candidates.length ? l("选择要操作的团队","Choose a team")
          : l("没有运行中的看板。请使用 /swarm 创建看板。","No active board. Use /swarm to start one.")}</p>
        {candidates.map(s=><SwarmShortcut key={s.id} link={s} open={()=>team.viewSwarm(s.id,true)}/>)}
      </>}
  </section>;
}

function topics(row?: ChannelSummary): string[] {
  const names = new Set<string>(Object.keys(row?.discussions || {}));
  if (Array.isArray(row?.threads)) {
    for (const entry of row.threads) if (entry?.thread_id) names.add(entry.thread_id);
  }
  return names.size ? Array.from(names) : ["main"];
}

export function SwarmLinks({team}: {team: AgentTeam}) {
  const l = useTeamText();
  const [open, show] = useState(false);
  const [channels, setChannels] = useState<ChannelSummary[]>([]);
  const [error, fail] = useState("");
  const [channel, choose] = useState("");
  const [topic, select] = useState("");
  const [label, rename] = useState("");
  const [roster, check] = useState<string[]>([]);
  const [closing, archive] = useState("");
  const active = team.swarms.filter(s => !s.archived);
  const available = team.members.filter(m => !/^(helper|goal):/.test(m.turns[0].area || "")
    && !m.turns[0].purpose && !active.some(s => s.roster.includes(m.id)));
  const choices = topics(channels.find(row => row.channel_id === channel));
  const selected = available.filter(m => roster.includes(m.id));
  useEffect(() => {
    if (!open) return;
    let live = true;
    fail("");
    getChannels(team.project, true).then(data => {
      if (live) setChannels(data.channels.filter(row => row.status === "open"));
    }).catch(e => { if (live) fail(String(e)); });
    return () => { live = false; };
  }, [open, team.project]);
  if (!team.swarms.length && !available.length) return null;
  return <section className="zs-bind" data-testid="swarm-links">
    {active.map(link=><div className="zs-link" key={link.id}>
      <SwarmShortcut link={link} open={()=>team.viewSwarm(link.id)}/>
      <div className="zs-link-tools">
        <ChannelLink link={link} project={team.project}/>
        <button className="zt-quiet" onClick={()=>archive(link.id)} aria-label={l("归档关联","Archive link")}>
          <Archive size={14}/></button>
      </div>
      {closing===link.id && !link.archived && <div className="zs-confirm">
        <p>{l("归档后保留历史，停止从此关联派工。已启动的回合会继续。","Keep history and block new requests. Active turns continue.")}</p>
        <div className="zt-row">
          <button onClick={()=>archive("")}>{l("取消","Cancel")}</button>
          <button disabled={team.busy} onClick={()=>void team.act({action:"swarm_archive",swarm:link.id})}>{l("确认归档","Archive")}</button>
        </div>
      </div>}
    </div>)}
    {available.length>0 && <button className="zt-quiet" data-testid="swarm-link" onClick={()=>{
      show(!open); check(available.map(m=>m.id)); choose(""); select(""); rename("");
    }}>{open ? <X size={14}/> : <Link2 size={14}/>}{open ? l("取消关联","Cancel") : l("关联频道","Link to Channel")}</button>}
    {open && available.length>0 && <form className="zt-form" onSubmit={async e=>{
      e.preventDefault();
      if (await team.act({action:"swarm_bind",label,channel,create:!channel,topic:topic || choices[0],
        roster:selected.map(m=>m.id)})) show(false);
    }}>
      <label>{l("团队名称","Team name")}<input required maxLength={64} value={label} data-testid="swarm-label"
        placeholder={l("例如 工单搜索","e.g. Ticket search")} onChange={e=>rename(e.target.value)}/></label>
      <label>{l("关联到","Destination")}<select value={channel} onChange={e=>{choose(e.target.value);select("");}}>
        <option value="">{l("新建同名频道","New Channel with this name")}</option>
        {channels.map(row=><option key={row.channel_id} value={row.channel_id}>{row.name} · {row.channel_id}</option>)}
      </select></label>
      {error && <small role="alert">{error}</small>}
      {channel && <label>{l("话题","Topic")}<select value={topic || choices[0]} onChange={e=>select(e.target.value)}>
        {choices.map(id=><option key={id}>{id}</option>)}</select></label>}
      <div className="zs-chips">{available.map(m=><button type="button" key={m.id} aria-pressed={roster.includes(m.id)}
        onClick={()=>check(roster.includes(m.id) ? roster.filter(id=>id!==m.id) : [...roster,m.id])}>@{m.name}</button>)}</div>
      <small>{l("仅关联选中成员。原聊天正文不共享，审批仍回父聊天。","Link selected members only. Earlier messages and approvals stay in the parent chat.")}</small>
      <button className="zt-primary" data-testid="swarm-bind" disabled={team.busy || !selected.length || !label.trim()}>
        <Link2 size={14}/>{channel ? l("确认关联","Link team") : l("新建并关联","Create and link")}</button>
    </form>}
    {active.length<team.swarms.length && <details><summary>{l("已归档的关联","Archived links")}</summary>
      {team.swarms.filter(s=>s.archived).map(s=><ChannelLink key={s.id} link={s} project={team.project}/>)}</details>}
  </section>;
}
