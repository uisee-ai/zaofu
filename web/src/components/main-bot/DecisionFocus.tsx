import "./RecoveryPanel.css";
import { useEffect, useState } from "react";
import { useTeamText } from "./useAgentTeam";

export const focusKeys = ["focusThread", "decision", "proof", "rev", "requestEvent", "fromChannel", "fromTopic", "fromReview", "fromSwarm", "fromMember"];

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
  const l=useTeamText();
  const q=new URLSearchParams(window.location.search);
  const source=q.get("fromChannel"), topic=q.get("fromTopic"), target=q.get("focusThread");
  const isSource=q.get("project")===project && q.get("page")==="chat" && target===thread;
  const event=q.get("requestEvent"), id=q.get("decision"), revision=q.get("rev"), digest=q.get("proof");
  const [status,setStatus]=useState<"found"|"expired"|"waiting">("waiting");
  useEffect(()=>{
    if(!isSource || (!id && !event)) return;
    setStatus("waiting");
    let card:HTMLElement|undefined;
    const observer=new MutationObserver(locate);
    const timer=window.setTimeout(()=>{observer.disconnect(); setStatus("expired");},9000);
    function locate(){
      const match=[...document.querySelectorAll<HTMLElement>(".mb-shell [data-recovery-id]")].find(el=>{
        const data=el.dataset;
        if(event) return data.requestEvent===event && data.requestRevision===revision;
        return data.recoveryId===id && data.recoveryRevision===revision && data.recoveryDigest===digest;
      });
      if(!match){
        if(card) { observer.disconnect(); setStatus("expired"); }
        return;
      }
      if(match===card) return;
      clearTimeout(timer);
      card=match;
      card.dataset.recoveryFocus="true";
      card.tabIndex=-1;
      card.focus({preventScroll:true});
      card.scrollIntoView({block:"center"});
      setStatus("found");
    }
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,
      attributeFilter:["data-recovery-id","data-recovery-revision","data-recovery-digest","data-request-event","data-request-revision"]});
    locate();
    return ()=>{observer.disconnect();clearTimeout(timer);if(card) delete card.dataset.recoveryFocus;};
  },[isSource,id,event,revision,digest,project,thread]);
  if(!isSource) return null;
  const back=new URLSearchParams({project,page:source?"channels":"inbox"});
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
    <a href={"?"+back}>← {source?l("返回原话题","Back to topic"):l("返回待处理","Back to inbox")}</a>
    <span role="status">{status==="expired" ? l("原请求已处理、已变更或不可用","Request closed, changed or unavailable")
      : status==="found" ? l("已定位原请求","Original request")+" · v"+revision : ""}</span>
  </div>;
}
