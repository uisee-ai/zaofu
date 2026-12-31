import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, CalendarClock, ChevronDown, ChevronRight, CircleAlert, GitBranch, GitFork, History as HistoryIcon,
  MessagesSquare, MonitorCheck, Orbit, Plus, Search, Send, Square, Users, X } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { latest, providerName, useTeamText, type AgentTeam, type Member, type TeamTurn } from "./useAgentTeam";
import { MarkdownText } from "../agent-session/MarkdownText";
import { Walkthrough } from "./Walkthrough";
import { BoardChecks } from "./BoardChecks";
import { optionsFor, ProviderOptions, useProviders, type Backend } from "./ProviderOptions";
import { TeamAgenda, InterviewActions, TeamFeed } from "./TeamAgenda";
import { MemberIcon, MemberLabel, turnPreview, memberTitle, messagePreview, memberOrder, Outcome, pending, readyForReview, Status } from "./TeamIdentity";
import { SwarmLinks, SwarmShortcut, SwarmWorkspace, type OpenWorkflow } from "./SwarmLinks";
import "./TeamPanel.css";
import "./TeamWorkspace.css";

function linkKey(member: Member) {
  const t = latest(member);
  return [t.turn_id, t.active ? t.current_attempt_id : t.acceptance?.id].join("/");
}

function Dispatch({team, trees, checkout, onDone, providers}: {
  providers?: Backend[];
  team: AgentTeam; trees: ChatWorktree[]; checkout?: string; onDone: () => void;
}) {
  const l = useTeamText();
  const options = optionsFor(providers, "team");
  const [link, setLink] = useState("");
  const related = team.members.find(m => linkKey(m) === link);
  const parent = related && latest(related);
  const choices = team.members.filter(m => !m.turns[0].area?.startsWith("helper:") && (latest(m).active || latest(m).acceptance));
  const [role, setRole] = useState("develop");
  const [chosen, setTree] = useState<string>();
  const treeId = chosen ?? checkout ?? "";
  const tree = trees.find(t => t.id === treeId);
  const linkedRequired = role !== "review" && !tree?.linked;
  return <form className="zt-block zt-form" onSubmit={async e => {
    e.preventDefault();
    if (!tree || linkedRequired) return;
    const body = Object.fromEntries(new FormData(e.currentTarget));
    if (link && (!parent || !related)) return;
    const relation = parent && related ? {
      relation:parent.active ? "helper" : "after", related:related.id, related_turn:parent.turn_id,
      related_attempt:parent.current_attempt_id, acceptance:parent.acceptance?.id,
    } : {};
    if (await team.act({ ...body, ...relation, action: "dispatch", checkout_id: tree.id, head: tree.head })) onDone();
  }}>
    <small>{l("每位成员独立运行，写入操作需审批。","Members run separately. Edits require approval.")}</small>
    <label>{l("成员名", "Member name")}<input required maxLength={48} name="name" placeholder={l("例如 小林", "e.g. Lin")}/></label>
    <div className="zt-pair">
      <label>{l("角色", "Role")}<select name="role" value={role} onChange={e => setRole(e.target.value)}>
        <option value="develop">{l("开发 · 需审批", "Develop · Ask")}</option>
        <option value="test">{l("测试 · 需审批", "Test · Ask")}</option>
        <option value="review">{l("评审 · 只读", "Review · Read only")}</option>
      </select></label>
      <label>{l("执行工具", "Provider")}<select name="backend">
        <ProviderOptions options={options}/>
      </select></label>
    </div>
    {(choices.length > 0 || link) && <label>{l("成员关系","Relationship")}
      <select value={link} data-testid="team-relation" onChange={e=>{
        setLink(e.target.value);
        const dependency = choices.find(r => linkKey(r) === e.target.value);
        if (dependency && latest(dependency).acceptance) setTree(dependency.checkout_id);
      }}>
        <option value="">{l("独立成员","Independent")}</option>
        {choices.map(row => <option key={row.id} value={linkKey(row)}>
          {latest(row).active ? l("协助并随成员停止 · ","Assist and stop with ") : l("接续已验收版本 · ","After acceptance · ")}{row.name}
        </option>)}
      </select>
      {link && !choices.some(r => linkKey(r) === link) && <small role="alert">{l("关联回合已变化，请重新选择。","Choose the updated turn.")}</small>}
    </label>}
    <label>{l("工作树", "Worktree")}<select name="checkout" disabled={!!related && !!parent?.acceptance} value={treeId} required onChange={e => setTree(e.target.value)}>
      <option value="">{l("选择工作树", "Choose worktree")}</option>
      {trees.map(t => <option key={t.id} value={t.id}>{t.branch || t.name} · {t.head.slice(0,7)}
        {!t.linked && l(" · 主目录"," · primary")}</option>)}
    </select></label>
    {tree && <small title={tree.path}><GitBranch size={12}/> {tree.branch || tree.name} · {tree.head.slice(0,8)}</small>}
    {linkedRequired && <small>{l("写入代码需要独立工作树。可在聊天分支菜单新建。","Choose a linked worktree or create one from the chat branch menu.")}</small>}
    <label>{l("任务与验收条件", "Task and acceptance criteria")}<textarea name="message" required rows={4} maxLength={4000}/></label>
    <button className="zt-primary" disabled={!!link && !choices.some(r => linkKey(r) === link) || !options.some(p => !p.reason) || !tree || linkedRequired || team.busy}><Send size={14}/>{l("派给成员", "Dispatch")}</button>
  </form>;
}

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
        : t.action === "swarm_message" ? "Swarm · @" + member.name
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

