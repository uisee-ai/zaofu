import { useState } from "react";
import { CalendarClock, MessagesSquare } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";
import { latest, useTeamText, type AgentTeam, type Member } from "./useAgentTeam";

const time = (at:number) => new Date(at*1000).toLocaleString();

export function TeamAgenda({team, trees, providers, checkout, pick, onInterview}: {
  team:AgentTeam; trees:ChatWorktree[]; providers?:Backend[]; checkout?:string; pick:(id:string)=>void; onInterview:()=>void;
}) {
  const l = useTeamText();
  const [mode, switchMode] = useState("timer");
  const [choice, choose] = useState("");
  const [source, select] = useState("");
  const [text, write] = useState("");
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
  const tasks = team.agenda.map(job=>{
    const waiting = job.phase==="pending";
    const from = team.members.find(m=>m.id===job.related);
    const params = {id:job.id,checkout_id:job.checkout_id};
    return <article className="zt-block" key={job.id} data-testid="agenda-job" data-phase={job.phase}>
      <div className="zt-row"><strong>{from ? l("验收后","After acceptance")+" · "+from.name :
        job.delay+" s × "+job.count} · {job.branch}</strong>
        <span className="zt-status">{l(labels[job.phase],job.phase)} {job.runs.length}/{job.count}</span></div>
      <span>{job.message}</span>
      <small>{job.backend} · {waiting && !from ? l("下次","Next")+" "+time(job.due) : l("截止","Deadline")+" "+time(job.expires)}</small>
      {job.reason && <small role="alert">{job.reason}</small>}
      <div className="zt-row">{job.runs.map(run=>{
        const m = team.members.find(m=>m.id===run.member);
        const t = m?.turns.find(t=>t.turn_id===run.turn);
        return <button key={run.turn} onClick={()=>pick(run.member)} title={run.turn}>
          {new Date(run.at*1000).toLocaleTimeString()} · {t?.state || "…"}</button>;
      })}
      {waiting && !job.armed && <button data-testid="agenda-resume" disabled={team.busy}
        onClick={()=>void team.act({...params,action:"agenda_resume",confirmed:true})}>
        {l("重新授权并恢复","Renew and resume")}</button>}
      {waiting && <button data-testid="agenda-cancel" disabled={team.busy}
        onClick={()=>void team.act({...params,action:"agenda_cancel"})}>
        {l("取消后续派工","Cancel future runs")}</button>}</div>
    </article>;
  });
  return <details className="zt-block">
    <summary data-testid="agenda-open"><CalendarClock size={15}/> {l("定时、接续与访谈","Schedule, handoff & interview")}
      {pending.length>0 && " · "+pending.length+l(" 待派工"," pending")}</summary>
    {pending.some(j=>!j.armed) && <small role="alert">{l("后台授权已中断，请检查任务。","Background authorization interrupted.")}</small>}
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
      }
    }}>
      <div className="zt-pair">
        <label>{l("方式","Mode")}<select data-testid="agenda-mode" value={mode} onChange={e=>switchMode(e.target.value)}>
          <option value="timer">{l("定时只读","Scheduled review")}</option>
          <option value="after">{l("验收后评审","After acceptance")}</option>
          <option value="interview">{l("需求访谈","Interview")}</option>
        </select></label>
        <label>{l("工具","Provider")}<select name="backend"><ProviderOptions options={options}/></select></label>
      </div>
      {after ? <label>{l("绑定上游回合","Upstream turn")}<select data-testid="agenda-upstream" value={source} onChange={e=>select(e.target.value)} required>
        <option value="">{l("选择成员及版本","Choose member and version")}</option>
        {members.map(m=><option key={m.id} value={latest(m).turn_id}>{m.name} · {m.branch} · {latest(m).turn_id.slice(-6)}</option>)}
      </select></label> : <label>{l("工作树","Checkout")}<select data-testid="agenda-tree" value={tree?.id||""} onChange={e=>choose(e.target.value)}>
        {trees.map(t=><option value={t.id} key={t.id}>{t.branch || t.name}</option>)}
      </select></label>}
      {mode==="timer" && <div className="zt-pair">
        <label>{l("间隔秒数","Interval (s)")}<input type="number" required min={5} max={86400} data-testid="agenda-delay" value={delay||""} onChange={e=>setDelay(+e.target.value)}/></label>
        <label>{l("次数","Runs")}<input type="number" required min={1} max={8} data-testid="agenda-count" value={count||""} onChange={e=>setCount(+e.target.value)}/></label>
      </div>}
      <textarea data-testid="agenda-message" required maxLength={1500} rows={2} value={text} onChange={e=>write(e.target.value)}
        placeholder={interview ? l("描述需求，先查代码再逐题确认","Describe a feature to clarify") : l("希望检查什么？","What should be reviewed?")}/>
      <small>{interview ? l("只读查看代码，向你逐题提问。可将结论加入草稿。","Read-only questions with a draft summary.") :
        l("仅本地后台只读派工。切换提交后拦截，重启后需重新授权。已派工的成员可单独停止。",
          "Local read-only dispatch. HEAD changes block it. Renew after restart. Stop running members separately.")}</small>
      <button data-testid="agenda-submit" className="zt-primary" disabled={!tree || team.busy || !text.trim() || !options.some(p=>!p.reason)}>
        {interview ? l("开始访谈","Start interview") : l("确认只读派工","Confirm read-only dispatch")}</button>
    </form>
    {tasks}
  </details>;
}

