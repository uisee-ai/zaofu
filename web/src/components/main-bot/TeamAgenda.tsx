import { useState } from "react";
import { CalendarClock, GitPullRequest, MessagesSquare, Plus, X } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";
import { latest, useTeamText, type AgentTeam, type Member } from "./useAgentTeam";

import { canMessage } from "./MemberComposer";
import { MemberIcon, MemberLabel, quoteReply, replyText, Status } from "./TeamIdentity";

const time = (at:number) => new Date(at*1000).toLocaleString();

export function TeamAgenda({team, trees, providers, checkout, pick, onInterview}: {
  team:AgentTeam; trees:ChatWorktree[]; providers?:Backend[]; checkout?:string; pick:(id:string,turn?:string)=>void; onInterview:()=>void;
}) {
  const l = useTeamText();
  const [compose,setCompose]=useState<boolean>();
  const [mode, switchMode] = useState("timer");
  const [choice, choose] = useState("");
  const [source, select] = useState("");
  const [drafts,setDrafts] = useState<Record<string,string>>({});
  const text = drafts[mode] || "";
  const write = (value:string) => setDrafts(old=>({...old,[mode]:value}));
  const [delay, setDelay] = useState(60);
  const [count, setCount] = useState(1);
  const options = optionsFor(providers, "team");
  const members = team.members.filter(m=>!m.turns[0].area?.startsWith("helper:") &&
    !!latest(m).current_attempt_id && (latest(m).active || latest(m).state==="completed"));
  const after = mode==="after", interview = mode==="interview";
  const member = members.find(m=>latest(m).turn_id===source);
  const tree = trees.find(t=>t.id===(after ? member?.checkout_id : choice || checkout || trees[0]?.id));
  const pending = team.agenda.filter(job=>job.phase==="pending");
  const labels:Record<string,string> = {pending:"待派工",dispatched:"已派工",blocked:"已拦截",cancelled:"已取消",expired:"已到期"};
  const expanded=compose ?? !team.agenda.length;
  const tasks = [...team.agenda].sort((a,b)=>Number(b.phase==="pending")-Number(a.phase==="pending")).map(job=>{
    const waiting=job.phase==="pending";
    const from=team.members.find(m=>m.id===job.related);
    const params={id:job.id,checkout_id:job.checkout_id};
    const Icon=job.kind==="after"?GitPullRequest:CalendarClock;
    return <article className="zt-job" key={job.id} data-testid="agenda-job" data-phase={job.phase}>
      <div className="zt-row"><strong><Icon size={15}/> {job.kind==="after" ? l("验收接续","Handoff") :
        l("每 "+job.delay+" 秒","Every "+job.delay+" s")} · {job.runs.length}/{job.count}</strong>
        <span className="zt-status" data-tone={waiting?"wait":job.phase==="blocked"?"error":""}>
          {waiting && !job.armed ? l("需重新授权","Renew access") : l(labels[job.phase],job.phase)}</span></div>
      <small>{job.backend==="codex-headless"?"Codex":"Antigravity CLI"} · {job.branch}</small>
      <p>{job.message}</p>
      {from && <button className="zt-quiet" onClick={()=>pick(from.id,job.related_turn)}>
        {l("上游","Source")} · {from.name} ↗</button>}
      {waiting && <small>{job.kind==="timer" ? l("下次","Next")+" "+time(job.due) : l("截止","Deadline")+" "+time(job.expires)}</small>}
      {job.reason && <small role="alert">{job.reason}</small>}
      {job.runs.map((run,i)=>{
        const m = team.members.find(m=>m.id===run.member);
        const t = m?.turns.find(t=>t.turn_id===run.turn);
        return <button className="zt-run" key={run.turn} disabled={!t} onClick={()=>pick(run.member,run.turn)}
          data-testid="agenda-run" title={run.turn}>
          <span>#{i+1}　{new Date(run.at*1000).toLocaleTimeString()}</span>{t && <Status turn={t}/>} ↗</button>;
      })}
      {waiting && <div className="zt-row">
        {!job.armed && <button className="zt-primary" data-testid="agenda-resume" disabled={team.busy}
          onClick={()=>void team.act({...params,action:"agenda_resume",confirmed:true})}>
          {l("重新授权并恢复","Renew and resume")}</button>}
        <button data-testid="agenda-cancel" disabled={team.busy}
          onClick={()=>void team.act({...params,action:"agenda_cancel"})}>
          {l("取消后续派工","Cancel future runs")}</button>
      </div>}
    </article>;
  });
  return <section className="zt-schedules">
    <div className="zt-row zt-toolbar"><strong>{l("计划与访谈","Plans & interviews")}</strong>
      <button data-testid="agenda-new" aria-expanded={expanded} className={expanded?"zt-quiet":"zt-primary"} onClick={()=>setCompose(!expanded)}>
        {expanded ? <><X size={14}/>{l("收起","Close")}</> : <><Plus size={14}/>{l("新建","New")}</>}</button>
    </div>
    {pending.some(j=>!j.armed) && <small role="alert">{l("后台授权已中断，请检查任务。","Background authorization interrupted.")}</small>}
    <div hidden={!expanded}>
    <form className="zt-form zt-agenda" onSubmit={async e=>{
      e.preventDefault();
      if (!tree || !text.trim()) return;
      const backend = new FormData(e.currentTarget).get("backend");
      const input = {backend, checkout_id:tree.id, head:tree.head, message:text.trim()};
      if (await team.act(interview ? {...input,action:"interview"} :
        {...input,action:"agenda_create",confirmed:true,kind:mode,...(after && member ?
          {related:member.id,related_turn:source,related_attempt:latest(member).current_attempt_id} : {delay,count})})) {
        write("");
        if (interview) onInterview();
        else setCompose(false);
      }
    }}>
      <div className="zt-tabs" data-testid="agenda-mode" role="group" aria-label={l("方式","Mode")}>
        {([["timer",l("定时","Timer")],["after",l("验收接续","Handoff")],["interview",l("需求访谈","Interview")]] as const).map(([id,title])=>
          <button type="button" key={id} data-testid={"agenda-"+id} aria-pressed={mode===id} onClick={()=>switchMode(id)}>{title}</button>)}
      </div>
      <label>{l("执行工具","Provider")}<select name="backend"><ProviderOptions options={options}/></select></label>
      {after ? <label>{l("绑定上游回合","Upstream turn")}<select data-testid="agenda-upstream" value={source} onChange={e=>select(e.target.value)} required>
        <option value="">{l("选择成员及版本","Choose member and version")}</option>
        {members.map(m=><option key={m.id} value={latest(m).turn_id}>{m.name} · {m.branch} · {latest(m).turn_id.slice(-6)}</option>)}
      </select></label> : <label>{l("工作树","Checkout")}<select data-testid="agenda-tree" value={tree?.id||""} onChange={e=>choose(e.target.value)}>
        {trees.map(t=><option value={t.id} key={t.id}>{t.branch || t.name}</option>)}
      </select></label>}
      {after && !members.length && <small>{l("需要一个正在执行或已回复的成员。","Choose a running or completed member first.")}</small>}
      {mode==="timer" && <div className="zt-pair">
        <label>{l("间隔秒数","Interval (s)")}<input type="number" required min={5} max={86400} data-testid="agenda-delay" value={delay||""} onChange={e=>setDelay(+e.target.value)}/></label>
        <label>{l("次数","Runs")}<input type="number" required min={1} max={8} data-testid="agenda-count" value={count||""} onChange={e=>setCount(+e.target.value)}/></label>
      </div>}
      <textarea aria-label={interview?l("需求","Requirement"):l("检查任务","Review task")} data-testid="agenda-message" required maxLength={1500} rows={2} value={text} onChange={e=>write(e.target.value)}
        placeholder={interview ? l("描述需求，先查代码再逐题确认","Describe a feature to clarify") : l("希望检查什么？","What should be reviewed?")}/>
      <small className="zt-hint">{interview ? l("只读查看代码，向你逐题提问。可将结论加入草稿。","Read-only questions with a draft summary.") :
        l("仅本地后台只读派工。切换提交后拦截，重启后需重新授权。已派工的成员可单独停止。",
          "Local read-only dispatch. HEAD changes block it. Renew after restart. Stop running members separately.")}</small>
      <button data-testid="agenda-submit" className="zt-primary" disabled={!tree || team.busy || !text.trim() || !options.some(p=>!p.reason)}>
        {interview ? l("开始访谈","Start interview") : after ? l("确认验收后只读评审","Schedule after acceptance") : l("确认只读派工","Confirm read-only dispatch")}</button>
    </form>
    </div>
    {tasks}
  </section>;
}