export function TeamSummary({team, open}: {team: AgentTeam; open: () => void}) {
  const l = useTeamText();
  const [delivery, setDelivery] = useState("");
  const [expanded, expand] = useState(false);
  const selected = team.members.find(m => m.turns.some(t => t.turn_id === delivery));
  const rows=memberOrder(team);
  const scheduled=team.agenda.filter(j=>j.phase==="pending");
  const running=rows.filter(m=>latest(m).active).length;
  const limit=Math.max(rows.length===4 ? 4 : 3, rows.filter(m=>pending(latest(m)) || readyForReview(team,latest(m))).length);
  return <section className="zt-team zt-summary" data-testid="team-summary">
    <div className="zt-row">
      <strong className="zt-title"><Users size={16}/>{l("团队进度","Team progress")} <span>{rows.length}</span></strong>
      <button className="zt-quiet" onClick={()=>{team.focus("");open();}}>{l("打开团队","Open team")}<ChevronRight size={14}/></button>
    </div>
    {team.swarms.filter(s=>!s.archived).map(link=><SwarmShortcut key={link.id} link={link} summary
      open={()=>{team.viewSwarm(link.id);open();}}/>)}
    <GroupLinks team={team}/>
    <div className="zt-peek">
      {(expanded ? rows : rows.slice(0,limit)).map(m=>{
        const t=latest(m), ready=readyForReview(team,t);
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
          {t.state==="completed" && <button className={ready ? "zt-primary" : "zt-quiet"}
            title={"Walkthrough · "+m.name} onClick={()=>setDelivery(t.turn_id)}>
            {ready ? l("查看交付","Review") : l("回执","Details")} <ArrowUpRight size={13}/></button>}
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
  onWorkflow: OpenWorkflow; toDraft: (text:string)=>void;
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

function LoadedTeamPanel({team, onWorkflow, trees, checkout, shell, toDraft, returnToChat, browserEnabled}: TeamPanelProps) {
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
  const [assign, setAssign]=useState(false);
  const [delivery, setDelivery]=useState("");
  const [drafts, setDrafts]=useState<Record<string,string>>({});
  const input = useRef<HTMLTextAreaElement>(null);
  const {members,approvals,selection,visit}=team;
  const focused=selection?.member || "";
  const providers = useProviders(team.project, team.parent);
  const section=team.section==="browser" && !browserEnabled ? "members" : team.section;
  const m=members.find(row=>row.id===focused) || (!focused && members.length===1 ? members[0] : undefined);
  const last=m && latest(m);
  const ready=m && [...m.turns].reverse().find(t=>t.state==="completed");
  const target=last?.interactions.find(i=>i.status==="pending");
  const draft=m ? drafts[m.id] || "" : "";
  const pick=team.focus;
  useEffect(()=>{
    search(""); browse(selection?.turn || ""); setAssign(false); setDelivery("");
  },[selection]);
  useEffect(()=>{
    panel.current?.scrollTo({top:0});
    if (section!=="members") browse("");
  },[section,selection,assign]);
  useEffect(()=>{
    if(team.swarmDraft) { setAssign(false); panel.current?.scrollTo({top:0}); }
  },[team.swarmDraft]);
  const workspace=section==="members" && !!(team.swarmDraft || team.openedSwarm);
  const showMembers=section==="members" && !workspace;
  useEffect(()=>{panel.current?.scrollTo({top:0});},[team.openedSwarm,workspace]);
  const queued=team.agenda.filter(j=>j.phase==="pending");
  const rows=(treeView ? members : memberOrder(team)).filter(row=>
    [row.name,memberTitle(row,l).title,row.branch,providerName(row),row.role,latest(row).message].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
  const detail=m && last && !query.trim() && showMembers && !assign;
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
  const nav = [
    ["members",l("成员","Team"),Users,approvals.length],
    ["feed",l("消息板","Board"),MessagesSquare,0],
    ["agenda",l("计划","Plans"),CalendarClock,queued.length],
    ["browser",l("验证","Checks"),MonitorCheck,0],
  ] as const;
  const reviewing = last && readyForReview(team,last);
  return <div ref={panel} className="mb-surface-pane zt-team zt-panel" data-testid="team-panel">
    {team.error && <div className="zt-notice" role="alert">{team.error}</div>}
    {section==="members" && !assign && !!approvals.length && <button className="zt-pending" onClick={()=>reveal(approvals[0].interaction_id)}>
      <CircleAlert size={15}/>{approvals.length+l(" 项待处理"," pending")}
      <span>{l("定位审批","Show approval")}</span><ChevronRight size={14}/></button>}
    {workspace ? <SwarmWorkspace {...{team,trees,checkout,providers,onWorkflow}}/> :
    <div className="zt-nav" role="group" aria-label={l("团队视图","Team views")}>
      {nav.map(([key,label,Icon,count])=>key==="browser" && !browserEnabled ? null :
        <button key={key} aria-pressed={section===key} data-testid={key==="agenda" ? "agenda-open" : "team-"+key+"-tab"}
          onClick={()=>{setAssign(false);if(key==="members")pick("");else visit(key);}}>
          <Icon size={15}/>{label}{!!count && <i>{count}</i>}</button>)}
    </div>}
    <div hidden={section!=="agenda"}>
      <TeamAgenda providers={providers} team={team} trees={trees} checkout={checkout} pick={pick}
        onInterview={()=>{setAssign(false);search("");visit("members");}}/>
    </div>
    {section==="feed" && <TeamFeed team={team} pick={pick} forward={(id,note)=>{
      pick(id);
      setDrafts(old=>({...old,[id]:[old[id],note].filter(Boolean).join("\n\n")}));
      requestAnimationFrame(()=>input.current?.focus());
    }}/>}
    {showMembers && <>
      <div className="zt-row zt-toolbar">
        <strong>{assign ? l("新建派工","New assignment") : l("团队成员","Members")}
          {!assign && <span> {members.length}</span>}</strong>
        {!assign && <button className="zt-link" data-testid="team-new-swarm" onClick={()=>team.suggestSwarm("","launch")}>
          <Orbit size={15}/>{l("新建 Swarm","New Swarm")}</button>}
        <button className={assign?"zt-quiet":"zt-primary"} onClick={()=>setAssign(!assign)} data-testid="team-add">
          {assign ? <><X size={14}/>{l("关闭","Close")}</> : <><Plus size={15}/>{l("派工","Assign")}</>}</button>
      </div>
      {assign && <Dispatch providers={providers} team={team} trees={trees} checkout={checkout}
        onDone={()=>{search("");setAssign(false);}}/>}
      {!assign && <>
        <GroupLinks team={team}/>
        <SwarmLinks team={team}/>
        {!!members.length && <div className="zt-directory">
          {members.length<=3 && <strong>{l("成员列表","Roster")}</strong>}
          {members.length>3 && <label className="zt-search"><Search size={15}/>
          <input data-testid="team-search" type="search" value={query} onChange={e=>search(e.target.value)}
            aria-label={l("查找成员","Find members")} placeholder={l("查找成员、分支或任务","Find member, branch or task")}/></label>}
          <button className="zt-quiet" aria-pressed={treeView} onClick={()=>tree(!treeView)}>
            <GitFork size={14}/>{l("关系","Relations")}</button>
        </div>}
        {treeView && !!members.length && <strong className="zt-root"><GitFork size={15}/>Agent · {l("协调者","Coordinator")}</strong>}
        {!members.length && !team.swarmDraft && !team.swarms.length && <div className="zt-empty"><Users size={26}/>
          <strong>{l("从一项任务开始","Start with a task")}</strong>
          <p>{l("派给开发、测试或只读评审。成员回复和审批会回到当前聊天。","Assign a developer, tester or reviewer. Replies and approvals return to this chat.")}</p>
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
      {!/^(helper|goal):/.test(m.turns[0].area) && <form className="zt-message" onSubmit={async e => {
        e.preventDefault();
        if (!draft.trim() || draft.length>4000 || last.active) return;
        if (await team.act({ action: "message", member: m.id, previous: last.turn_id, message: draft })) {
          setDrafts(prev => ({...prev, [m.id]: ""}));
        }
      }}>
        {history && history!=="all" && history!==last.turn_id &&
          <small>{l("正在查看历史记录。新消息将接续最新回合。","Viewing history. Messages continue the latest turn.")}</small>}
        <textarea ref={input} rows={draft.length>160 ? 5 : 2} aria-label={l("发送给成员","Message member")} maxLength={4000}
          placeholder={"@" + m.name} value={draft} onChange={e => setDrafts({...drafts, [m.id]: e.target.value})}/>
        <div className="zt-row"><small>{last.active ? l("当前回合结束后可发送","Send after this turn") : "@" + m.name}</small>
          {draft.length>4000 && <small role="alert">{draft.length} / 4000</small>}
          <button className="zt-primary" disabled={!draft.trim() || draft.length>4000 || team.busy || last.active}><Send size={13}/>{l("发送","Send")}</button></div>
      </form>}
      {delivery && <Walkthrough team={team} member={m} initial={delivery} close={()=>setDelivery("")}/>}
    </section>}
    {browserEnabled && <BoardChecks providers={providers} key={JSON.stringify([team.project,team.parent,checkout])}
      visible={section==="browser"} recent={showMembers && !assign && !query.trim()}
      team={team} trees={trees} checkout={checkout}/>}
  </div>;
}