export function TeamFeed({team,pick,forward}:{team:AgentTeam;pick:(id:string)=>void;forward:(id:string,note:string)=>void}) {
  const [recipient,choose]=useState("");
  const targets=team.members.filter(m=>!latest(m).active && !/^(goal|helper):/.test(m.turns[0].area));
  const l=useTeamText();
  const events=team.members.flatMap(member=>member.turns.map(turn=>({member,turn})))
    .sort((a,b)=>(b.turn.updated_at||b.turn.created).localeCompare(a.turn.updated_at||a.turn.created));
  return <div className="zt-history" data-testid="team-feed">
    <label>{l("转交给成员，编辑后再发送","Forward to a member. Review before sending.")}
      <select data-testid="feed-recipient" value={recipient} onChange={e=>choose(e.target.value)}>
        <option value="">{l("选择接收人","Choose recipient")}</option>
        {targets.map(m=><option key={m.id} value={m.id}>{m.name} · {m.branch}</option>)}
      </select></label>
    {events.map(({member:m,turn:t})=>
    <article key={t.turn_id}><div className="zt-row">
      <button onClick={()=>pick(m.id)}><MessagesSquare size={14}/>{m.name}</button>
      <small>{m.branch} · {t.acceptance?l("已验收","Accepted"):t.state}</small>
    </div>
    <p>{t.message}</p>{t.answer && <p>{t.answer}</p>}
    {t.answer && t.state==="completed" && recipient!==m.id && targets.some(r=>r.id===recipient) &&
      <button data-testid="feed-forward" onClick={()=>forward(recipient,
        l("仅供参考，请独立复核","Reference only. Verify independently")+" · "+m.name+" · "+m.branch+" · "+t.turn_id+"\n"+t.answer)}>
        {l("引用到消息","Quote in message")}</button>}
    <small>{new Date(t.updated_at||t.created).toLocaleString()}</small></article>)}</div>;
}

export function InterviewActions({team,member,apply}:{team:AgentTeam;member:Member;apply:(text:string)=>void}) {
  const l=useTeamText();
  const last=latest(member);
  if (member.turns[0].purpose!=="interview" || last.state!=="completed") return null;
  return <div className="zt-row">
    <button data-testid="interview-finish" disabled={team.busy} onClick={()=>void team.act({
      action:"message",member:member.id,previous:last.turn_id,
      message:l("结束访谈。按已确认内容总结目标、非目标和可验证的验收标准。标出未决项，不修改文件。",
        "Finish. Summarize agreed goals, exclusions, acceptance criteria and open questions. No edits."),
    })}>{l("结束访谈并总结","Finish and summarize")}</button>
    <button data-testid="interview-draft" disabled={!last.answer} onClick={()=>apply(last.answer)}>
      {l("加入父聊天草稿","Append to parent draft")}</button>
  </div>;
}
