import { useRef, useState } from "react";
import { decisionPrompt } from "../main-bot/swarmPlan";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText } from "../main-bot/useAgentTeam";
import type { Board, Post } from "./SwarmBoard";
import type { Swarm } from "./ChannelSwarm";

export function SwarmControls({board,swarm,project,refresh,updateGoal,done,chat=false}:{
  chat?:boolean;
  board:Board; swarm:Swarm; project:string; refresh:()=>Promise<void>; updateGoal?:string; done?:()=>void;
}) {
  const l=useTeamText();
  const pause=board.pause;
  const sandbox=pause?.kind==="sandbox_unsupported";
  const question=board.clarification;
  const owner=board.rework_author;
  const members=Object.keys(board.names).filter(id=>!board.retired?.includes(id));
  const authors=members.filter(id=>![board.coordinator,board.verifier].includes(id));
  const [selected,select]=useState(authors);
  const [goal,edit]=useState(updateGoal ?? board.goal);
  const [model,choose]=useState("");
  const [member,pick]=useState(pause?.member||authors[0]);
  const [replacement,replace]=useState("");
  const [busy,setBusy]=useState(false);
  const [answer,reply]=useState("");
  const [full,editFull]=useState(false);
  const resolved=chat && question && !full ? [board.goal,answer.trim()].join("\n").trim() : goal.trim();
  const quick=chat && !!question && !full;
  const {prompt,choices}=decisionPrompt(question?.question || "");
  const needsAnswer=busy||!resolved||resolved.length>600||resolved===board.goal.trim()||(quick && !answer.trim());
  const [error,fail]=useState("");
  const request=useRef<{digest:string;id:string}>();
  async function send(action:string,fields:Record<string,unknown>) {
    if(busy) return;
    const spec={action:"swarm_board_"+action,id:board.id,swarm:swarm.id,channel:swarm.channel,topic:swarm.topic,
      revision:board.revision||0,confirmed:true,...fields};
    const digest=JSON.stringify(spec);
    if(request.current?.digest!==digest) request.current={digest,id:teamRequestId()};
    setBusy(true);fail("");
    try {
      const r=await mbFetch<{ok:boolean;reason?:string}>(project,"/threads/"+encodeURIComponent(swarm.parent)+"/team",{
        method:"POST",body:{...spec,request_id:request.current.id},
      });
      if(!r.ok) throw new Error(r.reason);
      request.current=undefined;
      if(action==="change") done?.();
      choose("");
    } catch(e){fail(String(e));}
    finally {await refresh();setBusy(false);}
  }
  const canReplace=!!pause && authors.includes(pause.member);
  const replacementName=canReplace && !sandbox ? replacement.trim() : "";
  const modelField=<label>{l("模型 ID","Model ID")}
    <input data-testid="swarm-model" value={model} maxLength={160} onChange={e=>choose(e.target.value)}
      placeholder={board.models?.[member]||l("使用当前模型","Current model")}/></label>;
  return <div className="zs-controls">
    {error && <p role="alert">{error}</p>}
    {question ? <section className="zs-check" data-testid="swarm-clarification">
      <b>#{question.number} · {l("请确认业务规则","Decision needed")}</b>
      <p>{quick ? prompt : question.question}</p>
      {quick && choices.length>0 && <div className="zs-options">{choices.map(option=>
        <button key={option} type="button" aria-pressed={answer===option} onClick={()=>reply(option)}>{option}</button>
      )}</div>}
      {quick ? <>
        <textarea data-testid="swarm-goal-change" rows={answer.length>50 ? 3 : 1}
          aria-label={l("追加到协作目标","Append to the shared goal")} placeholder={l("输入或补充规则","Add a rule")}
          value={answer} onChange={e=>reply(e.target.value)}/>
        <div className="zs-line">
          <small>{l("追加到协作目标","Append to the shared goal")} · {resolved.length}/600</small>
          <button type="button" className="zt-quiet" onClick={()=>{edit(resolved);editFull(true);}}>
            {l("编辑完整目标","Edit full goal")}</button>
        </div>
      </> : <label>{l("将答复写入完整目标","Include your decision in the full goal")}
        <textarea data-testid="swarm-goal-change" rows={5} value={goal} maxLength={600} onChange={e=>edit(e.target.value)}/></label>}
      <small>{owner
        ? l("仅重新派工一人会保留其他已验收版本。受影响的成员和组合需重新复核，测试需重新授权。",
          "Reassigning one author keeps other verified work. Recheck affected work and the combination with fresh approvals.")
        : l("全部作者将按新目标重做并重新复核，原审批不转移。",
          "All authors will be replanned and reviewed. Previous approvals do not carry over.")}</small>
      <div className="zs-options" data-testid={owner ? "swarm-targeted" : undefined}>
        {owner && <button type="button" disabled={needsAnswer} className="zs-send" data-testid="swarm-resolve-author"
          onClick={()=>void send("change",{goal:resolved,resolution:question.version,affected:[owner]})}>
          {l("仅重新派工","Reassign only")} @{board.names[owner]}</button>}
        <button data-testid="swarm-resolve" className={owner ? undefined : "zs-send"} disabled={needsAnswer}
          onClick={()=>void send("change",{goal:resolved,resolution:question.version})}>{owner ? l("重新派工全队","Replan entire team") : l("确认规则并重新派工","Confirm and replan")}</button>
      </div>
    </section> : pause ? <section data-testid="swarm-paused" className="zs-check">
      <b>@{board.names[pause.member]} · {sandbox ? l("Codex 沙箱预检失败","Codex sandbox preflight failed")
        :pause.kind==="quota" ? l("额度或调用频率受限","Quota or rate limit")
        :pause.kind==="cancelled" ? l("成员已中止","Member cancelled") : l("回合中断","Turn interrupted")}</b>
      {sandbox ? <small data-testid="swarm-sandbox-help">
        {l("本轮未调用模型。请在执行主机检查隔离环境，修复后手动重试。新的执行请求仍需授权。",
           "No model request was sent. Check isolation on the host and retry after repair. New requests require approval.")}
        <br/><code>zf doctor provider --backend codex</code>
      </small> : <small>{pause.kind!=="quota" ? l("保留已完成的工作。重试中断的回合，新的执行请求仍需授权。",
        "Keep completed work and retry the interrupted turn. New execution requests require approval.") :
        l("派工已暂停。可在限额恢复后重试，或指定同一工具可用的模型。重试不沿用审批。",
        "Dispatch paused. Retry after recovery or choose a supported model. Approvals are never reused.")}</small>}
      {pause.at && pause.retry_after && <small data-testid="swarm-retry-time">
        {l("服务建议重试时间","Suggested retry time")} · {new Date(1000*(pause.at+pause.retry_after)).toLocaleString()}
      </small>}
      {!sandbox && <details><summary>{canReplace ? l("更换模型或成员","Change model or member") : l("更换模型","Change model")}</summary>
      {modelField}
      {canReplace && <label>{l("替补名称，留空重试原成员","Replacement name, blank to retry")}
        <input data-testid="swarm-replacement" maxLength={40} value={replacement} onChange={e=>replace(e.target.value)}/></label>}
      </details>}
      {replacementName && <small>{l("替补使用新的会话和原工作范围。未完成的工作将重新分配。",
        "Use a fresh thread and the original scope. Replan unfinished assignments.")}</small>}
      <button data-testid="swarm-recover" className="zs-send" disabled={busy}
        onClick={()=>void send("recover",{member:pause.member,turn:pause.turn,model:sandbox ? "" : model.trim(),
          replace:!!replacementName,name:replacementName})}>{sandbox ? l("修复后重试","Retry after repair")
            : replacementName ? l("确认替换并继续","Replace and continue")
            : l("确认重试","Confirm retry")}</button>
    </section> : <>
      <details open={updateGoal!==undefined || undefined} data-testid="swarm-edit">
        <summary>{l("修改目标与分工","Revise goal and assignments")}</summary>
        <label>{l("完整的新目标","Complete revised goal")}
          <textarea data-testid="swarm-goal-change" rows={4} value={goal} maxLength={600} onChange={e=>edit(e.target.value)}/></label>
        <small>{l("勾选需重做的作者。未核准的工作会自动重做，未勾选的已核准版本将保留。正在运行的旧回复不会被采纳。",
          "Replan selected and unverified work. Keep unchecked approvals. Discard late replies to the old goal.")}</small>
        {authors.map(mid=><label key={mid} className="zs-inline"><input type="checkbox" checked={selected.includes(mid)||!board.verified?.[mid]}
          disabled={!board.verified?.[mid]} onChange={e=>select(e.target.checked ? [...selected,mid]:selected.filter(m=>m!==mid))}/>
          @{board.names[mid]}</label>)}
        <button data-testid="swarm-goal-apply" className="zs-send" disabled={busy||!goal.trim()||goal.length>600||!selected.length}
          onClick={()=>void send("change",{goal:goal.trim(),affected:selected})}>{l("确认修改并重新派工","Apply and replan")}</button>
      </details>
      <details><summary>{l("成员模型","Member models")}</summary>
        <select data-testid="swarm-model-member" value={member} onChange={e=>{pick(e.target.value);choose("");}}>
          {members.map(id=><option key={id} value={id}>@{board.names[id]} · {board.models?.[id]||l("默认","Default")}</option>)}
        </select>
        {modelField}
        <small>{l("从下一次派工开始使用，保留同一成员会话。请使用当前执行工具支持的模型。",
          "Use a supported model on the next dispatch in this member's conversation.")}</small>
        <button data-testid="swarm-model-apply" disabled={busy||!model.trim()}
          onClick={()=>void send("model",{member,model:model.trim()})}>{l("确认切换","Confirm switch")}</button>
      </details>
    </>}
  </div>;
}
