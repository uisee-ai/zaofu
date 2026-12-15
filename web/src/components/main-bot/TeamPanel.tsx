import { useRef, useState } from "react";
import { ArrowUpRight, AtSign, Check, ChevronRight, GitBranch, GitFork, Plus, Send, Square, Users } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { latest, providerName, useTeamText, type AgentTeam, type Member, type TeamTurn } from "./useAgentTeam";
import { Walkthrough } from "./Walkthrough";
import { BoardChecks } from "./BoardChecks";
import { optionsFor, ProviderOptions, useProviders, type Backend } from "./ProviderOptions";
import { TeamAgenda, InterviewActions, TeamFeed } from "./TeamAgenda";
import "./TeamPanel.css";

const pending = (turn: TeamTurn) => turn.interactions.some(i => i.status === "pending");

function Status({turn}: {turn: TeamTurn}) {
  const l = useTeamText();
  const label = turn.acceptance ? l("已验收", "Accepted") : pending(turn) ? l("等待审批", "Needs input")
    : turn.active ? l("进行中", "Running") : turn.state === "completed" ? l("已回复", "Replied")
    : turn.state === "cancelled" ? l("已停止", "Stopped") : l("未完成", "Unfinished");
  return <span className="zt-status" data-tone={pending(turn) ? "wait" : turn.acceptance ? "done" : turn.active ? "live" : ""}>{label}</span>;
}

function Outcome({turn}: {turn: TeamTurn}) {
  const l = useTeamText();
  const approvals = turn.interactions.filter(i => i.kind === "tool_approval");
  if (!approvals.length && turn.active) return null;
  const results = new Map<string,number>();
  for (const item of approvals) {
    const decision = item.response?.decision;
    const label = item.status === "pending" ? l("待批","Pending")
      : item.status === "cancelled" ? l("已取消","Cancelled")
      : item.status === "expired" ? l("已过期","Expired")
      : item.status === "answered" && decision === "decline" ? l("已拒绝","Declined")
      : item.status === "answered" && (decision === "allow_once" || decision === "allow_session")
        ? l("已批准","Approved") : l("未确认","Unconfirmed");
    results.set(label, (results.get(label) ?? 0) + 1);
  }
  const changed = turn.changed_files;
  return <small className="zt-outcome" data-testid="team-outcome">
    {Array.from(results, ([label, count]) => label + (count > 1 ? " ×" + count : "")).join(" · ")}
    {results.size > 0 && " · "}
    {turn.active ? l("等待核验","Awaiting check") : changed == null ? l("文件未核验","Files unverified")
      : l(`本轮净变更 ${changed} 个文件`, `Net file changes: ${changed}`)}
  </small>;
}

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
    <div className="zt-row"><strong>{l("派工", "Assign work")}</strong><small>{l("独立会话", "Separate thread")}</small></div>
    <label>{l("成员名", "Member name")}<input required maxLength={48} name="name" placeholder={l("例如 小林", "e.g. Lin")}/></label>
    <div className="zt-pair">
      <label>{l("角色", "Role")}<select name="role" value={role} onChange={e => setRole(e.target.value)}>
        <option value="develop">{l("开发 · Ask", "Develop · Ask")}</option>
        <option value="test">{l("测试 · Ask", "Test · Ask")}</option>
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
    <label>{l("工作树", "Worktree")}<select name="checkout" value={treeId} required onChange={e => setTree(e.target.value)}>
      <option value="">{l("选择工作树", "Choose worktree")}</option>
      {trees.map(t => <option key={t.id} value={t.id}>{t.branch || t.name} · {t.head.slice(0,7)}
        {!t.linked && l(" · 主目录"," · primary")}</option>)}
    </select></label>
    <small>{tree?.path || l("请先在分支菜单创建或选择工作树", "Create or select a worktree in the branch menu first.")}</small>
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

function History({member, members, open}: {member: Member; members: Member[]; open: (turn: TeamTurn) => void}) {
  const l = useTeamText();
  return <div className="zt-history">{[...member.turns].reverse().map(t =>
    <article key={t.turn_id}>
      <div className="zt-row"><strong>{t.action === "revise" ? l("要求修改", "Revision") + " · " + t.area
        : t.action === "message" ? "@" + member.name : l("派工", "Assignment")}</strong>
        <time>{new Date(t.created).toLocaleTimeString()}</time></div>
      <p>{t.message}</p>
      <Outcome turn={t}/><HelperList turn={t} members={members}/>
      {t.interactions.map(i => <details key={i.interaction_id + i.revision}>
        <summary>{String(i.request.tool || i.kind)} · {String(i.response?.decision || i.status)}</summary>
        <pre>{JSON.stringify(i.request.input ?? i.request, null, 2)}</pre>
      </details>)}
      {t.answer && <p className="zt-answer">{t.answer}</p>}
      <div className="zt-row"><Status turn={t}/>
        {t.state === "completed" && <button onClick={() => open(t)}>Walkthrough <ArrowUpRight size={14}/></button>}
      </div>
    </article>)}</div>;
}

