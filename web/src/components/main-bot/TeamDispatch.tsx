import { useState } from "react";
import { GitBranch, Send, Settings2, ShieldCheck, User, Users } from "lucide-react";
import type { ChatWorktree } from "../../api/mainBotClient";
import { latest, useTeamText, type AgentTeam, type Member } from "./useAgentTeam";
import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";
import { SwarmLaunch, type LaunchOptions } from "./SwarmLaunch";

function linkKey(member: Member) {
  const t = latest(member);
  return [t.turn_id, t.active ? t.current_attempt_id : t.acceptance?.id].join("/");
}

function SingleDispatch({team, trees, checkout, onDone, providers}: {
  providers?: Backend[];
  team: AgentTeam; trees: ChatWorktree[]; checkout?: string; onDone: () => void;
}) {
  const l = useTeamText();
  const options = optionsFor(providers, "team");
  const [link, setLink] = useState("");
  const related = team.members.find(m => linkKey(m) === link);
  const parent = related && latest(related);
  const choices = team.members.filter(m => !m.turns[0].area?.startsWith("helper:") && (latest(m).active || latest(m).acceptance));
  const [role, setRole] = useState("review");
  const [chosen, setTree] = useState<string>();
  const treeId = chosen ?? checkout ?? trees.find(t=>!t.linked)?.id ?? "";
  const goal=team.swarmDraft!.text;
  const [backend,select]=useState("");
  const provider=options.find(p=>p.id===backend) || options.find(p=>!p.reason);
  const [name,rename]=useState<string>();
  const base=role==="review" ? l("评审","Review") : role==="test" ? "QA" : "Dev";
  let suggested=base;
  for(let i=2;team.members.some(m=>m.name.toLowerCase()===suggested.toLowerCase());i++) suggested=base+"-"+i;
  const target=(name ?? suggested).trim();
  const duplicate=team.members.some(m=>m.name.toLowerCase()===target.toLowerCase());
  const tree = trees.find(t => t.id === treeId);
  const linkedRequired = role !== "review" && !tree?.linked;
  return <form className="zt-form zs-launch" data-testid="single-launch" onSubmit={async e => {
    e.preventDefault();
    if (!goal.trim() || !target || duplicate || !provider || provider.reason || !tree?.head || linkedRequired) return;
    const body = Object.fromEntries(new FormData(e.currentTarget));
    if (link && (!parent || !related)) return;
    const relation = parent && related ? {
      relation:parent.active ? "helper" : "after", related:related.id, related_turn:parent.turn_id,
      related_attempt:parent.current_attempt_id, acceptance:parent.acceptance?.id,
    } : {};
    if (await team.act({ ...body, ...relation, action: "dispatch", checkout_id: tree.id, head: tree.head })) onDone();
  }}>
    <label>{l("任务与验收条件","Task and acceptance criteria")}
      <textarea name="message" data-testid="single-goal" rows={4} required maxLength={4000} autoFocus
        value={goal} onChange={e=>team.editAssignment(e.target.value)}
        placeholder={l("希望成员完成什么？","What should the member deliver?")}/></label>
    <div className="zt-pair">
      <label>{l("成员名","Member name")}<input name="name" maxLength={48} required value={name??suggested} onChange={e=>rename(e.target.value)}/></label>
      <label>{l("角色", "Role")}<select name="role" value={role} onChange={e => setRole(e.target.value)}>
        <option value="develop">{l("开发 · 需审批", "Develop · Ask")}</option>
        <option value="test">{l("测试 · 需审批", "Test · Ask")}</option>
        <option value="review">{l("评审 · 只读", "Review · Read only")}</option>
      </select></label>
    </div>
    {duplicate && <small role="alert">{l("成员名已存在，请换一个名字。","Choose a unique name.")}</small>}
    <details className="zs-advanced" onInvalidCapture={e=>{e.currentTarget.open=true;}}>
      <summary><Settings2 size={15}/>{l("更多设置","Settings")} · {provider?.label} · {tree?.branch || tree?.name}</summary>
      <label>{l("执行工具", "Provider")}<select name="backend" value={provider?.id||""} onChange={e=>select(e.target.value)}>
        <ProviderOptions options={options}/>
      </select></label>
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
    </details>
    <small className="zs-sharing"><ShieldCheck size={16}/>{role==="review"
      ? l("只读评审。仅发送本次任务，不共享主对话。","Read only. Share this task only. Main chat stays private.")
      : l("独立工作树，修改需审批。仅发送本次任务。","Isolated worktree. Approve changes separately. Only this task is sent.")}</small>
    {!provider && providers && <small role="alert">{l("没有可用的执行工具。","No available provider.")}</small>}
    {linkedRequired && <small>{l("请在更多设置中选择独立工作树。","Select a linked worktree in Settings.")}</small>}
    <button className="zt-primary" data-testid="single-confirm" disabled={!goal.trim() || !target || duplicate || !!provider?.reason || !tree?.head || !!link && !choices.some(r => linkKey(r) === link) || !options.some(p => !p.reason) || !tree || linkedRequired || team.busy}><Send size={14}/>{l("派给成员", "Dispatch")}</button>
  </form>;
}

export default function TeamDispatch({team,onDone,...options}:LaunchOptions & {team:AgentTeam;onDone:()=>void}) {
  const l=useTeamText();
  const draft=team.swarmDraft!;
  const single=draft.intent==="single";
  return <>
    <div className="zt-switch" role="group" aria-label={l("派工方式","Assignment type")}>
      <button disabled={team.busy} aria-pressed={single} onClick={()=>team.editAssignment(draft.text,"single")}>
        <User size={15}/>{l("单人派工","Single member")}</button>
      <button disabled={team.busy} data-testid="team-new-swarm" aria-pressed={!single} onClick={()=>team.editAssignment(draft.text,"launch")}>
        <Users size={15}/>{l("多人协作","Collaborate")}</button>
    </div>
    {single ? <SingleDispatch team={team} {...options} onDone={onDone}/> : <SwarmLaunch team={team} {...options}/>}
  </>;
}
