import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, CalendarClock, ChevronDown, ChevronRight, CircleAlert, GitBranch, GitFork, History as HistoryIcon,
  MessagesSquare, MonitorCheck, Orbit, Plus, Search, Quote, Square, Users, X } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { latest, providerName, useTeamText, type AgentTeam, type Member, type TeamTurn } from "./useAgentTeam";
import { MarkdownText } from "../agent-session/MarkdownText";
import { Walkthrough } from "./Walkthrough";
import { BoardChecks } from "./BoardChecks";
import { canMessage } from "./MemberComposer";
import { useProviders } from "./ProviderOptions";
import { TeamAgenda, InterviewActions, TeamFeed } from "./TeamAgenda";
import { MemberIcon, MemberLabel, quoteReply, turnPreview, memberTitle, messagePreview, memberOrder, Outcome, pending, readyForReview, Status } from "./TeamIdentity";
import { SwarmDigest, useSwarmSession } from "./SwarmSession";
import { ChannelLink, SwarmLinks, SwarmShortcut, SwarmWorkspace, type OpenWorkflow } from "./SwarmLinks";
import "./TeamPanel.css";
import "./TeamWorkspace.css";

function HelperList({turn, members}: {turn: TeamTurn; members: Member[]}) {
  const l = useTeamText();
  const related = new Map(members.flatMap(m => m.turns.map(t => [t.turn_id,t] as const)));
  return turn.helpers?.length ? <div data-testid="team-helpers">
    <strong>{l("协助回执","Helper receipts")} · {turn.helpers.length}</strong>
    {turn.helpers.map(h => <div key={h.id+h.parent_attempt} title={h.id} className="zt-row">
      <span>{h.name} · {h.source}</span><code>{h.state === "unknown" ? l("未确认","Unconfirmed") : h.state}</code>
      <small>{h.parent_attempt.slice(-8)} → {h.attempt?.slice(-8) || "—"}</small>
      {h.source === "team" && related.has(h.id) && <Outcome turn={related.get(h.id)!}/>}
    </div>)}
  </div> : null;
}

function MemberReply({turn,raw=false}:{turn:TeamTurn;raw?:boolean}) {
  const l=useTeamText();
  if (!turn.area?.startsWith("board:")) return <p className="zt-answer">{raw ? turn.answer : messagePreview(turn.answer)}</p>;
  if (turn.answer.trim().startsWith("{")) return <div className="zt-answer">
    <p>{turnPreview(turn,l)}</p><details><summary>{l("原始回复","Original reply")}</summary><pre>{turn.answer}</pre></details>
  </div>;
  return <div className="zt-answer"><MarkdownText content={turn.answer}/></div>;
}

function History({member, members, open, focus}: {focus:string; member: Member; members: Member[]; open: (turn: TeamTurn) => void}) {
  const l = useTeamText();
  return <div className="zt-history">{[...member.turns].reverse().map(t =>
    <article key={t.turn_id} data-turn={t.turn_id} aria-current={t.turn_id===focus?"true":undefined}>
      <div className="zt-row"><strong>{t.action === "revise" ? l("要求修改", "Revision") + " · " + t.area
        : t.action === "swarm_message" ? (t.area?.startsWith("board:") ? "Swarm" : l("频道追问","Channel follow-up")) + " · @" + member.name
        : t.action === "message" ? "@" + member.name : l("派工", "Assignment")}</strong>
        <time>{new Date(t.created).toLocaleTimeString()}</time></div>
      {t.area?.startsWith("board:") ? <details><summary>{l("完整派工指令","Full assignment")}</summary><p>{t.message}</p></details>
        : <p>{t.message}</p>}
      <Outcome turn={t}/><HelperList turn={t} members={members}/>
      {t.interactions.map(i => <details key={i.interaction_id + i.revision}>
        <summary>{String(i.request.tool || i.kind)} · {String(i.response?.decision || i.status)}</summary>
        <pre>{JSON.stringify(i.request.input ?? i.request, null, 2)}</pre>
      </details>)}
      {t.answer && <MemberReply turn={t} raw/>}
      <div className="zt-row"><Status turn={t}/>
        {t.state === "completed" && <button onClick={() => open(t)}>Walkthrough <ArrowUpRight size={14}/></button>}
      </div>
    </article>)}</div>;
}

