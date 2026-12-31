import { useId, useState } from "react";
import { ArrowRight, BadgeCheck, Flower2, Layers, MessageCircle, UserRound } from "lucide-react";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { Board, Post } from "./SwarmBoard";

type Props={board:Board;posts:Post[];current?:number;onMember?:(id:string)=>void;all:()=>void;labels:Record<string,string>};

export function senders(board:Board, p:Post) {
  if (!board.lite || p.stage!=="summary") return [p.sender];
  const list=board.posts.filter(work=>work.number<p.number && work.stage==="work" && work.revision===p.revision);
  return list.length ? list.map(work=>work.target) : [p.sender];
}

export function SwarmGraph({board,posts,current,onMember,all,labels}:Props) {
  const l=useTeamText();
  const arrow=useId().replaceAll(":","");
  const [pinned,pin]=useState("");
  const edges=new Map<string,{from:string;to:string;count:number;active:boolean}>();
  const nodes=new Set<string>();
  for(const p of posts) for(const from of senders(board,p)) {
    const to=p.target;
    nodes.add(from);nodes.add(to);
    const key=JSON.stringify([from,to]);
    const edge=edges.get(key) || {from,to,count:0,active:false};
    edge.count++;
    if (p.number===current) edge.active=true;
    edges.set(key,edge);
  }
  const name=(id:string)=>id ? board.names[id] || id : l("你","You");
  const selection=edges.has(pinned) && !current ? pinned : "";
  const active=selection ? edges.get(selection) : [...edges.values()].find(edge=>edge.active);
  const entries=[...edges].sort((a,b)=>b[1].count-a[1].count);
  const {coordinator,verifier}=board;
  // Live rosters may include waiting workers. A replay may only show participants seen so far.
  if(!current) for(const id of Object.keys(board.names)) if(!board.retired?.includes(id)) nodes.add(id);
  // Keep the initiating request in the handoff list. Center the lead while workers collaborate.
  const showOrigin=board.lite || !!current || !!active || !nodes.has(coordinator);
  const workers=[...nodes].filter(id=>id && id!==coordinator && id!==verifier);
  const lanes=[(showOrigin ? ["",coordinator] : [coordinator]).filter(id=>nodes.has(id))];
  for(let i=0;i<workers.length;i+=2) lanes.push(workers.slice(i,i+2));
  if(verifier && nodes.has(verifier)) lanes.push([verifier]);
  const pos=new Map<string,{x:number;y:number}>();
  const spacing=workers.length>2 ? 96 : 122;
  const bands=lanes.filter(lane=>lane.length);
  bands.forEach((lane,i)=>lane.forEach((id,k)=>pos.set(id,{x:lane.length===1?200:k?299:101,y:53+spacing*i})));
  const height=Math.max(106,106+(bands.length-1)*spacing);
  const recent=[...posts].reverse();
  return <div className="zs-graph" data-testid="swarm-graph">
    <div className="zs-map" style={{height}}>
      <svg viewBox={"0 0 400 "+height} preserveAspectRatio="none" role="img" aria-label={l("看板派工与交接次数","Board assignments and handoffs")}>
        <defs>{["normal","active"].map(kind=><marker key={kind} id={arrow+kind} markerWidth="8" markerHeight="8"
          refX="7" refY="4" orient="auto" markerUnits="userSpaceOnUse">
          <path d="M0,0 L8,4 L0,8 Z" fill={kind==="active" ? "var(--brand)" : "var(--text-secondary)"}/></marker>)}</defs>
        {entries.map(([key,edge])=>{
          const a=pos.get(edge.from),b=pos.get(edge.to);
          if(!a || !b) return null;
          const sign=Math.sign(b.y-a.y),side=Math.sign(b.x-a.x);
          const dy=(b.y-a.y)/2;
          const offset=edges.has(JSON.stringify([edge.to,edge.from])) ? sign*10 : 0;
          const path=Math.abs(dy)>=spacing ? "M"+(a.x+offset)+" "+(a.y+sign*31)+" L"+(b.x+offset)+" "+(b.y-sign*33)
            : a===b ? "M"+(a.x-35)+","+a.y+" c-44,-62 110,-62 70,-32"
            : !sign ? "M"+a.x+","+a.y+" q"+(b.x-a.x)/2+","+(side*90)+" "+(b.x-a.x-side*65)+","+(side*32)
            : "M"+(a.x+offset)+" "+(a.y+sign*31)+" C"+(a.x+offset)+" "+(a.y+dy)+" "+(b.x+offset)+" "+(a.y+dy)+" "+(b.x+offset)+" "+(b.y-sign*33);
          return <path key={key} d={path} fill="none" stroke={edge===active ? "var(--brand)" : "var(--text-secondary)"}
            opacity={edge===active ? 1 : active ? .16 : .56} strokeWidth={Math.min(4,1.25+Math.log2(edge.count))}
            markerEnd={"url(#"+arrow+(edge===active ? "active" : "normal")+")"}/>;
        })}
      </svg>
      {[...pos].map(([id,{x,y}])=>{
        const marked=active && (active.from===id || active.to===id);
        const tasks=recent.filter(p=>p.target===id && !p.superseded);
        const task=tasks.find(p=>p.state==="running") || tasks[0];
        const k=!id ? 4 : id===coordinator ? 0 : id===verifier ? 3 : workers.indexOf(id)%2+1;
        const Icon=[Flower2,Layers,MessageCircle,BadgeCheck,UserRound][k];
        const status=!id ? l("发起","Start") : !current && board.pause?.member===id ? l("已暂停","Paused")
          : !current && board.clarification && id===coordinator ? l("待你确认","Decision needed")
          : task ? (labels[task.state] || task.state) : l("待命","Standing by");
        return <button key={id} type="button" data-role={k} data-active={!!marked} className="zs-node"
          disabled={!id || !onMember || !!current || board.retired?.includes(id)}
          title={name(id)+" · "+status} onClick={()=>onMember?.(id)} style={{left:x/4+"%",top:y}}>
          <Icon size={19}/><span><b>{name(id)}</b><small>{status}</small></span>
        </button>;
      })}
    </div>
    <div className="zs-line"><b>{l("最近动态","Recent activity")}</b>
      <button onClick={all}>{l("查看全部","All posts")}<ArrowRight size={14}/></button></div>
    {recent.slice(0,3).map(p=><div className="zs-recent" key={p.number}>
      <b>#{p.number} · {senders(board,p).map(name).join(" + ")} → {name(p.target)}</b>
      <small>{labels[p.stage]} · {labels[p.state]}</small>
      <p>{[p.answer,p.body].find(text=>text && !/^\s*(?:[{[]|Version:|sha256:)/.test(text))?.slice(0,180)}</p>
    </div>)}
    <div className="zs-line"><b>{l("交接路径","Handoffs")} · {entries.reduce((n,[,edge])=>n+edge.count,0)}</b>
      <small>{current ? l("高亮当前交接","Current handoff highlighted") : l("选择路径高亮显示","Select a path to highlight it")}</small></div>
    {entries.map(([key,edge])=><button key={key} className="zs-route" aria-pressed={edge===active} disabled={!!current}
      onClick={()=>pin(selection===key?"":key)}>
      <span>{name(edge.from)}</span><ArrowRight size={14}/><span>{name(edge.to)}</span><b>{edge.count}</b>
    </button>)}
  </div>;
}
