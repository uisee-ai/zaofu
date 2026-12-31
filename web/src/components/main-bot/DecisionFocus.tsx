import "./RecoveryPanel.css";
import { DecisionReceipts } from "./DecisionReceipts";
import { useEffect, useState } from "react";
import { useTeamText } from "./useAgentTeam";

export const focusKeys = ["focusThread", "decision", "proof", "rev", "requestEvent", "fromChannel", "fromTopic", "fromReview", "fromSwarm", "fromMember", "fromEntry"];

// Carry only a navigation target. The source card owns the decision and its currentness checks.
export function agentReviewLink(project:string, thread:string, fromChannel:string, fromTopic:string,
  review?:string, event?:string, revision?:number) {
  const params=new URLSearchParams({project,page:"chat",focusThread:thread,fromChannel,fromTopic});
  if(review) params.set("fromReview",review);
  if(event) {
    params.set("requestEvent",event);
    params.set("rev",String(revision || 1));
  }
  return "?"+params;
}

export function DecisionFocus({project,thread}:{project:string;thread:string}) {
  return <><DecisionFocusStatus project={project} thread={thread} />
    <DecisionReceipts key={JSON.stringify([project, thread])} project={project} thread={thread} /></>;
}

function DecisionFocusStatus({project,thread}:{project:string;thread:string}) {
  const l=useTeamText();
  const q=new URLSearchParams(window.location.search);
  const source=q.get("fromChannel"), topic=q.get("fromTopic"), target=q.get("focusThread");
  const isSource=q.get("project")===project && q.get("page")==="chat" && target===thread;
  const event=q.get("requestEvent"), id=q.get("decision"), revision=q.get("rev"), digest=q.get("proof");
  const [status,setStatus]=useState<"found"|"receipt"|"expired"|"waiting">("waiting");
  useEffect(()=>{
    if(!isSource || (!id && !event)) return;
    setStatus("waiting");
    let card:HTMLElement|undefined;
    const observer=new MutationObserver(locate);
    let timer=window.setTimeout(()=>setStatus("expired"),9000);
    function locate(){
      const match=[...document.querySelectorAll<HTMLElement>(".mb-shell [data-recovery-id]")].find(el=>{
        const data=el.dataset;
        if(event) return data.requestEvent===event && data.requestRevision===revision;
        return data.recoveryId===id && data.recoveryRevision===revision && data.recoveryDigest===digest;
      });
      if(!match){
        if(card) { card=undefined; setStatus("waiting"); timer=window.setTimeout(()=>setStatus("expired"),9000); }
        return;
      }
      if(match===card) return;
      clearTimeout(timer);
      card=match;
      card.dataset.recoveryFocus="true";
      card.tabIndex=-1;
      card.focus({preventScroll:true});
      card.scrollIntoView({block:"center"});
      setStatus(match.hasAttribute("data-decision-receipt") ? "receipt" : "found");
    }
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,
      attributeFilter:["data-recovery-id","data-recovery-revision","data-recovery-digest","data-request-event","data-request-revision"]});
    locate();
    return ()=>{observer.disconnect();clearTimeout(timer);if(card) delete card.dataset.recoveryFocus;};
  },[isSource,id,event,revision,digest,project,thread]);
  if(!isSource) return null;
  const entry = q.get("fromEntry");
  const backPage = source ? "channels" : entry === "project" || entry === "workflows" ? entry : "inbox";
  const back=new URLSearchParams({project,page:backPage});
  if(source){
    back.set("channel",source);
    back.set("thread",topic||"main");
    if(q.get("fromMember")){
      back.set("preview","swarm");
      back.set("member",q.get("fromMember")!);
      if(q.get("fromSwarm")) back.set("swarm",q.get("fromSwarm")!);
    }
    if(q.get("fromReview")){
      back.set("preview","prd");
      back.set("review",q.get("fromReview")!);
    }
  }
  return <div className="channel-return-link" data-testid="decision-focus">
    <a href={"?"+back}>← {source?l("返回原话题","Back to topic"):backPage==="project"?l("返回首页","Back to home"):backPage==="workflows"?l("返回工作流","Back to workflows"):l("返回收件箱","Back to inbox")}</a>
    <span role="status">{status==="expired" ? l("原请求已处理、已变更或不可用","Request closed, changed or unavailable")
      : status==="receipt" ? l("已定位决策回执","Decision receipt")+" · v"+revision
      : status==="found" ? l("已定位原请求","Original request")+" · v"+revision : ""}</span>
  </div>;
}