export function TeamSummary({team, open,quote,lastPrompt}: {quote:(text:string)=>void;team: AgentTeam; open: () => void;lastPrompt?:string}) {
  const l = useTeamText();
  const [delivery, setDelivery] = useState("");
  const [expanded, expand] = useState(false);
  const selected = team.members.find(m => m.turns.some(t => t.turn_id === delivery));
  const session=useSwarmSession();
  const current=session?.board && !session.swarm?.archived ? session.swarm : undefined;
  const active=team.swarms.filter(s=>!s.archived);
  const participants=new Set(active.filter(s=>s.phase || s.id===current?.id).flatMap(s=>s.roster));
  const rows=memberOrder(team).filter(m=>{
    const turn=latest(m);
    return !participants.has(m.id) || !turn.area?.startsWith("board:") || pending(turn) || readyForReview(team,turn);
  });
  const scheduled=team.agenda.filter(j=>j.phase==="pending");
  const running=rows.filter(m=>latest(m).active).length;
  const limit=Math.max(rows.length===4 ? 4 : 3, rows.filter(m=>pending(latest(m)) || readyForReview(team,latest(m))).length);
  // Keep decisions visible. Only fold finished boards once the user has moved on.
  const lastEvent=session?.board?.timeline?.at(-1)?.at;
  const promptTime=Date.parse(lastPrompt || "");
  const foldable=current && lastEvent && promptTime>lastEvent*1000 && !rows.length && !scheduled.length && !team.groups.length
    && active.every(s=>!s.attention && ["reviewed","summarized","accepted"].includes(s.phase || ""))
    && team.members.every(m=>!latest(m).active && Date.parse(latest(m).updated_at)<promptTime);
  const awaiting=active.filter(s=>s.phase!=="accepted").length;
  const content=<>
    <SwarmDigest team={team} open={open} quote={quote}/>
    {(!current || rows.length>0) && <div className="zt-row">
      <strong className="zt-title"><Users size={16}/>Subagents <span>{rows.length}</span></strong>
      <button className="zt-quiet" onClick={()=>{team.focus("");open();}}>{l("管理助手","Manage agents")}<ChevronRight size={14}/></button>
    </div>}
    {active.filter(s=>s.phase && s.id!==current?.id).map(link=><SwarmShortcut key={link.id} link={link} summary
      open={()=>{team.viewSwarm(link.id);open();}}/>)}
    <GroupLinks team={team}/>
    <div className="zt-peek">
      {(expanded ? rows : rows.slice(0,limit)).map(m=>{
        const topic=active.find(s=>s.channel && !s.phase && s.roster.includes(m.id));
        const t=latest(m), ready=readyForReview(team,t), version=m.turns.filter(turn=>turn.state==="completed").length;
        return <article key={m.id}>
          <button className="zt-jump" onClick={()=>{team.focus(m.id);open();}} title={m.name+" · "+m.branch}>
            <MemberIcon member={m}/>
            <span className="zt-grow"><MemberLabel member={m}/>
              <small>{providerName(m)} · {m.branch}</small></span>
            <Status turn={t} ready={ready}/>
          </button>
          <div className="zt-preview">
            <span>{turnPreview(t,l)}</span>
            {(!t.area?.startsWith("board:") || t.interactions.length>0 || !!t.changed_files) && <Outcome turn={t}/>}
          </div>
          <div className="zt-agent-actions">
            {topic && <ChannelLink link={topic} project={team.project}/>}
            {t.state==="completed" && <button className={ready ? "zt-primary" : "zt-quiet"}
              title={"Walkthrough · "+m.name} onClick={()=>setDelivery(t.turn_id)}>
              {t.acceptance ? l("回执","Receipt") : l("查看交付","Review")} · v{version} <ArrowUpRight size={13}/></button>}
          </div>
        </article>;
      })}
    </div>
    {(rows.length>limit || scheduled.length>0 || running>0) && <div className="zt-foot">
      {rows.length>limit && <button className="zt-quiet" aria-expanded={expanded} onClick={()=>expand(!expanded)}>
        {expanded ? l("收起","Show less") : l("另有 "+(rows.length-limit)+" 位成员","Show "+(rows.length-limit)+" more")}
        <ChevronDown size={14}/></button>}
      {running>0 && <small>{running} {l("进行中","running")}</small>}
      {!!scheduled.length && <button className="zt-quiet" onClick={()=>{team.visit("agenda");open();}}>
        <CalendarClock size={14}/>{scheduled.length} {scheduled.some(j=>!j.armed) ? l("项计划 · 需授权","scheduled · renew") : l("项计划","scheduled")}</button>}
    </div>}
    {selected && <Walkthrough team={team} member={selected} initial={delivery} close={() => setDelivery("")}/>}
  </>;
  return <section className="zt-team zt-summary" data-testid="team-summary">
    {foldable ? <details className="zt-finished" key={lastPrompt}>
      <summary>Swarm · {active.length} {l("个看板",active.length===1?"board":"boards")} · {awaiting
        ? awaiting+" "+l("待验收","awaiting acceptance") : l("已验收","Accepted")}</summary>
      {content}
    </details> : content}
  </section>;
}

