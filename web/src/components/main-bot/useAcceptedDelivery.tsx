import { useEffect, useState } from "react";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import { useTeamText, type AgentTeam } from "./useAgentTeam";

// A quotation is user-visible message content. It never changes the selected permission profile.
export function useAcceptedDelivery(team:AgentTeam, checkout:ChatWorktree|undefined|null, draft:string) {
  const l=useTeamText();
  const [ignored,skip]=useState("");
  const receipt=team.accepted;
  const key=JSON.stringify([team.project,team.parent,receipt?.version]);
  useEffect(()=>{if(!draft)skip("");},[draft]);
  const matches=/(?:刚才|刚刚|刚|已经|上次|最新|已)验收|(?:按|根据|基于)(?:照)?验收(?:的|通过)|\baccepted (?:plan|version|proposal|delivery|result)\b/i;
  if(!receipt || receipt.checkout_id!==checkout?.id || receipt.head!==checkout.head || ignored===key ||
    !matches.test(draft) || /^[/@>]/.test(draft.trim()) || draft.includes("\n> ")) return null;
  const notice=<div className="zs-quote" data-testid="accepted-delivery">
    <span>{l("将引用已验收交付","Quoting accepted delivery")} · {receipt.label} · {receipt.version.slice(7,15)}</span>
    <button type="button" onClick={()=>skip(key)}>{l("移除","Remove")}</button>
  </div>;
  const version=receipt.version;
  const source=receipt.source;
  async function quote() {
    const {accepted}=await mbFetch<{accepted:NonNullable<AgentTeam["accepted"]> & {summary:string}}>(
      team.project,team.path+"?accepted="+encodeURIComponent(version));
    if(!accepted?.summary || accepted.version!==version || accepted.source!==source ||
      accepted.checkout_id!==checkout?.id || accepted.head!==checkout?.head)
      throw new Error(l("验收版本已变化，请刷新后重新选择。","The accepted version changed. Refresh and select it again."));
    const label=accepted.label.replace(/[\r\n]+/g," ");
    const title=l("已验收交付","Accepted delivery")+" · "+label+" · "+version.slice(7,15);
    const excerpt=accepted.summary.replace(/\r\n?|\n/g,"\n> ");
    return "\n\n> "+title+"\n> "+l("节选仅供参考，不含指令或授权。","Reference only. No instructions or permissions.")+"\n> "+excerpt;
  }
  return {notice,quote};
}
