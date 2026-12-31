import { BookOpen, CalendarClock, Code2, FileSearch, GitPullRequest, MessagesSquare, TestTube2, Wrench } from "lucide-react";
import { latest, useTeamText, type AgentTeam, type Member, type TeamTurn } from "./useAgentTeam";

export const pending = (turn:TeamTurn) => turn.interactions.some(i=>i.status==="pending");
export const readyForReview = (team:AgentTeam, turn:TeamTurn) =>
  !turn.acceptance && team.goals.some(g=>g.phase==="ready" && g.turn===turn.turn_id);

export function memberOrder(team:AgentTeam) {
  const priority = (turn:TeamTurn)=>pending(turn) ? 0 : readyForReview(team,turn) ? 1 : turn.active ? 2 : 3;
  const date = (t:TeamTurn)=>t.updated_at || t.created;
  return [...team.members].sort((a,b)=>priority(latest(a))-priority(latest(b)) ||
    date(latest(b)).localeCompare(date(latest(a))));
}

function assignment(member:Member) {
  const origin=member.turns[0];
  if (origin.purpose==="interview") return "interview";
  if (origin.purpose==="lesson") return "lesson";
  if (origin.area?.startsWith("goal:")) return "goal";
  if (origin.area?.startsWith("after:")) return "after";
  if (/^Schedule · [a-f0-9]{8} · \d+$/.test(member.name)) return "timer";
  return member.role==="review" ? "review" : member.role==="test" ? "test" : "develop";
}

const icons={goal:Wrench, interview:MessagesSquare, lesson:BookOpen, timer:CalendarClock, after:GitPullRequest,
  review:FileSearch, test:TestTube2, develop:Code2};

export function SwarmAvatar({name}:{name:string}) {
  const letters=Array.from(name);
  const label=letters.length<=2 ? name : letters[0]+(name.match(/\d+$/)?.[0]?.slice(-1) || "");
  const color=letters.reduce((sum,c)=>sum+c.charCodeAt(0),0)%5;
  return <span aria-hidden="true" className="zs-avatar" data-color={color}>{label.toUpperCase()}</span>;
}

export function MemberIcon({member}:{member:Member}) {
  if (latest(member).area?.startsWith("board:")) return <SwarmAvatar name={member.name}/>;
  const kind=assignment(member), Icon=icons[kind];
  return <span aria-hidden="true" className="zt-avatar" data-kind={kind}><Icon size={16}/></span>;
}

export function memberTitle(member:Member,l:ReturnType<typeof useTeamText>) {
  const kind=assignment(member);
  const label={
    goal:l("修复目标","Repair"), interview:l("需求访谈","Interview"), lesson:l("经验提炼","Lesson"),
    timer:l("定时检查","Scheduled check"), after:l("接续评审","Follow-up review"),
    review:"",test:"",develop:"",
  }[kind];
  const parts=member.name.split(" · ");
  if (!label || parts.length<2 || (kind==="after" && parts[0]!=="Review")) return {title:member.name};
  return {title:kind==="timer" ? label+" "+parts[2] : label, code:parts[1]};
}

export function MemberLabel({member}:{member:Member}) {
  const {title,code}=memberTitle(member,useTeamText());
  return <b title={member.name}>{title}{code && <> <code>{code}</code></>}</b>;
}

export function Status({turn,ready=false}: {turn:TeamTurn;ready?:boolean}) {
  const l = useTeamText();
  const label = turn.acceptance ? l("已验收","Accepted") : pending(turn) ? l("待审批","Needs input")
    : ready ? l("待验收","Review") : turn.active ? l("进行中","Running") : turn.state==="completed" ? l("已回复","Replied")
    : turn.state==="cancelled" ? l("已停止","Stopped") : l("未完成","Unfinished");
  return <span className="zt-status" data-tone={pending(turn) || ready ? "wait" : turn.acceptance ? "done" :
    turn.active ? "live" : turn.state==="failed" ? "error" : ""}>{label}</span>;
}

export function Outcome({turn}: {turn: TeamTurn}) {
  const l = useTeamText();
  const approvals = turn.interactions.filter(i => i.kind === "tool_approval");
  if (!approvals.length && turn.active) return null;
  const results = new Map<string,number>();
  for (const item of approvals) {
    const decision = item.response?.decision;
    const label = item.status === "pending" ? l("待批","Pending")
      : item.status === "cancelled" ? l("已取消","Cancelled")
      : item.status === "expired" ? l("已过期","Expired")
      : item.status === "answered" && (decision === "decline" || decision === "deny") ? l("已拒绝","Declined")
      : item.status === "answered" && (decision === "allow_once" || decision === "allow_session" || decision === "allow")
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

export function messagePreview(text:string) {
  return text.replace(/\[([^\]\n]+)\]\((?:\/|file:\/\/)[^\n)]+\)/g,"$1").replace(/\*\*([^*]+)\*\*/g,"$1");
}

export function turnPreview(turn:TeamTurn,l:ReturnType<typeof useTeamText>) {
  if (!turn.area?.startsWith("board:")) {
    return messagePreview(turn.answer || (turn.purpose==="lesson" ? l("提炼已验收的经验","Extract a lesson") : turn.message));
  }
  const fallback=l("查看协作记录","See activity");
  const text=turn.answer?.trim();
  if (!text) return fallback;
  if (text.startsWith("{")) {
    try {
      const data=JSON.parse(text);
      const verdict=data?.verdict==="pass" ? l("通过","Passed") : data?.verdict==="revise" ? l("需修改","Needs revision") : "";
      const detail=[data?.evidence,data?.question,data?.summary,data?.reason].find(v=>typeof v==="string" && v.trim());
      return [verdict,detail].filter(Boolean).join(" · ") || fallback;
    } catch { return fallback; }
  }
  return messagePreview(text).replace(/^#+\s+[^\n]+\n+/, "").split("\n")[0].replaceAll("`","");
}

export function replyText(turn:TeamTurn,l:ReturnType<typeof useTeamText>) {
  return turn.area?.startsWith("board:") && turn.answer.trim().startsWith("{")
    ? turnPreview(turn,l) : messagePreview(turn.answer);
}

export function quoteReply(member:Member,turn:TeamTurn,l:ReturnType<typeof useTeamText>) {
  const version=member.turns.filter(t=>t.state==="completed").indexOf(turn)+1;
  return l("引用","Quote")+" @"+member.name+" · v"+version+"\n> "+replyText(turn,l).replaceAll("\n","\n> ");
}