function GroupLinks({team}: {team: AgentTeam}) {
  const l = useTeamText();
  return <>{team.groups.map(g => <button key={g.id} className="zt-link" data-testid="compare-open"
    onClick={() => team.compare({group:g.id})}>
    {l("对比候选", "Compare")} · {g.id.slice(0,8)} · {g.winner ? l("已选 ", "Selected ") + g.winner : "A / B"}
    <ArrowUpRight size={14}/></button>)}</>;
}

type TeamPanelProps = {
  closePanel: () => void; onWorkflow: OpenWorkflow; toDraft: (text:string)=>void;
  team: AgentTeam; trees: ChatWorktree[]; checkout?: string; shell: React.RefObject<HTMLElement>; browserEnabled?: boolean; returnToChat: () => void;
};

export function TeamPanel(props: TeamPanelProps) {
  const local = useTeamText();
  const { team } = props;
  if (team.loaded) return <LoadedTeamPanel {...props} />;
  return (
    <div className="mb-surface-pane" role="status">
      {team.error ? <>
        {local("暂时无法读取团队成员。", "Team members are unavailable.")}
        <button type="button" className="mb-btn-ghost" onClick={() => void team.refresh()}>{local("重试", "Retry")}</button>
      </> : local("加载中…", "Loading…")}
    </div>
  );
}

