import { useState } from "react";
import { Download, Pause, Play } from "lucide-react";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import { latest, useTeamText, type AgentTeam, type RepairGoal } from "./useAgentTeam";

export function RepairBrief({team, tree, source, digest, provider, close, persistence}: {
  persistence:boolean;
  team: AgentTeam; tree?: ChatWorktree; source: string; digest: string; provider: string; close: () => void;
}) {
  const l = useTeamText();
  const [brief, set] = useState("");
  const [rounds, limit] = useState(1);
  const [background, run] = useState(true);
  const [audience, choose] = useState("");
  if (!tree?.linked) return <p>{l("请先在独立工作树中复现。","Reproduce in a linked worktree first.")}</p>;
  const criteria = persistence ? l("创建后刷新，改为已完成并再次刷新，保留原编号、标题和负责人。","Reload after creation, mark done and reload again. Preserve ID, title and owner.") : l("清除后两个筛选条件均为空，工单数量依次为 2、1、2、2，刷新后数据不变。",
    "Clear both filters. Expect 2, 1, 2, 2 issues with unchanged data after reload.");
  return <details className="zt-block">
    <summary data-testid="repair-open">{l("设为修复目标","Set repair goal")} · {tree.branch || tree.name}</summary>
    <form className="zt-form" onSubmit={async e => {
      e.preventDefault();
      if (await team.act({action:"delivery_start", rounds, background, source, digest, checkout_id:tree.id, confirmed:true,
        brief:[audience.trim(),brief.trim(),criteria].filter(Boolean).join("\n")})) close();
    }}>
      <div className="zt-pair">
        <label>{l("谁遇到了问题？","Who is affected?")}<input maxLength={120} value={audience}
          onChange={e=>choose(e.target.value)} placeholder={l("例如 工单管理员","e.g. Board operators")}/></label>
        <label>{l("需要改什么？哪些不能改？","What should change or stay the same?")}
          <input required data-testid="repair-brief" maxLength={1000} value={brief} onChange={e=>set(e.target.value)}/></label>
      </div>
      <p>{l("验收条件","Acceptance criteria")} · {criteria}</p>
      <div className="zt-pair">
        <label>{l("修复上限","Attempt limit")}<select data-testid="repair-limit" value={rounds} onChange={e=>limit(Number(e.target.value))}>
          {[1,2,3].map(n=><option key={n} value={n}>{n} {l("轮","rounds")}</option>)}</select></label>
        <label>{l("执行方式","Execution")}<select value={String(background)} onChange={e=>run(e.target.value==="true")}>
          <option value="true">{l("关页后继续","Run in background")}</option>
          <option value="false">{l("仅当前聊天","When visible")}</option></select></label>
      </div>
      <small>{provider} · {l("共 30 分钟，仅断言失败可重试。每轮编辑需审批，交付需人工验收。后台仅限本地授权，重启后请恢复。",
        "30 minutes total. Retry failed assertions only. Approve edits and accept manually. Local background access needs renewal after restart.")}</small>
      {team.error && <p role="alert">{team.error}</p>}
      <button className="zt-primary" disabled={!brief.trim() || team.busy} data-testid="repair-start">
        {l("确认派工并在修复后回归","Dispatch and replay after repair")}</button>
    </form>
  </details>;
}

const labels: Record<string,string> = {
  repair:"等待修复", regression:"回归中", ready:"待验收", stopped:"已停止", expired:"已超时", blocked:"需要检查",
};

function Goal({team, goal}: {team:AgentTeam; goal:RepairGoal}) {
  const l = useTeamText();
  const [error, warn] = useState("");
  const member = team.members.find(m => m.id === goal.member);
  const turn = member && latest(member);
  const running = ["repair","regression"].includes(goal.phase);
  const params = {id:goal.id,checkout_id:goal.checkout_id};
  const act = (action:string) => team.act({...params,background:goal.background,action:"delivery_"+action});
  async function download() {
    warn("");
    try {
      const {html} = await mbFetch<{html:string}>(team.project, team.path, {
        method:"POST", body:{...params, action:"delivery_report"},
      });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([html], {type:"text/html;charset=utf-8"}));
      link.download = "delivery-" + goal.id.slice(0,12) + ".html";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 5000);
    } catch (e) {warn(String(e));}
  }
  return <article className="zt-goal" data-testid="repair-goal" data-phase={goal.phase}>
    <div className="zt-row"><strong>{l("修复目标","Repair")} · {member?.branch}</strong>
      <span className="zt-status" data-tone={turn?.acceptance ? "done" : "wait"}>
        {turn?.acceptance ? l("已验收","Accepted") : goal.paused ? l("已暂停","Paused") : l(labels[goal.phase],goal.phase)}
      </span></div>
    <p>{goal.brief.split("\n").slice(0,-1).join(" · ")}</p>
    <small>{(goal.history?.length || 0)+1} / {goal.rounds || 1} · {goal.background
      ? l("后台执行","Background") : l("聊天内执行","In chat")}</small>
    {goal.history?.map((h,i)=><button key={h.turn} onClick={()=>team.focus(h.member)}>{l("回归未通过","Failed replay")} · {i+1}</button>)}
    {running && goal.background && !goal.armed && <button disabled={team.busy} onClick={()=>void act("resume")}>
      {l("重新授权并恢复后台执行","Renew and resume")}</button>}
    {running && <small>{l("推进截止","Deadline")} {new Date(goal.expires*1000).toLocaleTimeString()} ·
      {l("暂停保留当前步骤，结束目标会停止修复或回归。","Pause holds the next step. Ending cancels repair or replay.")}</small>}
    {goal.reason && <small>{goal.reason}</small>}
    <div className="zt-row">
      {member && <button onClick={()=>team.focus(member.id)}>{member.name}</button>}
      {running && <>
        <button disabled={team.busy} onClick={()=>void act(goal.paused?"resume":"pause")} data-testid="repair-pause">
          {goal.paused ? <><Play size={13}/>{l("继续","Resume")}</> : <><Pause size={13}/>{l("暂停","Pause")}</>}</button>
        <button disabled={team.busy} onClick={()=>void act("stop")}>{l("结束目标","End goal")}</button>
      </>}
      {goal.report_digest && <button title={goal.report_digest} onClick={()=>void download()} data-testid="repair-html">
        <Download size={14}/>{l("交付报告","Delivery HTML")}</button>}
    </div>
    {error && <small role="alert">{error}</small>}
  </article>;
}

export function GoalList({team}: {team:AgentTeam}) {
  return <>{team.goals.map(goal=><Goal team={team} goal={goal} key={goal.id}/>)}</>;
}
