import { useEffect, useRef, useState } from "react";
import { MarkdownText } from "../agent-session/MarkdownText";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText } from "../main-bot/useAgentTeam";
import type { OpenWorkflow } from "../main-bot/SwarmLinks";
import type { Swarm } from "./ChannelSwarm";
import { SwarmControls, SwarmGraph } from "./SwarmControls";

type Check = {
  path:string; command:string; blob:string; head:string; tree:string; checkout_id:string; request_id:string;
};

export type Post = {
  monitor?:boolean; superseded?:boolean; superseded_at?:number; quiet_since?:number; waiting?:string; model?:string;
  quality?:string[]; attempts?:{turn:string;kind:string}[];
  blocking?: {trigger:string; steps:string; failure:string; fix:string; expected:string}[];
  advice?:string[]; questions?:string[];
  probes?:{input:string;expected:string;observed:string;status:"match"|"mismatch"|"unspecified"}[];
  decision?:string; check?: Check; repair?:string | boolean;
  evidence?: {status:string; artifact_ref:string; path:string; excerpt:string};
  number: number; ref: number; stage: string; sender: string; target: string; body: string;
  answer?: string; state: string; verdict?: string; version?: string; turn_id?: string;
  head?: string; tree?: string; delivery?: string; mode?: string;
};
export type Board = {
  revision?:number; verified?:Record<string,string>; models?:Record<string,string>; retired?:string[];
  quality?:boolean; clarification?:{question:string;version:string;number:number};
  pause?:{kind:string;member:string;number:number;turn:string;at?:number;retry_after?:number};
  changes?:{goal:string;at:string;invalidated:Record<string,string>;affected:string[];resolution?:{question:string}}[];
  design?: "risk" | "review"; profiles?:string[];
  id: string; phase: string; goal: string; reason: string; summary: string; mode: string;
  names: Record<string,string>; coordinator: string; verifier: string; posts: Post[];
  armed: boolean; created: string; expires:number;
  timeline?: {number:number;state:string;at:number}[];
  progress?: {turns_left:number; questions_left:number;
    authors: Record<string,{verified:boolean; pending:string[]; revisions_left:number; interventions_left:number}>};
};

function useLabels() {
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
    team_verify:l("团队集成复核","Team verification"), testing:l("正在运行集成测试","Testing combined version"),
    paused:l("已暂停","Paused"), superseded:l("已作废","Superseded"),
    awaiting_check:l("等待批准测试","Awaiting test approval"),
    cancelled:l("已取消","Cancelled"), detached:l("已脱离看板，查看成员记录","Detached · See member history"),
    running:l("运行中","Running"), answered:l("已回答","Answered"), pass:l("复核通过","Passed"),
  };
  return labels;
}

function Posts({board, posts, replay=false}: {board:Board; posts:Post[]; replay?:boolean}) {
  const l=useTeamText();
  const labels=useLabels();
  const name = (id:string) => id ? "@"+board.names[id] : l("你","You");
  return <ol className="zs-posts" data-testid="board-posts">{posts.map(p=>
    <li key={p.number} data-stage={p.stage} data-state={p.state}>
      <div className="zs-line"><b>#{p.number} {labels[p.stage]} · {name(p.sender)} → {name(p.target)}</b>
        {p.monitor && <small>{l("监测唤醒","Monitor wake")}</small>}
        {p.repair && <small>{p.repair==="conflict" ? l("自动介入 · 协作冲突","Automatic · conflict")
          : l("自动介入 · 最后一次返工","Automatic · last revision")}</small>}
        <small>{labels[p.superseded?"superseded":p.decision || p.verdict || p.state]}</small></div>
      {p.quality?.map(msg=><p role="alert" key={msg}>{msg}</p>)}
      {p.model && <small>{p.model}</small>}
      {p.state==="running" && p.quiet_since && <p role="status">{l("本轮持续超过两分钟，请查看成员进度。不会重复派工。",
        "Still running after two minutes. Inspect the member. No duplicate dispatch.")}</p>}
      <details>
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
      {p.answer && p.stage==="draft" ? <details><summary>{l("查看候选稿","View candidate")}</summary>
        <MarkdownText content={p.answer}/></details>
        : p.answer && (replay || p.stage!=="summary") && <MarkdownText content={p.answer}/>}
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
    </li>)}</ol>;
}

