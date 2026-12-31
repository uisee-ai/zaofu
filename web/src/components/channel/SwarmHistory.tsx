import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowRight, ChevronRight, Filter, List, Network, Pause, Play, Search, SkipBack, SkipForward, Users, X } from "lucide-react";
import { formatDateTime } from "../../lib/uiPreferences";
import { SwarmAvatar } from "../main-bot/TeamIdentity";
import { SwarmMarkdown } from "./SwarmEvidenceSummary";
import { useTeamText } from "../main-bot/useAgentTeam";
import type { Board, Post } from "./SwarmBoard";
import { SwarmGraph, senders } from "./SwarmGraph";
import "./SwarmHistory.css";

export function useLabels() {
  const l = useTeamText();
  const labels: Record<string,string> = {
    coordinate:l("协调求助","Escalation"), claim:l("认领协商","Negotiate"), assist:l("协作子任务","Subtask"),
    accept:l("已认领","Claimed"), counter:l("提出替代方案","Countered"), block:l("阻塞","Blocked"),
    guide:l("调整方案","Replanned"), offer:l("提议转交","Offered"),
    plan:l("分工","Plan"), work:l("交付","Work"), peer:l("同伴提问","Peer question"),
    integrate:l("整合","Integrate"), verify:l("复核","Verify"), revise:l("返工","Revise"),
    invalid_plan:l("格式错误，已请求重新规划","Invalid JSON, requested a fresh plan"),
    draft:l("候选稿","Candidate"), design_review:l("终稿复核","Final review"), clarify:l("待确认","Decision needed"),
    summary:l("汇总","Summary"), queued:l("待唤醒","Queued"), reserved:l("待投递","Reserved"),
    team_verify:l("组合复核","Combined review"), testing:l("正在运行集成测试","Testing combined version"),
    paused:l("已暂停","Paused"), superseded:l("已作废","Superseded"),
    awaiting_check:l("等待批准测试","Awaiting test approval"),
    cancelled:l("已取消","Cancelled"), detached:l("已脱离看板，查看成员记录","Detached · See member history"),
    awaiting_resume:l("回合已完成，等待决策","Completed · Awaiting decision"),
    running:l("运行中","Running"), answered:l("已回答","Answered"), pass:l("复核通过","Passed"),
  };
  return labels;
}

