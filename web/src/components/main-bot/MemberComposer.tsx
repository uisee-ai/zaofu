import { ArrowUp, CornerUpLeft } from "lucide-react";
import { latest, useTeamText, type AgentTeam, type Member } from "./useAgentTeam";
import { SwarmAvatar } from "./TeamIdentity";

export function canMessage(team:AgentTeam, member:Member) {
  return !/^(helper|goal):/.test(member.turns[0].area)
    && !team.swarms.some(s=>!s.archived && s.phase==="pending" && s.roster.includes(member.id));
}

export function MemberComposer({team}:{team:AgentTeam}) {
  const l=useTeamText();
  const id=team.recipient;
  const member=team.members.find(m=>m.id===id);
  const turn=member && latest(member);
  const draft=team.draftFor(id);
  const blocked=!member || !turn || turn.active || !canMessage(team,member);
  const back=()=>{
    team.address("");
    requestAnimationFrame(()=>document.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
  };
  return <div className="mb-composer-dock">
    <form className="mb-composer-card zt-direct" data-testid="member-composer" onSubmit={async e=>{
      e.preventDefault();
      if(blocked || !draft.trim() || draft.length>4000 || team.busy) return;
      if(await team.act({action:"message", member:id, previous:turn.turn_id, message:draft.trim()})) {
        team.writeDraft(id,"");
      }
    }}>
      <div className="zt-row">
        {member && <><SwarmAvatar name={member.name}/><b>{l("仅发给","Only to")} @{member.name}</b></>}
        <button type="button" onClick={back} data-testid="member-back"><CornerUpLeft size={14}/>{l("回到主对话","Back to Main Agent")}</button>
      </div>
      <textarea className="mb-composer-input" rows={2} autoFocus maxLength={4000} value={draft}
        readOnly={team.busy} aria-label={l("发送给成员","Message member")} placeholder={l("输入私聊消息","Write a private message")}
        onChange={e=>team.writeDraft(id,e.target.value)}
        onKeyDown={e=>{
          if(e.nativeEvent.isComposing) return;
          if(e.key==="Escape") back();
          if(e.key==="Enter" && !e.shiftKey) {e.preventDefault();e.currentTarget.form?.requestSubmit();}
        }}/>
      <div className="zt-row">
        <small>{team.error || (blocked ? l("成员忙碌或暂不可用，草稿已保留","Member unavailable. Draft retained.")
          : l("私聊 · 不共享给团队","Private · Not shared with the team"))} {draft.length>3800 && draft.length+" / 4000"}</small>
        <button type="submit" disabled={blocked || !draft.trim() || draft.length>4000 || team.busy}
          aria-label={l("发送","Send")}><ArrowUp size={17}/></button>
      </div>
    </form>
  </div>;
}