export function TeamFeed({team,pick,forward,quote}:{quote:(text:string)=>void;team:AgentTeam;pick:(id:string,turn?:string)=>void;forward:(id:string,note:string)=>void}) {
  const [recipient,choose]=useState("");
  const targets=team.members.filter(m=>!latest(m).active && canMessage(team,m));
  const l=useTeamText();
  const events=team.members.flatMap(member=>member.turns.map(turn=>({member,turn})))
    .sort((a,b)=>(b.turn.updated_at||b.turn.created).localeCompare(a.turn.updated_at||a.turn.created));
  if (!events.length) return <div className="zt-empty"><MessagesSquare size={24}/>{l("派工后可以在这里转交回复。","Member replies will appear here.")}</div>;
  return <div className="zt-history zt-feed" data-testid="team-feed">
    <label className="zt-recipients">{l("转交给成员，编辑后再发送","Forward to a member. Review before sending.")}
      <select data-testid="feed-recipient" value={recipient} onChange={e=>choose(e.target.value)}>
        <option value="">{l("选择接收人","Choose recipient")}</option>
        {targets.map(m=><option key={m.id} value={m.id}>{m.name} · {m.branch}</option>)}
      </select></label>
    {events.map(({member:m,turn:t})=>
    <article key={t.turn_id}><div className="zt-row">
      <button className="zt-quiet" onClick={()=>pick(m.id,t.turn_id)}><MemberIcon member={m}/><MemberLabel member={m}/></button>
      <Status turn={t}/>
    </div>
    <small>{m.branch} · {new Date(t.updated_at||t.created).toLocaleString()}</small>
    <details><summary>{l("任务原文","Assignment")}</summary><p>{t.message}</p></details>
    {t.answer && <p>{replyText(t,l)}</p>}
    {t.answer && t.state==="completed" && <button className="zt-quiet" onClick={()=>quote(quoteReply(m,t,l))}>
      {l("引用到主对话","Quote in main chat")}</button>}
    {t.answer && t.state==="completed" && recipient!==m.id && targets.some(r=>r.id===recipient) &&
      <button data-testid="feed-forward" onClick={()=>forward(recipient,
        l("仅供参考，请独立复核","Reference only. Verify independently")+" · "+m.name+" · "+m.branch+" · "+t.turn_id+"\n"+replyText(t,l))}>
        {l("引用到消息","Quote in message")}</button>}
    </article>)}</div>;
}

export function InterviewActions({team,member,apply}:{team:AgentTeam;member:Member;apply:(text:string)=>void}) {
  const l=useTeamText();
  const last=latest(member);
  const [added,mark]=useState("");
  if (member.turns[0].purpose!=="interview" || last.state!=="completed") return null;
  return <div className="zt-row">
    <button data-testid="interview-finish" disabled={team.busy} onClick={()=>void team.act({
      action:"message",member:member.id,previous:last.turn_id,
      message:l("结束访谈。按已确认内容总结目标、非目标和可验证的验收标准。标出未决项，不修改文件。",
        "Finish. Summarize agreed goals, exclusions, acceptance criteria and open questions. No edits."),
    })}>{l("结束访谈并总结","Finish and summarize")}</button>
    <button data-testid="interview-draft" disabled={!last.answer || added===last.turn_id} onClick={()=>{apply(last.answer);mark(last.turn_id);}}>
      {added===last.turn_id ? l("已加入草稿","Added to draft") : l("加入父聊天草稿","Append to parent draft")}</button>
  </div>;
}
