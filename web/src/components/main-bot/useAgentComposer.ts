import type { ChatWorktree } from "../../api/mainBotClient";
import { canMessage } from "./MemberComposer";
import { latest, swarmCommand, type AgentTeam, useTeamText } from "./useAgentTeam";
import { useAcceptedDelivery } from "./useAcceptedDelivery";

type Options = {
  team:AgentTeam; checkout?:ChatWorktree|null; draft:string; setDraft:React.Dispatch<React.SetStateAction<string>>;
  shell:React.RefObject<HTMLElement>; textOnly:boolean; attachments:boolean; active:boolean; scratch:boolean;
  setSending:(value:boolean)=>void; flashStatus:(text:string)=>void; openPanel:()=>void; closeCompact:()=>void;
};

export function useAgentComposer({team,checkout,draft,setDraft,shell,textOnly,attachments,active,
                                  scratch,setSending,flashStatus,openPanel,closeCompact}:Options) {
  const teamText=useTeamText();
  const accepted=useAcceptedDelivery(team,checkout,active || attachments || textOnly ? "" : draft);
  async function withReceipt(message:string) {
    if(!accepted) return message;
    setSending(true);
    try {
      return message+await accepted.quote();
    } catch {
      void team.refresh();
      flashStatus(teamText("无法核对验收版本。请检查工作树或移除引用后再发送。",
        "Could not verify the accepted version. Check the worktree or remove the quote before sending."));
    } finally { setSending(false); }
  }

  const warn=(message:string)=>{flashStatus(message);return true;};
  function delegate(rawText:string,mode:string) {
    const addressed = team.members.filter(m=>rawText==="@"+m.name || rawText.startsWith("@"+m.name+" "));
    if (addressed.length && !attachments) {
      if (addressed.length!==1 || !canMessage(team,addressed[0]) || mode!=="send" || textOnly)
        return warn(teamText("请选择可私聊的助手。","Choose an available agent."));
      const target=addressed[0];
      team.address(target.id, rawText.slice(target.name.length+1).trim());
      setDraft("");
      return true;
    }
    const swarm = swarmCommand(team, rawText);
    if (swarm) {
      if (attachments || mode!=="send" || textOnly) return warn(teamText(
        "请使用不含附件的普通消息，并在派工前核对目标。",
        "Use a plain message without attachments and review the goal before dispatch."));
      if (scratch) return warn(teamText(
        "请先将临时聊天转为项目聊天。", "Promote this scratch chat before delegating."));
      team.suggestSwarm(swarm.text, swarm.intent);
      setDraft("");
      openPanel();
      return true;
    }

    return false;
  }

  const quoteToMain=(text:string)=>{
    team.address("");
    setDraft(prev=>[prev,text].filter(Boolean).join("\n\n"));
    closeCompact();
    requestAnimationFrame(()=>shell.current?.querySelector<HTMLTextAreaElement>(".mb-composer-input")?.focus());
  };
  const activeAgents = team.members.filter(m=>latest(m).active);
  const boards = team.swarms.filter(s=>!s.archived && s.phase==="pending");
  const openAgents = () => {
    team.focus("");
    openPanel();
  };
  const agents = activeAgents.length || boards.length || team.approvals.length ? {
    count: activeAgents.length, pending: team.approvals.length,
    open: () => {
      const board = boards[0];
      if (boards.length===1 && !team.approvals.length && activeAgents.every(m=>board.roster.includes(m.id))) {
        team.viewSwarm(board.id);
        openPanel();
      } else openAgents();
    },
  } : undefined;
  const hasTeamSummary = team.members.length > 0 || team.swarms.some(s => !s.archived)
    || team.groups.length > 0 || team.agenda.some(j => j.phase === "pending");
  return {agents,openAgents,hasTeamSummary,quoteToMain,accepted,delegate,withReceipt};
}
