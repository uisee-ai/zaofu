import { useState } from "react";
import { ArrowRight, Settings2, ShieldCheck, Users } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";
import { type AgentTeam, useTeamText } from "./useAgentTeam";

export type LaunchOptions = {trees: ChatWorktree[]; checkout?: string; providers?: Backend[]};

function sizeFor(goal:string) {
  const match = /(?:^|[^0-9])([1-6一二三四五六两])\s*(?:[名个位组]?\s*(?:作者|成员|工作者)|人|workers?\b|authors?\b|agents?\b)/i.exec(goal);
  if (match) return Number(match[1]) || (match[1]==="两" ? 2 : "一二三四五六".indexOf(match[1])+1);
  return Math.min(6,Math.max(2,goal.split(/[、;；\n]/).filter(s=>s.trim()).length));
}

export function SwarmLaunch({team,trees,checkout,providers}: LaunchOptions & {team:AgentTeam}) {
  const l = useTeamText();
  const draft = team.swarmDraft!;
  const options = optionsFor(providers,"team");
  const [goal,edit] = useState(draft.text);
  const [count,resize] = useState(sizeFor(draft.text));
  const [writers,write] = useState(false);
  const [base,choose] = useState(checkout);
  const tree = trees.find(t=>t.id===base) || trees.find(t=>!t.linked);
  const linked = trees.filter(t=>t.linked && t.id!==tree?.id);
  const used = new Set(team.members.map(m=>m.name.toLowerCase()));
  const unique = (name:string) => {
    let value=name;
    for(let i=2;used.has(value.toLowerCase());i++) value=name+"-"+i;
    return value;
  };
  const roster = Array.from({length:count},(_,i)=>i);
  const ready = tree && goal.trim() && goal.length<=600 && options.some(o=>!o.reason) && (!writers || linked.length>=count);
  return <form className="zt-form zs-launch" data-testid="swarm-launch" onSubmit={async event=>{
    event.preventDefault();
    if(!ready || !tree) return;
    const form = new FormData(event.currentTarget);
    const value = (key:string) => String(form.get(key)||"").trim();
    const workers=roster.map(i=>{
      const name=value("worker"+i);
      if(!writers) return {name};
      const selected=linked.find(t=>t.id===value("tree"+i));
      return {name,checkout_id:selected?.id,head:selected?.head,files:value("files"+i).split("\n").map(f=>f.trim()).filter(Boolean),
        test:value("test"+i)};
    });
    await team.act({action:"swarm_launch",confirmed:true,quality:!!value("quality"),backend:value("backend"),workers,
      label:value("label"),goal:goal.trim(),lead:value("lead"),qa:value("qa"),checkout_id:tree.id,head:tree.head,
      mode:writers?"execute":"ask",...(writers ? {integration_test:value("integration")} : {design:value("design")})});
  }}>
    <header><h2>{l("新建 Swarm","New Swarm")}</h2>
      <small>{l("协调者拆分任务，作者并行完成，复核者独立检查。","A coordinator assigns parallel work to authors. A verifier reviews the result.")}</small>
    </header>
    <label>{l("共享目标","Shared goal")}<textarea data-testid="launch-goal" rows={3} autoFocus placeholder={l("描述目标、范围和验收标准","Describe the goal, boundaries and acceptance criteria")} required maxLength={600}
      value={goal} onChange={e=>edit(e.target.value)}/></label>
    {goal.length>600 && <small role="alert">{l("请将共享目标缩短到 600 字以内。","Shorten the goal to 600 characters.")} {goal.length}/600</small>}
    {!tree && <small role="alert">{l("需要可用的 Git 工作树。","Choose an available Git worktree.")}</small>}
    <section className="zs-composition">
      <span><Users size={16}/>{l("团队配置","Team setup")}</span>
      <strong>1 {l("协调","lead")} + {count} {l("作者","authors")} + 1 {l("复核","verifier")}</strong>
    </section>
    <div className="zt-pair">
      <label>{l("作者人数","Authors")}<select data-testid="launch-count" value={count} onChange={e=>resize(+e.target.value)}>
        {[1,2,3,4,5,6].map(n=><option key={n}>{n}</option>)}</select></label>
      {!writers && <label>{l("只读协作方式","Read-only method")}<select name="design">
        <option value="">{l("常规汇总","Standard summary")}</option>
        <option value="review">{l("终稿复核","Final review")}</option>
        <option value="risk">{l("风险分工与终稿复核","Risk assignments and final review")}</option>
      </select></label>}
    </div>
    <label className="zs-inline"><input type="checkbox" data-testid="launch-writers" checked={writers}
      onChange={e=>write(e.target.checked)}/>{l("在独立工作树写入，逐次审批","Write in isolated worktrees with approvals")}</label>
    {writers && linked.length<count && <small role="alert">{l("每位作者需一个独立工作树。","One linked worktree per author is required.")}</small>}
    <div className="zt-pair">
      <label>{l("频道名称","Channel name")}<input name="label" required maxLength={64}
        defaultValue={"Swarm "+draft.nonce.slice(0,6)}/></label>
      <label>{l("执行工具","Provider")}<select name="backend" required><ProviderOptions options={options}/></select></label>
    </div>
    <details open={writers || undefined} className="zs-advanced"
      onInvalidCapture={e=>{e.currentTarget.open=true;}}>
      <summary><Settings2 size={15}/>{l("成员与工作树","Members and checkouts")} · {tree?.branch || tree?.name}</summary>
      <label>{l("只读工作树","Review checkout")}<select value={tree?.id||""} onChange={e=>choose(e.target.value)}>
        {trees.map(t=><option key={t.id} value={t.id}>{t.branch||t.name} · {t.head.slice(0,7)}</option>)}
      </select></label>
    <div className="zt-pair">
      <label>{l("协调","Coordinator")}<input required name="lead" maxLength={40} defaultValue={unique("PM")}/></label>
      <label>{l("复核","Verifier")}<input required name="qa" maxLength={40} defaultValue={unique("QA")}/></label>
    </div>
    <div className={writers ? "" : "zt-pair"}>{roster.map(i=><div key={i}>
      <label>{l("作者","Worker")} {i+1}<input name={"worker"+i} required maxLength={40} defaultValue={unique("Worker-"+(i+1))}/></label>
      {writers && <fieldset>
        <label>{l("工作树","Checkout")}<select name={"tree"+i} defaultValue={linked[i]?.id} required>
          {linked.map(t=><option key={t.id} value={t.id}>{t.branch} · {t.head.slice(0,7)}</option>)}
        </select></label>
        <label>{l("授权文件，每行一个","Allowed files, one per line")}<textarea name={"files"+i} required rows={2}/></label>
        <label>{l("独立测试","Regression")}<input name={"test"+i} required/></label>
      </fieldset>}
    </div>)}</div>
      {writers && <label>{l("组合测试","Integration test")}<input name="integration" required={count>1}/></label>}
    </details>
    <label className="zs-inline"><input type="checkbox" data-testid="launch-quality" name="quality" defaultChecked/>
      {l("核对业务假设、边界和终稿","Check assumptions, boundaries and final output")}</label>
    <small className="zs-sharing"><ShieldCheck size={16}/>{l("创建频道并在后台派工，最多 1 小时、48 轮。只共享目标与看板记录，不共享私聊。",
      "Create a Channel and dispatch in the background for up to one hour and 48 turns. Share the goal and board posts only.")}</small>
    <button type="submit" data-testid="launch-confirm" className="zt-primary" disabled={team.busy||!ready}>
      {l("确认并启动","Confirm and launch")} · {count+2} {l("人","members")} <ArrowRight size={15}/></button>
  </form>;
}