function History({board}:{board:Board}) {
  const l=useTeamText();
  const labels=useLabels();
  const [step, seek]=useState(0);
  const [playing, play]=useState(false);
  const events=(board.timeline || []).filter(e=>e.state!=="reserved");
  const frame=events[step-1];
  useEffect(()=>{
    if (!playing) return;
    if (step>=events.length) { play(false); return; }
    const timer=window.setTimeout(()=>seek(i=>i+1),1000);
    return ()=>window.clearTimeout(timer);
  },[playing,step,events.length]);
  const states=new Map(events.slice(0,step).map(e=>[e.number,e.state]));
  const visible=frame ? board.posts.filter(p=>states.has(p.number)).map(p=>{
    const state=states.get(p.number)!;
    if (state==="answered") {
      const boundary=p.superseded_at;
      if (boundary!==undefined && (board.timeline || []).indexOf(frame)<boundary) return {...p,superseded:false};
      return p;
    }
    // A replay frame must not show the future decision or evidence.
    return {number:p.number, stage:p.stage, target:p.target, sender:p.sender, ref:p.ref, state,
      body:["verify","team_verify","design_review"].includes(p.stage) ? "" : p.body};
  }) : board.posts;
  return <>
    {!!events.length && <div className="zs-replay" data-testid="board-replay">
      <div className="zs-line">
        <button data-testid="board-play" onClick={()=>{
          if(step===events.length || !step) seek(1);
          play(!playing);
        }}>{playing ? l("暂停","Pause") : l("回放","Replay")}</button>
        <small>{frame ? step+" / "+events.length : l("当前记录","Current history")}</small>
        {frame && <button onClick={()=>{play(false);seek(0);}}>{l("退出回放","Exit replay")}</button>}
      </div>
      <input aria-label={l("回放进度","Replay position")} type="range" min="1" max={events.length}
        value={step||events.length} onChange={e=>{play(false);seek(Number(e.target.value));}}/>
      {frame && <div data-testid="replay-frame">{new Date(frame.at*1000).toLocaleTimeString()} · #{frame.number}
        {" "}{labels[board.posts[frame.number-1].stage]} · {labels[frame.state]}</div>}
    </div>}
    <SwarmGraph board={board} posts={visible}/>
    <Posts board={board} posts={visible} replay={!!frame}/>
  </>;
}

function Progress({board}:{board:Board}) {
  const labels=useLabels();
  const l=useTeamText();
  if (!board.progress) return null;
  const {authors,turns_left,questions_left}=board.progress;
  const list=Object.entries(authors);
  const count=list.filter(([,row])=>row.verified).length;
  return <section className="zs-progress" data-testid="board-progress">
    <div className="zs-line"><strong>{l("复核通过","Verified")} {count}/{list.length}</strong>
      <small>{l("剩余轮次","Turns left")} {turns_left} · {l("提问","Questions")} {questions_left}</small>
    </div>
    <progress max={list.length} value={count}/>
    {list.map(([name,row])=><div className="zs-line" key={name}>
      <b>@{name}</b><span>{row.verified && labels.pass} {[...new Set(row.pending)].map(k=>labels[k]).join(" · ")}</span>
      <small>{l("可求助","Escalations left")} {row.interventions_left} · {l("可返工","Revisions left")} {row.revisions_left}</small>
    </div>)}
    {board.phase==="pending" && <small>{l("截止","Until")} {new Date(board.expires*1000).toLocaleTimeString()}</small>}
  </section>;
}

function WorkflowHandoff({swarm,board,open}:{swarm:Swarm;board:Board;open:OpenWorkflow}) {
  const l=useTeamText();
  const [id,select]=useState("");
  const options=swarm.workflow_options || [];
  const route=options.find(r=>r.routeId===id);
  const source="Swarm "+board.id+" · "+board.posts.at(-1)?.turn_id;
  const [objective,edit]=useState(board.goal+"\n\n"+board.summary);
  return <details data-testid="swarm-workflow">
    <summary>{l("转入 Workflow","Continue in Workflow")}</summary>
    <p>{l("核对目标与复核结论。只移交文字，不合并工作树。执行前仍须审核。","Review the goal and findings. Only text is transferred. Execution requires separate review.")}</p>
    <small>{source}</small>
    {!options.length ? <p>{l("当前项目未配置可用的交付流程。","No compatible route in this project.")}</p> : <>
      <label>{l("工作流","Workflow")}<select value={id} onChange={e=>select(e.target.value)}>
        <option value="">{l("选择流程","Select route")}</option>
        {options.map(o=><option key={o.routeId}>{o.routeId}</option>)}
      </select></label>
      <label>{l("交付目标","Objective")}<textarea rows={6} value={objective} onChange={e=>edit(e.target.value)}/></label>
      <button className="zs-send" data-testid="swarm-preview" disabled={!route||!objective.trim()}
        onClick={()=>route && open({...route, title:source, objective:objective.trim()+"\n\n"+source})}>
        {l("确认并预览 Workflow","Confirm and preview Workflow")}</button>
    </>}
  </details>;
}