export function TeamSummary({team, open}: {team: AgentTeam; open: () => void}) {
  const l = useTeamText();
  const [delivery, setDelivery] = useState("");
  const selected = team.members.find(m => m.turns.some(t => t.turn_id === delivery));
  return <section className="zt-team zt-summary" data-testid="team-summary">
    <div className="zt-row"><strong className="zt-title"><Users size={16}/>{l("团队派工","Team assignments")}</strong>
      <button onClick={open}>Team · {team.members.length} <ChevronRight size={14}/></button></div>
    <GroupLinks team={team}/>
    {team.members.map(m => {
      const t = latest(m);
      return <article key={m.id}>
        <div className="zt-row"><b>{m.name} · {providerName(m)}</b><Status turn={t}/></div>
        <small><GitBranch size={12}/> {m.branch}</small><Outcome turn={t}/>
        <p>{t.action === "revise" && l("要求修改 · ","Revision · ")}{t.message.split("\n")[0]}</p>
        {t.answer && <p className="zt-answer">{t.answer}</p>}
        {t.state === "completed" && <button className="zt-link" onClick={() => setDelivery(t.turn_id)}>
          Walkthrough · v{m.turns.filter(t => t.state === "completed").length} <ArrowUpRight size={14}/></button>}
      </article>;
    })}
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

export function TeamPanel({team, trees, checkout, shell, toDraft, returnToChat, browserEnabled}: {
  toDraft: (text:string)=>void;
  team: AgentTeam; trees: ChatWorktree[]; checkout?: string; shell: React.RefObject<HTMLElement>; browserEnabled?: boolean; returnToChat: () => void;
}) {
  function reveal(id: string) {
    returnToChat();
    requestAnimationFrame(() => {
      const card = shell.current?.querySelector<HTMLElement>(`[data-recovery-id="${CSS.escape(id)}"]`);
      card?.scrollIntoView({block:"center"});
      card?.querySelector("button")?.focus({preventScroll:true});
    });
  }
  const l = useTeamText();
  const [view, setView] = useState("members");
  const providers = useProviders(team.project, team.parent);
  const selected = team.focused;
  const select = team.focus;
  const [assign, setAssign] = useState(false);
  const [delivery, setDelivery] = useState("");
  const [drafts, setDrafts] = useState<Record<string,string>>({});
  const input = useRef<HTMLTextAreaElement>(null);
  const {members, approvals} = team;
  const m = members.find(row => row.id === selected) || members[members.length - 1];
  const last = m && latest(m);
  const role = (row: Member) => row.role === "review" ? l("只读评审", "Read only") :
    row.role === "test" ? l("测试", "Test") : l("开发", "Develop");
  const relation = (row: Member) => {
    const origin = row.turns[0];
    const source = members.find(member => member.turns.some(t => t.turn_id === origin.previous));
    if (!source) return null;
    if (origin.area?.startsWith("helper:")) return <small>↳ {l("协助","Assisting")} {source.name}</small>;
    if (origin.area?.startsWith("after:")) return <small>↳ {l("接续验收","After")} {source.name}</small>;
  };
  const pick = (id: string) => { select(id); setAssign(false); setDelivery(""); if (view==="feed") setView("members"); };
  const done = () => { setAssign(false); select(""); setView("members"); };
  const ready = m && [...m.turns].reverse().find(t => t.state === "completed");
  const target = last?.interactions.find(i => i.status === "pending");
  const draft = drafts[m?.id] || "";
  return <div className="mb-surface-pane zt-team" data-testid="team-panel">
    <div className="zt-row">
      <strong className="zt-title"><Users size={17}/>Team <small>{members.length}</small></strong>
      <small>{approvals.length ? approvals.length + l(" 项待处理", " pending") : l("没有待处理事项", "All caught up")}</small>
      {m && <button onClick={() => setAssign(!assign)} data-testid="team-add"><Plus size={14}/>{assign ? l("收起","Close") : l("派工","Assign")}</button>}
    </div>
    <GroupLinks team={team}/>
    <TeamAgenda providers={providers} team={team} trees={trees} checkout={checkout} pick={pick} onInterview={()=>{
      setAssign(false); setView("members");
      requestAnimationFrame(()=>input.current?.scrollIntoView({block:"nearest"}));
    }}/>
    {browserEnabled && <BoardChecks providers={providers} key={JSON.stringify([team.project,team.parent,checkout])} team={team} trees={trees} checkout={checkout}/>}
    {team.error && <div role="alert">{team.error}</div>}
    {(assign || !m) && <Dispatch providers={providers} team={team} trees={trees} checkout={checkout} onDone={done}/>}
    {m && !assign && <>
      <div className="zt-tabs">{[["members",l("成员","Members")],["tree",l("关系","Relations")],["activity",l("活动","Activity")],["feed",l("消息板","Board")]].map(([id,title]) =>
        <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{title}</button>)}</div>
      {view === "tree" && <strong className="zt-root"><GitFork size={15}/> Agent · {l("协调者","Coordinator")}</strong>}
      {view==="feed" ? <TeamFeed team={team} pick={pick} forward={(id,note)=>{
        pick(id);
        setDrafts(old=>({...old,[id]:[old[id],note].filter(Boolean).join("\n\n")}));
        requestAnimationFrame(()=>input.current?.focus());
      }}/> : <>
      <div className={"zt-members " + (view === "tree" ? "zt-tree" : "")}>
        {members.map(row => <button key={row.id} data-testid="team-member"
          aria-pressed={m.id === row.id} onClick={() => pick(row.id)}>
          <span className="zt-avatar" data-role={row.role}>{row.name.slice(0,1).toUpperCase()}</span>
          <span className="zt-grow"><b>{row.name} · {role(row)}</b><small>{providerName(row)} · {row.branch}</small><Outcome turn={latest(row)}/>{view === "tree" && relation(row)}</span>
          <Status turn={latest(row)}/></button>)}
      </div>
      {view === "activity" ? <History member={m} members={members} open={t => {select(m.id);setDelivery(t.turn_id);}}/> :
        <section className="zt-block">
          <div className="zt-row"><b>{m.name}</b><Status turn={last}/></div>
          <div className="zt-root"><GitBranch size={14}/><code>{m.branch}</code></div>
          <p>{last.message}</p>
          <Outcome turn={last}/><HelperList turn={last} members={members}/>
          {last.answer && <p className="zt-answer">{last.answer}</p>}
          {last.interactions.map(i => <details key={i.interaction_id + i.revision}>
            <summary>{l("审批记录","Approval")} · {String(i.response?.decision || i.status)}</summary>
            <pre>{JSON.stringify(i.request.input || i.request, null, 2)}</pre></details>)}
          {target && <button onClick={() => reveal(target.interaction_id)}>{l("定位父聊天原卡","Show in parent chat")} <ChevronRight size={14}/></button>}
          {ready && <button className="zt-link" data-testid="open-walkthrough" onClick={() => {select(m.id);setDelivery(ready.turn_id);}}>
            <Check size={15}/>Walkthrough · v{m.turns.filter(t=>t.state==="completed").length}<ArrowUpRight size={14}/></button>}
          <div className="zt-row">
            {!/^(helper|goal):/.test(m.turns[0].area) && <button onClick={() => input.current?.focus()}><AtSign size={13}/>{l("发消息","Message")}</button>}
            {last.active && <button className="zt-stop" disabled={team.busy} onClick={() => void team.stop(last)}>
              <Square size={12}/>{l("停止成员","Stop member")}</button>}
          </div>
        </section>}
      <InterviewActions team={team} member={m} apply={text=>{toDraft(text);returnToChat();}}/>
      {!/^(helper|goal):/.test(m.turns[0].area) && <form className="zt-message" onSubmit={async e => {
        e.preventDefault();
        if (!draft.trim() || draft.length>4000 || last.active) return;
        if (await team.act({ action: "message", member: m.id, previous: last.turn_id, message: draft })) {
          setDrafts(prev => ({...prev, [m.id]: ""}));
        }
      }}>
        <textarea ref={input} rows={2} aria-label={l("发送给成员","Message member")} maxLength={4000}
          placeholder={"@" + m.name} value={draft} onChange={e => setDrafts({...drafts, [m.id]: e.target.value})}/>
        <div className="zt-row"><small>{last.active ? l("当前回合结束后可发送","Send after this turn") : "@" + m.name}</small>
          {draft.length>4000 && <small role="alert">{draft.length} / 4000</small>}
          <button className="zt-primary" disabled={!draft.trim() || draft.length>4000 || team.busy || last.active}><Send size={13}/>{l("发送","Send")}</button></div>
      </form>}
      </>}
      {delivery && <Walkthrough team={team} member={m} initial={delivery} close={() => setDelivery("")}/>}
    </>}
  </div>;
}
