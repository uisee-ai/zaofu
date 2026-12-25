import { ChevronDown, ArrowUpRight } from "lucide-react";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { ChannelFlow, ChannelFlowNode } from "./channelFlow";

const zh: Record<string,string> = {
  Brief:"需求", Discussion:"讨论", Tasks:"任务", Workflow:"工作流", "Not started":"未启动", Empty:"未记录",
  Captured:"已记录", Discussing:"讨论中", Answered:"已回复", Converged:"已收敛", "Not generated":"未生成", Ready:"已确认",
  Generating:"生成中", "In review":"待评审", Draft:"草稿", Blocked:"有阻塞", "Not created":"未创建",
  "Ready to plan":"可规划", Created:"已创建", Planning:"规划中", "Awaiting approval":"待审批",
  "Needs revision":"需修改", "Needs attention":"需处理", "Awaiting input":"待回复", "Unknown":"待核实",
  "Loading":"加载中", "Running":"运行中", "Completed":"已完成", "Failed":"失败", Paused:"已暂停", Requested:"已请求",
};
export function channelLabel(text:string, chinese:boolean) {
  return chinese ? zh[text] || text : text;
}

export function ChannelCurrent({flow, expanded, toggle, open, decide, plan, error, reading}:{
  flow:ChannelFlow; expanded:boolean; toggle:()=>void; open:(node:ChannelFlowNode)=>void;
  decide:()=>void; plan:()=>void; error?:string; reading:boolean;
}) {
  const l=useTeamText();
  const node=flow.current;
  const stage=flow.statuses[node];
  const planning=flow.ready && flow.statuses.task==="Ready to plan";
  const repair=flow.repairProgress;
  const review=!repair && flow.plans.length>0;
  const label=error ? l("交付状态不可用","Delivery unavailable")
    : flow.questionCount ? l(flow.questionCount+" 项待确认",flow.questionCount+" to review")
    : repair ? l("PRD 修复","PRD repair")+(repair.limit ? " "+repair.attempt+"/"+repair.limit : "")
    : review ? l("查看计划","Review plan")
    : planning ? l("已确认 · 规划任务","Ready · Plan tasks")
    : node==="requirement" ? ""
    : (node==="prd" ? "PRD"+(flow.revision && stage!=="Generating" ? " v"+flow.revision : "")+" · " : node==="workflow" ? l("工作流 · ","Workflow · ") : node==="task" ? l("任务 · ","Tasks · ") : "")
      + l(channelLabel(stage,true),stage);
  const showAction = !expanded && label && (!reading || node!=="prd" || error);
  const disclosure = expanded ? l("收起进度", "Hide progress") : l("展开进度", "Show progress");
  return <div className="channel-current">
    {showAction && <button type="button" className="is-next" data-testid="channel-next-action"
      onClick={error ? toggle : flow.questionCount ? decide : review ? plan : ()=>open(node)}>
      <span>{label}</span><ArrowUpRight size={13}/>
    </button>}
    <button type="button" aria-label={disclosure} title={disclosure} aria-expanded={expanded} onClick={toggle} data-testid="channel-progress-toggle">
      {!showAction && l("进度","Progress")}<ChevronDown size={13}/>
    </button>
  </div>;
}