export function SwarmBoard({swarm, project, enabled, refresh, initialGoal, updateGoal, onStarted, onWorkflow}: {
  initialGoal?:string; updateGoal?:string; onStarted?:()=>void; onWorkflow?:OpenWorkflow;
  swarm: Swarm; project: string; enabled: boolean; refresh: ()=>Promise<void>;
}) {
  const l = useTeamText();
  const reviewers = swarm.members.filter(m=>m.role==="review");
  const [coordinator, lead] = useState(reviewers.find(m=>/^pm$/i.test(m.name))?.id || reviewers[0]?.id || "");
  const [verifier, verify] = useState(reviewers.find(m=>/^qa$/i.test(m.name))?.id || reviewers.at(-1)?.id || "");
  const [goal, edit] = useState(initialGoal || "");
  const [integration, setIntegration] = useState("");
  const [design, setDesign] = useState("");
  const [quality, setQuality] = useState(true);
  const [write, execute] = useState(false);
  const [limits, setLimits] = useState<Record<string,{files?:string;test?:string}>>({});
  const writers = swarm.members.filter(m=>m.role!=="review");
  const [busy, pending] = useState(false);
  const [error, fail] = useState("");
  const retry = useRef<{key:string;id:string}>();
  const board = swarm.boards?.[0];
  const running = board?.phase==="pending";
  const ready = swarm.members.every(m=>m.history.at(-1)?.state==="completed" && !m.pending);
  const allowed = reviewers.length>=2 && swarm.members.length>=3 && swarm.members.length<=8;
  const check = async (post:Post, review:Check) => {
    pending(true); fail("");
    try {
      if (post.stage==="team_verify") {
        await mbFetch(project, "/threads/"+encodeURIComponent(swarm.parent)+"/team", {
          method:"POST",body:{action:"swarm_board_check",id:board?.id,swarm:swarm.id,channel:swarm.channel,
            topic:swarm.topic,check:review,confirmed:true},
        });
      } else await mbFetch(project, "/threads/"+encodeURIComponent(post.sender)+"/review/checks", {
        method:"POST", body:{...review,confirmed:true},
      });
    } catch(e) { fail(String(e)); }
    finally { await refresh(); pending(false); }
  };
  const submit = async (op: "start"|"resume"|"stop")=>{
    const scope = {action:"swarm_board_"+op, swarm:swarm.id, channel:swarm.channel, topic:swarm.topic};
    const body = op === "start" ? {...scope, goal:goal.trim(), coordinator, verifier, quality, confirmed:true,
      ...(!write && design ? {design} : {}),
      ...(write && integration.trim() ? {integration_test:integration.trim()} : {}),
      scopes:write ? Object.fromEntries(writers.map(({id})=>[id,{
        files:limits[id]?.files?.split("\n").map(f=>f.trim()).filter(Boolean), test:limits[id]?.test?.trim(),
      }])) : {},
      mode:write?"execute":"ask", previous:Object.fromEntries(swarm.members.map(m=>[m.id,m.history.at(-1)?.turn_id]))}
      : {...scope,id:board?.id,confirmed:op==="resume"};
    const key=JSON.stringify(body);
    if(retry.current?.key!==key) retry.current={key,id:teamRequestId()};
    pending(true); fail("");
    try {
      const result=await mbFetch<{ok:boolean;reason?:string}>(project,"/threads/"+encodeURIComponent(swarm.parent)+"/team",
        {method:"POST",body:{...body,request_id:retry.current.id}});
      if(!result.ok) throw new Error(result.reason);
      if(op==="start"){ edit(""); execute(false); setDesign(""); setIntegration(""); onStarted?.(); }
      retry.current=undefined;
    } catch(e){fail(String(e));}
    finally{await refresh();pending(false);}
  };
  const options = reviewers.map(m=><option key={m.id} value={m.id}>{m.name}</option>);
  const setup = !running && !swarm.archived && (allowed ? <form onSubmit={e=>{e.preventDefault();void submit("start");}}>
        <div className="zs-line">
          <label>{l("协调","Coordinator")} <select data-testid="board-lead" value={coordinator} onChange={e=>lead(e.target.value)}>{options}</select></label>
          <label>{l("复核","Verifier")} <select data-testid="board-verifier" value={verifier} onChange={e=>verify(e.target.value)}>{options}</select></label>
        </div>
        <p>{l("作者","Authors")} · {swarm.members.filter(m=>![coordinator,verifier].includes(m.id)).map(m=>"@"+m.name).join(" · ")}</p>
        <textarea data-testid="board-goal" rows={3} maxLength={600} value={goal} onChange={e=>edit(e.target.value)}
          placeholder={l("共同目标、工作边界和验收要求","Goal, scope and acceptance criteria")} />
        {goal.length>600 && <p role="alert">{l("请将共享目标缩短至 600 字符内。","Shorten the shared goal to 600 characters.")}</p>}
        <label className="zs-inline"><input type="checkbox" data-testid="board-quality" checked={quality}
          onChange={e=>setQuality(e.target.checked)}/>{l("核对业务假设、边界和终稿","Check assumptions, boundaries and final output")}</label>
        {!write && <label>{l("只读协作方式","Read-only method")}
          <select data-testid="board-design" value={design} onChange={e=>setDesign(e.target.value)}>
            <option value="">{l("常规汇总","Standard summary")}</option>
            <option value="review">{l("设计 · 终稿复核","Design · final review")}</option>
            <option value="risk">{l("设计 · 风险分工与终稿复核","Design · risk assignments and final review")}</option>
          </select>
          {design && <small>{l("复核者检查完整候选稿，最多修正两次。仅发布通过复核的原文。",
            "The verifier checks the whole design. Up to two corrections. Only the approved text is published.")}</small>}
        </label>}
        {swarm.members.some(m=>m.role!=="review") && <label>
          <input type="checkbox" checked={write} onChange={e=>execute(e.target.checked)}/>
          {l("允许写入成员在独立工作树执行，修改仍需审批","Run writers in isolated worktrees. Edits still require approval.")}
        </label>}
        {write && writers.map(({id,name,branch})=><fieldset key={id}>
          <legend>@{name} · {branch}</legend>
          <label>{l("允许修改的文件，每行一个相对路径","Allowed files, one relative path per line")}
            <textarea required rows={2} value={limits[id]?.files||""} data-testid="board-files"
              onChange={e=>setLimits({...limits,[id]:{...limits[id],files:e.target.value}})} /></label>
          <label>{l("已有回归测试路径，每版单独批准运行","Existing regression file, approved per version")}
            <input required value={limits[id]?.test||""} placeholder="tests/test_example.py" data-testid="board-test"
              onChange={e=>setLimits({...limits,[id]:{...limits[id],test:e.target.value}})} /></label>
        </fieldset>)}
        {write && <fieldset>
          <legend>{l("团队集成测试","Combined regression")}</legend>
          <label>{writers.length>1 ? l("必填，所有作者需使用同一基线","Required for writers sharing a common base")
            : l("选填，使用独立副本验证","Optional check in a separate copy")}
            <input data-testid="board-integration-test" required={writers.length>1}
              value={integration} onChange={e=>setIntegration(e.target.value)} placeholder="tests/test_integration.py" /></label>
          <small>{l("使用基线中已有的测试文件。各作者的可写范围必须分开，且不能包含测试文件。",
            "Use an existing test on the base. Keep writer scopes separate and exclude the selected tests.")}</small>
        </fieldset>}
        <p className="zs-meta">{l("目标和看板回复在团队内共享，私聊保留。后台最多 1 小时，每位作者最多返工 2 次。",
          "The team shares this goal and board replies. Private chats stay separate. Up to one hour and two revisions per author.")}</p>
        {!ready && <p>{l("请先完成成员当前轮次。","Finish current turns first.")}</p>}
        <button type="submit" className="zs-send" data-testid="board-start"
          disabled={!enabled||busy||!ready||!goal.trim()||goal.length>600||coordinator===verifier}>
          {write ? l("确认执行协作","Confirm execution") : l("启动只读协作","Start read-only board")}</button>
      </form> : <p>{l("需 3 至 8 位成员，其中至少两位只读成员分别协调和复核。",
        "Select 3–8 members including two reviewers for coordination and verification.")}</p>);
  return (
    <div className="zs-scroll zs-board" data-testid="swarm-board">
      {board && setup ? <details className="zs-new-board" open={initialGoal ? true : undefined}>
        <summary>{l("发起新一轮协作","Start a new board")}</summary>
        {setup}
      </details> : setup}
      {error && <p role="alert">{error}</p>}
      {board && <>

        <div className="zs-line">
          <b data-testid="board-phase" data-phase={board.phase}>{running && board.clarification ? l("待确认业务规则","Decision needed")
            : running && board.pause ? l("派工已暂停","Dispatch paused")
            : running ? (board.armed ? l("协作中","Active") : l("等待重新授权","Awaiting authorization"))
            : board.phase==="reviewed" ? l("复核完成，等待人工验收","Reviewed · Awaiting acceptance")
            : board.phase==="blocked" ? l("已阻塞","Blocked") : l("已停止","Stopped")}</b>
          {running && !swarm.archived && <>
            {!board.armed && <button disabled={busy||!enabled} onClick={()=>void submit("resume")}>
              {board.mode==="execute" ? l("恢复执行协作","Resume execution") : l("恢复只读协作","Resume read-only")}</button>}
            <button data-testid="board-stop" disabled={busy||!enabled} onClick={()=>void submit("stop")}>{l("停止后续派发","Stop new turns")}</button>
          </>}
        </div>
        <p className="zs-meta">{l("团队共享","Shared with team")} · {l("协调","Coordinator")} @{board.names[board.coordinator]} · {l("复核","Verifier")} @{board.names[board.verifier]}</p>
        <details open={running}><summary>{l("共同目标","Shared goal")}</summary><p>{board.goal}</p></details>
        {!!board.changes?.length && <details data-testid="swarm-revisions"><summary>
          {l("目标修订","Goal revision")} · {board.revision}</summary>
          {board.changes.map((entry,i)=><div key={i}>
            {entry.resolution && <p>{l("已回应","Answered")} · {entry.resolution.question}</p>}
            <p>{entry.goal}</p><small>{l("已撤销审核","Invalidated reviews")} · {Object.keys(entry.invalidated).length}</small>
          </div>)}
        </details>}
        {running && board.armed && !swarm.archived && enabled && <SwarmControls key={[board.id,board.pause?.turn,board.clarification?.version,board.revision,updateGoal].join("/")}
          {...{board,swarm,project,refresh,updateGoal}} done={onStarted}/>}
        <Progress board={board}/>
        {board.reason && <p role="status">{board.reason}</p>}
        {board.mode==="ask" && <p className="zs-meta">{l("只读评审，未执行独立测试。","Read-only review. No independent tests run.")}</p>}
        {running && !board.pause && !board.clarification && board.posts.map(p=>p.state==="awaiting_check" && p.check &&
          <section key={p.number} className="zs-check">
            <b>{p.stage==="team_verify" ? l("在临时副本测试已复核的组合版本","Test the reviewed combination in a temporary copy")
              : "@"+board.names[p.sender]+" · "+l("在成员工作树运行测试","Run in the member checkout")}</b>
            {p.stage==="team_verify" && <small>{l("不会合并分支。测试通过后仍需 QA 复核。",
              "Branches stay separate. A passing test still requires QA review.")}</small>}
            <code>{p.check.command}</code>
            <small>HEAD {p.check.head} · tree {p.check.tree} · blob {p.check.blob}</small>
            <p>{l("将在主机执行此版本的项目代码。请先检查工作树和测试文件。",
              "Runs this version of project code on the host. Inspect the checkout and test file first.")}</p>
            <button type="button" className="zs-send" data-testid={p.stage==="team_verify"?"board-confirm-combined":"board-confirm-test"}
              disabled={busy||!enabled||!board.armed} onClick={()=>void check(p,p.check!)}>
              {l("确认运行此版本的测试","Run test on this version")}
            </button>
          </section>)}
        {(board.design || board.quality) && <div className="zs-line" data-testid="design-status">
          <b>{l("终稿复核","Final review")} · {board.phase==="reviewed" ? l("通过","Passed")
            : l("尚未通过","Pending approval")}</b>
          <small>{board.profiles?.join(" · ")} {l("修正","Corrections")} {Math.max(0,board.posts.filter(p=>p.stage==="draft" && !p.superseded).length-1)}/2</small>
        </div>}
        {board.phase==="reviewed" && board.summary && <section className="zs-summary" data-testid="board-summary"><MarkdownText content={board.summary}/></section>}
        {board.phase==="reviewed" && enabled && !swarm.archived && onWorkflow &&
          <WorkflowHandoff key={"handoff-"+board.id} board={board} swarm={swarm} open={onWorkflow}/>}
        <History key={board.id} board={board}/>
      </>}
      {swarm.boards?.slice(1).map(b=><details key={b.id}><summary>{b.goal} · {new Date(b.created).toLocaleString()}</summary>
        <p>{b.summary||b.reason}</p><History board={b}/></details>)}
    </div>
  );
}
