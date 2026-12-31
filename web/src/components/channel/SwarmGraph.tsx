import { useId, useState } from "react";
import { ArrowRight } from "lucide-react";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { Board, Post } from "./SwarmBoard";

export function SwarmGraph({board,posts,current}:{board:Board;posts:Post[];current?:number}) {
  const l=useTeamText();
  const arrow=useId().replaceAll(":","");
  const [pinned,pin]=useState("");
  const edges=new Map<string,{from:string;to:string;count:number;active:boolean}>();
  const nodes=new Set<string>();
  for(const p of posts) {
    const from=p.sender || "";
    const to=p.target;
    nodes.add(from);nodes.add(to);
    const key=JSON.stringify([from,to]);
    const edge=edges.get(key) || {from,to,count:0,active:false};
    edge.count++;
    if (p.number===current) edge.active=true;
    edges.set(key,edge);
  }
  const ids=[...nodes];
  const name=(id:string)=>id ? board.names[id] || id : l("你","You");
  const height=Math.max(232,ids.length*39);
  const pos=new Map(ids.map((id,i)=>{
    const angle=2*Math.PI*i/ids.length-Math.PI/2;
    return [id,{x:182+128*Math.cos(angle),y:height/2+(height/2-33)*Math.sin(angle)}];
  }));
  const selection=edges.has(pinned) && !current ? pinned : "";
  const active=selection ? edges.get(selection) : [...edges.values()].find(edge=>edge.active);
  const entries=[...edges].sort((a,b)=>b[1].count-a[1].count);
  return <div className="zs-graph" data-testid="swarm-graph">
    <div className="zs-line"><b>{l("交接路径","Handoffs")} · {posts.length}</b>
      <small>{l("线宽表示交接次数","Line width shows frequency")}</small></div>
    {ids.length>0 && <svg viewBox={"0 0 364 "+height} role="img" aria-label={l("看板派工与交接次数","Board assignments and handoffs")}>
      <defs>{["normal","active"].map(kind=><marker key={kind} id={arrow+kind} markerWidth="8" markerHeight="8"
        refX="7" refY="4" orient="auto" markerUnits="userSpaceOnUse">
        <path d="M0,0 L8,4 L0,8 Z" fill={kind==="active" ? "var(--brand)" : "var(--text-secondary)"}/></marker>)}</defs>
      {entries.map(([key,edge])=>{
        const a=pos.get(edge.from)!,b=pos.get(edge.to)!;
        const dx=b.x-a.x,dy=b.y-a.y,d=Math.hypot(dx,dy)||1;
        const bend=edges.has(JSON.stringify([edge.to,edge.from])) ? 26 : 8;
        const cx=(a.x+b.x)/2-bend*dy/d, cy=(a.y+b.y)/2+bend*dx/d;
        const gap=Math.min(.84,1/Math.max(Math.abs(b.x-cx)/42,Math.abs(b.y-cy)/18));
        const path=a===b ? "M"+(a.x-18)+","+a.y+" c-40,-42 75,-42 36,-15" :
          "M"+a.x+","+a.y+" Q"+cx+","+cy+" "+(b.x-(b.x-cx)*gap)+","+(b.y-(b.y-cy)*gap);
        return <path key={key} d={path} fill="none" stroke={edge===active ? "var(--brand)" : "var(--text-secondary)"}
          opacity={edge===active ? 1 : active ? .16 : .56} strokeWidth={Math.min(5,1.25+Math.log2(edge.count))}
          markerEnd={"url(#"+arrow+(edge===active ? "active" : "normal")+")"}/>;
      })}
      {[...pos].map(([id,{x,y}])=>{
        const highlight=active?.to===id || active?.from===id;
        const label=Array.from(name(id));
        const limit=/[^\x00-\xff]/.test(name(id)) ? 4 : 8;
        return <g key={id} transform={"translate("+x+" "+y+")"}>
          <title>{name(id)}</title>
          <rect x="-40" y="-15" width="80" height="30" rx="10" fill={highlight ? "var(--zs-wash)" : "var(--surface-1)"}
            stroke={highlight ? "var(--brand)" : "var(--border)"}/>
          <circle cx="-30" r="3" fill={id===board.coordinator ? "var(--accent-violet)" : id===board.verifier ? "var(--accent-teal)" : "var(--brand)"}/>
          <text textAnchor="middle" x="5" y="4" fontSize="12" fontWeight="550" fill="var(--text-primary)">
            {label.length>limit ? label.slice(0,limit-1).join("")+"…" : label.join("")}
          </text>
        </g>;
      })}
    </svg>}
    <small>{current ? l("高亮当前交接","Current handoff highlighted") : l("选择一条路径高亮显示","Select a path to highlight it")}</small>
    {entries.map(([key,edge])=><button key={key} className="zs-route" aria-pressed={edge===active} disabled={!!current}
      onClick={()=>pin(selection===key?"":key)}>
      <span>{name(edge.from)}</span><ArrowRight size={14}/><span>{name(edge.to)}</span><b>{edge.count}</b>
    </button>)}
  </div>;
}