function Reply({text}:{text:string}) {
  const l=useTeamText();
  const [expanded,show]=useState(false);
  if (text.length<120 && !text.includes("\n")) return <SwarmMarkdown content={text}/>;
  const preview=text.replace(/`{3}\w*\n/g,"").replace(/[*`#]+/g,"").trim();
  return <>
    {expanded ? <SwarmMarkdown content={text}/> : <div className="zs-excerpt">{preview.slice(0,160)}</div>}
    <button className="zs-more" aria-expanded={expanded} onClick={()=>show(!expanded)}>
      {expanded ? l("收起回复","Show less") : l("展开回复","Read more")}
    </button>
  </>;
}

function Posts({board,posts,replay,dates,firstNew}:{
  board:Board;posts:Post[];replay:boolean;dates:Map<number,number>;firstNew?:number;
}) {
  const l=useTeamText();
  const labels=useLabels();
  const name=(id:string)=>id ? "@"+(board.names[id] || id) : l("你","You");
  return <ol className="zs-posts" data-testid="board-posts">{posts.map(p=>{
    const at=dates.get(p.number);
    const receipt=!replay && board.review_history?.find(row=>row.number===p.number);
    const time=at ? new Date(at*1000).toISOString() : "";
    const status=p.superseded ? "superseded" : p.decision || p.verdict || p.state;
    return <li key={p.number} data-number={p.number} data-stage={p.stage} data-state={p.state}>
      {p.number===firstNew && <div className="zs-unread">{l("新动态","New")}</div>}
      <div className="zs-byline">
        <SwarmAvatar name={board.names[p.target] || "?"}/>
        <div><b>{senders(board,p).map(name).join(" + ")}</b> <ArrowRight size={12}/> <b>{name(p.target)}</b>
          <small>{labels[p.stage] || p.stage} · <span data-status={status}>{labels[status] || status}</span></small>
        </div>
        <small>#{p.number}{time && <time dateTime={time} title={formatDateTime(time)}>{formatDateTime(time,undefined,true)}</time>}</small>
      </div>
      <div className="zs-content">
        {receipt && (receipt.check_status || receipt.review) && <small data-testid="swarm-review-receipt">
          {receipt.review ? (receipt.found_at==="verify" ? l("独立复核返工","Independent review revision")
            : receipt.found_at==="team_verify" ? l("组合复核返工","Combined review revision") : l("返工依据","Revision for"))
            +" #"+receipt.review : <>
            {p.stage==="team_verify" ? l("组合测试","Combined test") : l("独立测试","Independent test")}
            {" · "}{receipt.check_status==="passed" ? l("通过","Passed") : l("失败","Failed")}
            {receipt.tree && " · "+receipt.tree.slice(0,10)}
            {receipt.retest_of && " · "+l("复测","Retest of")+" #"+receipt.retest_of}
            {receipt.verdict==="revise" && receipt.owner && " · "+l("退回给","Returned to")+" "+name(receipt.owner)}
          </>}
        </small>}
        {p.monitor && <small>{l("监测唤醒","Monitor wake")}</small>}
        {p.repair && <small>{p.repair==="conflict" ? l("自动介入 · 协作冲突","Automatic · conflict")
          : l("自动介入 · 最后一次返工","Automatic · last revision")}</small>}
      {p.quality?.map(msg=><p role="alert" key={msg}>{msg}</p>)}
      {p.model && <small>{p.model}</small>}
      {p.state==="running" && p.quiet_since && <p role="status">{l("本轮持续超过两分钟，请查看成员进度。不会重复派工。",
        "Still running after two minutes. Inspect the member. No duplicate dispatch.")}</p>}
      {!p.answer && p.body && <p className="zs-brief">{p.body}</p>}
      {p.answer && p.stage==="draft" ? <details><summary>{l("查看候选稿","View candidate")}</summary>
        <SwarmMarkdown content={p.answer}/></details>
        : p.answer && (replay || p.stage!=="summary") && <Reply text={p.answer}/>}
      <details className="zs-evidence">
        <summary>{p.ref ? l("回复","Reply to")+" #"+p.ref+" · " : ""}{l("任务与依据","Brief and evidence")}</summary>
        <p>{p.body}</p>
        {p.attempts?.map(a=><small key={a.turn}>{a.kind} · {a.turn}</small>)}
        {p.turn_id && <small>{p.turn_id}</small>}
        {p.evidence && <><b>{p.evidence.path} · {p.evidence.status}</b>
          <code>{p.evidence.artifact_ref}</code><pre>{p.evidence.excerpt}</pre></>}
        {p.version && <code>{p.version}</code>}
        {p.delivery && <code>{p.delivery}</code>}
        {p.head && <small>HEAD {p.head} · tree {p.tree}</small>}
      </details>
      {p.probes?.map((probe,i)=><div data-testid="swarm-probe" key={i}>
        <b>{l("边界推演","Boundary analysis")} · {probe.status==="unspecified" ? l("未定义","Unspecified")
          : probe.status==="mismatch" ? l("不符","Mismatch") : l("相符","Match")}</b>
        <p>{probe.input}</p><p>{l("预期","Expected")} · {probe.expected}</p>
        <p>{l("观察","Observed")} · {probe.observed}</p>
      </div>)}
      {p.blocking?.map((issue,i)=><div key={i} data-testid="design-blocker">
        <b>{l("阻塞","Blocker")} {i+1} · {issue.trigger}</b>
        <p>{issue.steps} → {issue.failure}</p>
        <p>{l("修正","Fix")} · {issue.fix}</p><p>{l("验收","Expect")} · {issue.expected}</p>
      </div>)}
      {p.advice?.map((text,i)=><p key={i}>{l("建议","Suggestion")} · {text}</p>)}
      {p.questions?.map((text,i)=><p key={i}>{l("未决","Open")} · {text}</p>)}
      </div>
    </li>;
  })}</ol>;
}

type Visit=(id:string)=>void;
function Members({board,visit}:{board:Board;visit?:Visit}) {
  const l=useTeamText();
  const labels=useLabels();
  const [term,search]=useState("");
  const recent=[...board.posts].reverse();
  const rows=Object.entries(board.names).map(([id,name])=>{
    const role=id===board.coordinator ? l("协调者","Coordinator") : id===board.verifier ? l("复核者","Verifier") : l("作者","Author");
    const last=recent.find(p=>p.target===id || p.sender===id);
    const tasks=recent.filter(p=>p.target===id && !p.superseded);
    const task=tasks.find(p=>p.state==="running") || tasks[0];
    const model=board.models?.[id] || task?.model;
    const retired=board.retired?.includes(id);
    const paused=board.pause?.member===id;
    const active=board.phase==="pending" && task && ["running","reserved","queued","testing","awaiting_check"].includes(task.state);
    const status=retired ? l("已退出","Retired") : paused ? l("暂停","Paused")
      : active || task?.state==="awaiting_resume" ? labels[task.state] : board.lite && task?.state==="answered" ? l("已提交","Submitted") : board.progress?.authors[name]?.verified ? labels.pass : l("待命","Standing by");
    const rank=retired ? 3 : id===board.coordinator ? 0 : active || paused ? 1 : 2;
    return {id,name,role,model,last,task,status,rank};
  }).filter(row=>[row.name,row.role,row.model].join(" ").toLowerCase().includes(term.trim().toLowerCase()))
    .sort((a,b)=>a.rank-b.rank);
  const render=(row:typeof rows[number])=>{
    const {id,name,role,status,last,task,model}=row;
    const content=<>
      <SwarmAvatar name={name}/>
      <span className="zs-person-copy"><b>@{name}</b> · {role}
        <small>{[task && labels[task.stage],model,last && "#"+last.number].filter(Boolean).join(" · ")}</small>
      </span>
      <span className="zs-person-state" data-rank={row.rank}>{status}</span>
    </>;
    return visit && row.rank!==3 ? <button className="zs-person" key={id} onClick={()=>visit(id)}
      aria-label={l("查看成员对话","Open member conversation")+" @"+name}>{content}<ChevronRight size={14}/></button>
      : <div className="zs-person" key={id}>{content}</div>;
  };
  const retired=rows.filter(m=>m.rank===3);
  return <div className="zs-members" data-testid="board-members">
    <SearchBox value={term} set={search} label={l("搜索成员、角色或模型","Search members, roles or models")}/>
    {rows.filter(m=>m.rank!==3).map(render)}
    {!!retired.length && <details><summary>{l("已退出","Retired")} · {retired.length}</summary>{retired.map(render)}</details>}
    {!rows.length && <p>{l("没有匹配的成员","No matching members")}</p>}
  </div>;
}

function SearchBox({value,set,label}:{value:string;set:(query:string)=>void;label:string}) {
  return <label className="zs-search"><Search size={15}/>
    <input type="search" value={value} onChange={e=>set(e.target.value)} aria-label={label} placeholder={label}/>
  </label>;
}

// Reconstruct evidence only after the corresponding recorded answer.
function useReplay(board:Board) {
  const [step, seek]=useState(0);
  const [playing, play]=useState(false);
  const recorded=(board.timeline || []).filter(e=>e.state!=="reserved");
  // A new post can appear before its first recorded transition. Replay only the recorded prefix.
  const numbers=new Set(board.posts.map(p=>p.number));
  const gap=recorded.findIndex(e=>!numbers.has(e.number));
  const events=gap<0 ? recorded : recorded.slice(0,gap);
  const frame=events[step-1];
  useEffect(()=>{
    if (!playing) return;
    if (step>=events.length) { play(false); return; }
    const timer=window.setTimeout(()=>seek(i=>i+1),1000);
    return ()=>window.clearTimeout(timer);
  },[playing,step,events.length]);
  const states=new Map(events.slice(0,step).map(e=>[e.number,e.state]));
  const visible:Post[]=frame ? board.posts.filter(p=>states.has(p.number)).map(p=>{
    const state=states.get(p.number)!;
    if (state==="answered") {
      const boundary=p.superseded_at;
      if (boundary!==undefined && (board.timeline || []).indexOf(frame)<boundary) return {...p,superseded:false};
      return p;
    }
    // A replay frame must not show the future decision or evidence.
    return {number:p.number, stage:p.stage, target:p.target, sender:p.sender, revision:p.revision, ref:p.ref, state,
      body:["verify","team_verify","design_review"].includes(p.stage) ? "" : p.body};
  }) : board.posts;
  const dates=new Map((frame ? events.slice(0,step) : events).map(e=>[e.number,e.at]));
  const jump=(n:number)=>{play(false);seek(n);};
  function toggle() {
    if (!playing && (step===events.length || !step)) seek(1);
    play(!playing);
  }
  return {step,playing,events,frame,visible,dates,jump,toggle};
}

function Replay({board,replay,compact}:{board:Board;replay:ReturnType<typeof useReplay>;compact:boolean}) {
  const l=useTeamText();
  const labels=useLabels();
  const {events,step,playing,frame,jump,toggle}=replay;
  if (!events.length) return null;
  const stage=frame && board.posts.find(p=>p.number===frame.number)?.stage;
  return <div className="zs-replay" data-testid="board-replay">
    <div>
      <button data-testid="board-play" onClick={toggle}>{playing ? <Pause size={14}/> : <Play size={14}/>}
        {playing ? l("暂停","Pause") : l("回放","Replay")}</button>
      {(!compact || frame) && <><button aria-label={l("上一步","Previous step")} disabled={step===1}
        onClick={()=>jump(Math.max((step || events.length)-1,1))}><SkipBack size={14}/></button>
      <input aria-label={l("回放进度","Replay position")} type="range" min="1" max={events.length}
        value={step||events.length} onChange={e=>jump(Number(e.target.value))}/>
      <button aria-label={l("下一步","Next step")} disabled={!frame || step===events.length}
        onClick={()=>jump(step+1)}><SkipForward size={14}/></button></>}
      {frame && <button onClick={()=>jump(0)} aria-label={l("退出回放","Exit replay")}><X size={15}/></button>}
    </div>
    {frame && <small data-testid="replay-frame">{step}/{events.length} · {formatDateTime(new Date(frame.at*1000).toISOString(),undefined,true)}
      {" · #"}{frame.number} {stage && labels[stage]} · {labels[frame.state]}</small>}
  </div>;
}

function version(p:Post) {
  return [p.state,p.superseded,p.verdict,p.decision,p.turn_id].join("/");
}

export function History({board,onMember,main=false}:{board:Board;onMember?:Visit;main?:boolean}) {
  const l=useTeamText();
  const labels=useLabels();
  const [chosen,choose]=useState<string>();
  const tab=chosen ?? (main && board.phase==="pending" && board.posts.length ? "graph" : "posts");
  const replay=useReplay(board);
  const {visible,frame,dates}=replay;
  useEffect(()=>{if(!chosen && board.posts.length) choose(tab);},[chosen,tab,board.posts.length]);
  const [term,search]=useState("");
  const [from,sender]=useState("");
  const [to,recipient]=useState("");
  const [filter,expand]=useState(false);
  const [follow,track]=useState(false);
  const history=useRef<HTMLDivElement>(null);
  const snapshot=()=>new Map(board.posts.map(p=>[p.number,version(p)]));
  const [seen,read]=useState(snapshot);
  const updates=board.posts.filter(p=>seen.get(p.number)!==version(p));
  const query=term.trim().toLowerCase();
  const filtered=!!(from || to || query);
  const live=tab==="posts" && !frame && !filtered;
  const displayName=(id:string)=>id ? "@"+board.names[id] : l("你","You");
  const results=visible.filter(p=>(!from || senders(board,p).some(id=>(id||"main")===from)) && (!to || to===p.target) &&
    (!query || [p.body,p.answer,p.model,displayName(p.target),...senders(board,p).map(displayName),labels[p.stage],"#"+p.number]
      .join(" ").toLowerCase().includes(query)));
  function showLatest() {
    history.current?.querySelector(".zs-posts > li:last-child")?.scrollIntoView({block:"end"});
    read(snapshot());
  }
  useEffect(()=>{
    if (follow && live && updates.length) showLatest();
  },[follow,live,updates.length,board.posts]);
  const reset=()=>{search("");sender("");recipient("");};
  const options=Object.entries(board.names).map(([id,name])=><option key={id} value={id}>@{name}</option>);
  const modes=[
    ["graph",l("协作图","Graph"),Network,null],
    ["posts",l("动态","Activity"),List,visible.length],
    ["members",l("成员","Members"),Users,Object.keys(board.names).length]
  ] as const;
  return <div className="zs-history" ref={history}>
    <div className="zs-tools">
      <div role="group" aria-label={l("协作视图","Swarm views")} className="zs-tabs">
        {modes.map(([id,label,Icon,count])=><button key={id} aria-pressed={id===tab} data-testid={"board-tab-"+id}
          onClick={()=>{
            if (id==="members") replay.jump(0);
            choose(id);
          }}><Icon size={15}/>{label}{count!==null && <span>{count}</span>}</button>)}
      </div>
      {(tab==="graph" || (tab==="posts" && frame)) && <Replay board={board} replay={replay} compact={false}/>}
      {tab==="posts" && <>
        <div className="zs-search-row">
          <SearchBox value={term} set={search} label={l("搜索消息或编号","Find posts or #")}/>
          {!frame && <Replay board={board} replay={replay} compact/>}
          <button data-testid="board-filter" aria-expanded={filter} aria-label={l("筛选收发成员","Filter participants")}
            aria-pressed={filter || !!(from || to)} onClick={()=>expand(!filter)}><Filter size={15}/></button>
          {board.phase==="pending" && !frame && <button aria-pressed={follow} disabled={filtered}
            data-testid="board-follow" onClick={()=>{if(!follow) showLatest();track(!follow);}}>
            <ArrowDown size={14}/>{l("跟随","Follow")}</button>}
        </div>
        {filter && <div className="zs-search-row">
          <select aria-label={l("发送者","From")} value={from} onChange={e=>sender(e.target.value)}>
            <option value="">{l("所有发送者","All senders")}</option><option value="main">{l("你","You")}</option>{options}
          </select>
          <select aria-label={l("接收者","To")} value={to} onChange={e=>recipient(e.target.value)}>
            <option value="">{l("所有接收者","All recipients")}</option>{options}
          </select>
        </div>}
        {filtered && <div className="zs-line"><small>{results.length} {l("条记录",results.length===1?"match":"matches")}</small>
          <button onClick={reset}><X size={13}/>{l("清除筛选","Clear filters")}</button></div>}
        {live && !!updates.length && !follow && <button data-testid="board-new" onClick={()=>{
          history.current?.querySelector(".zs-unread")?.scrollIntoView({block:"center"});read(snapshot());
        }}>{updates.length} {l("条新动态",updates.length===1?"update":"updates")}<ArrowDown size={14}/></button>}
      </>}
    </div>
    {tab==="posts" && <>
      {!results.length && <p className="zs-empty">{filtered ? l("没有匹配的记录","No matching posts") : l("等待第一条记录","Waiting for the first post")}</p>}
      <Posts board={board} posts={results} dates={dates} replay={!!frame} firstNew={live ? updates[0]?.number : undefined}/>
    </>}
    {tab==="members" && <Members board={board} visit={onMember}/>}
    {tab==="graph" && <SwarmGraph board={board} posts={visible} current={frame?.number} onMember={onMember} labels={labels} all={()=>choose("posts")}/>}
  </div>;
}