function LoadedTeamPanel({team, onWorkflow, trees, checkout, shell, toDraft, returnToChat, browserEnabled, closePanel}: TeamPanelProps) {
  function reveal(id: string) {
    returnToChat();
    requestAnimationFrame(() => {
      const card = shell.current?.querySelector<HTMLElement>(`[data-recovery-id="${CSS.escape(id)}"]`);
      if (!card) return;
      // Keep a second Enter on the destination from approving anything.
      card.tabIndex = -1;
      card.focus({preventScroll:true});
      card.scrollIntoView({block:"center"});
    });
  }
  const l = useTeamText();
  const panel=useRef<HTMLDivElement>(null);
  const [query, search]=useState("");
  const [treeView, tree]=useState(false);
  const [history, browse]=useState("");
  const [delivery, setDelivery]=useState("");
  const more=useRef<HTMLDetailsElement>(null);
  const direct=(id:string,note?:string)=>{team.address(id,note);returnToChat();
    requestAnimationFrame(()=>shell.current?.querySelector<HTMLTextAreaElement>(".zt-direct textarea")?.focus());};
  const {members,approvals,selection,visit}=team;
  const focused=selection?.member || "";
  const providers = useProviders(team.project, team.parent);
  const section=team.section==="browser" && !browserEnabled ? "members" : team.section;
  const m=members.find(row=>row.id===focused) || (!focused && members.length===1 ? members[0] : undefined);
  const last=m && latest(m);
  const ready=m && [...m.turns].reverse().find(t=>t.state==="completed");
  const target=last?.interactions.find(i=>i.status==="pending");
  const pick=team.focus;
  useEffect(()=>{
    search(""); browse(selection?.turn || ""); setDelivery("");
  },[selection]);
  useEffect(()=>{
    panel.current?.scrollTo({top:0});
    if (section!=="members") browse("");
  },[section,selection]);
  useEffect(()=>{
    if(team.swarmDraft) { panel.current?.scrollTo({top:0}); }
  },[team.swarmDraft?.nonce]);
  const workspace=section==="members" && !!(team.swarmDraft || team.openedSwarm);
  const showMembers=section==="members" && !workspace;
  useEffect(()=>{panel.current?.scrollTo({top:0});},[team.openedSwarm,workspace]);
  const queued=team.agenda.filter(j=>j.phase==="pending");
  const rows=(treeView ? members : memberOrder(team)).filter(row=>
    [row.name,memberTitle(row,l).title,row.branch,providerName(row),row.role,latest(row).message].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const detail=m && last && !query.trim() && showMembers;
  useEffect(()=>{
    if (detail && focused && history) {
      const articles=panel.current?.querySelectorAll<HTMLElement>(".zt-history article");
      const dest=Array.from(articles || []).find(el=>el.dataset.turn===history);
      dest?.scrollIntoView({block:"start"});
    } else if (detail && focused) {
      panel.current?.querySelector(".zt-inspector")?.scrollIntoView({block:"start"});
    }
  },[detail,selection,focused,history]);
  const relation=(row:Member)=>{
    const origin=row.turns[0];
    const source=members.find(item=>item.turns.some(t=>t.turn_id===origin.previous));
    if(!source) return null;
    return <small>↳ {origin.area?.startsWith("helper:") ? l("协助","Supporting") : l("接续","After")} {source.name}</small>;
  };
  const role=(row:Member)=>row.role==="review" ? l("只读","Read only") : row.role==="test" ? l("测试","Test") : l("开发","Develop");
  const activeLinks=team.swarms.filter(s=>!s.archived);
  const moreLabel=section==="agenda" ? l("计划","Plans") : section==="browser" ? l("验证","Checks") : l("更多","More");
  const reviewing = last && readyForReview(team,last);
  return <div ref={panel} className="mb-surface-pane zt-team zt-panel" data-testid="team-panel">
    {team.error && <div className="zt-notice" role="alert">{team.error}</div>}
    {section==="members" && !!approvals.length && <button className="zt-pending" onClick={()=>reveal(approvals[0].interaction_id)}>
      <CircleAlert size={15}/>{approvals.length+l(" 项待处理"," pending")}
      <span>{l("定位审批","Show approval")}</span><ChevronRight size={14}/></button>}
    {workspace ? <SwarmWorkspace {...{team,trees,checkout,providers,onWorkflow,closePanel}}/> :
    <div className="zt-nav" role="group" aria-label={l("助手视图","Agent views")}>
      <button aria-pressed={section==="feed"} data-testid="team-feed-tab" onClick={()=>visit("feed")}>
        <MessagesSquare size={15}/>{l("动态","Activity")}</button>
      <button aria-pressed={section==="members" && !treeView} data-testid="team-members-tab" onClick={()=>{tree(false);pick("");}}>
        <Users size={15}/>{l("成员","Members")} {!!members.length && <i>{members.length}</i>}</button>
      {members.length>1 && <button aria-pressed={showMembers && treeView} onClick={()=>{tree(true);pick("");}}>
        <GitFork size={15}/>{l("协作图","Graph")}</button>}
      <details ref={more} className="zt-more">
        <summary data-testid="team-more">{moreLabel}<ChevronDown size={13}/></summary>
        <div onClick={()=>{if(more.current) more.current.open=false;}}>
          <button data-testid="agenda-open" onClick={()=>visit("agenda")}><CalendarClock size={14}/>{l("计划与访谈","Plans & interviews")} {queued.length||""}</button>
          {browserEnabled && <button onClick={()=>visit("browser")}><MonitorCheck size={14}/>{l("浏览器验证","Browser checks")}</button>}
          <button onClick={()=>visit("links")}><Orbit size={14}/>{l("频道与归档","Channels & archive")}</button>
        </div>
      </details>
    </div>}
    {section==="links" && (team.swarms.length || members.length ? <SwarmLinks team={team}/> :
      <p className="zt-empty">{l("派工后可以关联频道。","Assign a member before linking a channel.")}</p>)}
    <div hidden={section!=="agenda"}>
      <TeamAgenda providers={providers} team={team} trees={trees} checkout={checkout} pick={pick}
        onInterview={()=>{search("");visit("members");}}/>
    </div>
    {(showMembers || section==="feed") && <div className="zt-row zt-toolbar">
      <strong>{section==="feed" ? l("最新动态","Recent activity") : treeView ? l("派工关系","Assignments") : l("对话中的助手","Agents in this chat")}</strong>
      <button className="zt-primary" onClick={()=>team.suggestSwarm("","single")} data-testid="team-add">
        <Plus size={15}/>{l("新委托","Assign")}</button>
    </div>}
    {section==="feed" && <TeamFeed team={team} pick={pick} forward={direct} quote={toDraft}/>}
    {showMembers && <>
        <GroupLinks team={team}/>
        {activeLinks.map(link=><SwarmShortcut key={link.id} link={link} open={()=>team.viewSwarm(link.id)}/>)}
        {members.length>3 && <div className="zt-directory">
          <label className="zt-search"><Search size={15}/>
          <input data-testid="team-search" type="search" value={query} onChange={e=>search(e.target.value)}
            aria-label={l("查找成员","Find members")} placeholder={l("查找成员、分支或任务","Find member, branch or task")}/></label>
        </div>}
        {treeView && !!members.length && <strong className="zt-root"><GitFork size={15}/>Agent · {l("协调者","Coordinator")}</strong>}
        {!members.length && !team.swarmDraft && !team.swarms.length && <div className="zt-empty"><Users size={26}/>
          <strong>{l("委托一位助手","Delegate to a subagent")}</strong>
          <p>{l("用 /assign 单独委托，用 /swarm 启动并行协作。回复和审批回到当前对话。","Use /assign for one agent or /swarm for parallel work. Replies and approvals return here.")}</p>
          <button className="zt-quiet" onClick={()=>visit("agenda")}><CalendarClock size={15}/>{l("安排定时检查或需求访谈","Schedule a review or interview")}<ChevronRight size={14}/></button>
        </div>}
        {!!members.length && !rows.length && <div className="zt-empty">
          {l("没有匹配的成员","No matching members")}<button onClick={()=>search("")}>{l("清除搜索","Clear search")}</button></div>}
        <div className={"zt-roster"+(treeView?" zt-tree":"")}>
          {rows.map(row=>{
            const t=latest(row);
            return <button key={row.id} data-testid="team-member" aria-pressed={!!detail && row.id===m?.id}
              onClick={()=>pick(row.id)}>
              <MemberIcon member={row}/>
              <span className="zt-grow"><MemberLabel member={row}/>
                <small title={row.branch}>{providerName(row)} · {row.branch}</small>{treeView && relation(row)}</span>
              <Status turn={t} ready={readyForReview(team,t)}/><ChevronRight size={14}/>
            </button>;
          })}
        </div>
    </>}
    {detail && m && last && <section className="zt-inspector">
      <div className="zt-row">
        <strong title={m.id}><MemberLabel member={m}/></strong>
        <button className="zt-quiet" aria-pressed={!!history} onClick={()=>browse(history?"":"all")}>
          <HistoryIcon size={14}/>{history ? l("当前回合","Latest") : l("全部回合","History")} · {m.turns.length}</button>
        {members.length>1 && <button className="zt-quiet" aria-label={l("关闭成员详情","Close member")} onClick={()=>pick("")}><X size={15}/></button>}
      </div>
      <small><GitBranch size={12}/> {m.branch} · {role(m)} · {providerName(m)}</small>
      {history ? <History member={m} members={members} focus={history} open={t=>setDelivery(t.turn_id)}/> : <>
        {last.area?.startsWith("board:") ? <>
          {team.swarms.filter(s=>!s.archived && s.roster.includes(m.id)).map(s=>
            <button className="zt-link" key={s.id} onClick={()=>team.viewSwarm(s.id)}><Orbit size={14}/>{s.label}<ChevronRight size={14}/></button>)}
          <details><summary>{l("完整派工指令","Full assignment")}</summary><p>{last.message}</p></details>
        </> : <p className="zt-assignment">{m.turns[0].purpose==="lesson" && m.turns.length===1
          ? l("从已验收的交付中提炼一条项目经验。","Suggest a project lesson from the accepted result.")
          : team.goals.find(g=>g.turn===last.turn_id)?.brief || last.message}</p>}
        {last.answer && <MemberReply turn={last}/>}
        <Outcome turn={last}/><HelperList turn={last} members={members}/>
        {last.interactions.map(i=><details key={i.interaction_id+i.revision}>
          <summary>{l("审批记录","Approval")} · {String(i.response?.decision || i.status)}</summary>
          <pre>{JSON.stringify(i.request.input || i.request,null,2)}</pre></details>)}
        <div className="zt-row">
          {target && <button onClick={()=>reveal(target.interaction_id)}>{l("定位父聊天原卡","Show in parent chat")}<ChevronRight size={14}/></button>}
          {ready && <button className={reviewing?"zt-primary":"zt-link"} data-testid="open-walkthrough"
            onClick={()=>setDelivery(ready.turn_id)}>
            {reviewing ? l("查看交付","Review") : "Walkthrough"} · v{m.turns.filter(t=>t.state==="completed").length}<ArrowUpRight size={14}/></button>}
          {last.active && <button className="zt-stop" disabled={team.busy} onClick={()=>void team.stop(last)}>
            <Square size={12}/>{l("停止成员","Stop member")}</button>}
        </div>
      </>}
      <InterviewActions team={team} member={m} apply={text=>{toDraft(text);returnToChat();}}/>
      {!history && <div className="zt-row zt-reply-tools">
        {canMessage(team,m) && <button data-testid="member-address" onClick={()=>direct(m.id)}>
          <MessagesSquare size={14}/>@{m.name}</button>}
        {last.state==="completed" && last.answer && <button data-testid="member-quote" onClick={()=>
          toDraft(quoteReply(m,last,l))}><Quote size={14}/>{l("引用到主对话","Quote in main chat")}</button>}
      </div>}
      {delivery && <Walkthrough team={team} member={m} initial={delivery} close={()=>setDelivery("")}/>}
    </section>}
    {browserEnabled && <BoardChecks providers={providers} key={JSON.stringify([team.project,team.parent,checkout])}
      visible={section==="browser"} recent={showMembers && !query.trim()}
      team={team} trees={trees} checkout={checkout}/>}
  </div>;
}
