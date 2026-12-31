import { useRef, useState } from "react";
import { SwarmEvidenceSummary } from "./SwarmEvidenceSummary";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText } from "../main-bot/useAgentTeam";
import type { OpenWorkflow } from "../main-bot/SwarmLinks";
import type { Swarm } from "./ChannelSwarm";
import { CheckCheck, ChevronDown, CircleDot, FileText } from "lucide-react";
import { SwarmDecision, needsDecision } from "./SwarmDecision";
import { SwarmControls } from "./SwarmControls";
import { History, useLabels } from "./SwarmHistory";

type Check = {
  path:string; command:string; blob:string; head:string; tree:string; checkout_id:string; request_id:string;
};

export type Post = {
  revision?:number; check_lease?:boolean;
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
  lite?:boolean; test_grant?:{closed?:boolean;version:string;until:number;used:string[]};
  usage?:{turns:number;peak:number;overlap:number;elapsed:number|null;billed:number;cost_usd:number|null};
  version?:string; round?:number; acceptance?:{at:string;version:string};
  final_review?: {draft:number; review:number; verdict:"pass"; reviewer:string; version:string; versions:Record<string,string>};
  review_history?: {found_at?:string; version?:string; stage:string; number:number; state:string; owner?:string; review?:number;
    artifact_ref?:string; digest?:string; reviewer?:string; verdict?:string; check_status?:string; tree?:string; retest_of?:number; superseded?:boolean}[];
  revision?:number; verified?:Record<string,string>; models?:Record<string,string>; retired?:string[];
  rework_author?:string; quality?:boolean; clarification?:{question:string;version:string;number:number};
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

export function SwarmUsage({board}:{board:Board}) {
  const l=useTeamText();
  const u=board.usage;
  if(!u) return null;
  const seconds=(value:number)=>value.toFixed(1)+l(" 秒","s");
  return <small className="zs-usage" data-testid="swarm-usage">
    {u.turns} {l("轮","turns")}{u.elapsed!=null && " · "+seconds(u.elapsed)}
    {" · "}{l("并行峰值","Peak parallelism")} {u.peak} · {l("重叠","Overlap")} {seconds(u.overlap)}
    {" · "}{u.cost_usd==null ? l("未提供费用","Cost unavailable") :
      "$"+u.cost_usd.toFixed(4)+(u.billed<u.turns ? " ("+u.billed+"/"+u.turns+")" : "")}
  </small>;
}

function Progress({board}:{board:Board}) {
  const labels=useLabels();
  const l=useTeamText();
  if (!board.progress) return null;
  const {authors,turns_left,questions_left}=board.progress;
  const list=Object.entries(authors);
  const count=list.filter(([,row])=>row.verified).length;
  return <details className="zs-progress" data-testid="board-progress">
    <summary><CheckCheck size={15}/><b>{l("复核通过","Verified")} {count}/{list.length}</b>
      <ChevronDown size={14}/>
    </summary>
    <div className="zs-line">
      <small>{l("剩余轮次","Turns left")} {turns_left} · {l("提问","Questions")} {questions_left}</small>
    </div>
    {list.map(([name,row])=><div className="zs-line" key={name}>
      <b>@{name}</b><span>{row.verified && labels.pass} {[...new Set(row.pending)].map(k=>labels[k]).join(" · ")}</span>
      <small>{l("可求助","Escalations left")} {row.interventions_left} · {l("可返工","Revisions left")} {row.revisions_left}</small>
    </div>)}
    {board.phase==="pending" && <small>{l("截止","Until")} {new Date(board.expires*1000).toLocaleTimeString()}</small>}
  </details>;
}

function reviewReceipt(board:Board, l:ReturnType<typeof useTeamText>) {
  const final=board.final_review;
  if (!final) return "";
  return l("终审通过","Final review passed")+" #"+final.review+" · @"+(board.names[final.reviewer] || final.reviewer)
    +" · "+l("稿件","Draft")+" #"+final.draft+" · "+(board.acceptance ? l("已验收","Accepted") : l("待人工验收","Awaiting human acceptance"));
}

function WorkflowHandoff({swarm,board,open}:{swarm:Swarm;board:Board;open:OpenWorkflow}) {
  const l=useTeamText();
  const [id,select]=useState("");
  const options=swarm.workflow_options || [];
  const route=options.find(r=>r.routeId===id);
  const source="Swarm "+board.id+" · "+board.posts.at(-1)?.turn_id;
  const [objective,edit]=useState([board.goal,board.summary,reviewReceipt(board,l)].filter(Boolean).join("\n\n"));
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

export function SwarmBoard({swarm, project, enabled, refresh, initialGoal, updateGoal, onStarted, onWorkflow, onMember, showDecision}: {
  showDecision?:()=>void;
  onMember?:(id:string)=>void;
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
  const earlyRevision = board?.review_history?.find(r=>r.found_at==="verify" && !r.superseded);
  const combinedFailure = board?.review_history?.some(r=>r.stage==="team_verify" && r.check_status==="failed" && !r.superseded);
  const ready = swarm.members.every(m=>m.history.at(-1)?.state==="completed" && !m.pending);
  const allowed = reviewers.length>=2 && swarm.members.length>=3 && swarm.members.length<=8;
  const submit = async (op: "start"|"resume"|"stop"|"revoke")=>{
    const scope = {action:"swarm_board_"+op, swarm:swarm.id, channel:swarm.channel, topic:swarm.topic};
    const body = op === "start" ? {...scope, goal:goal.trim(), coordinator, verifier, quality, confirmed:true,
      ...(!write && design ? {design} : {}),
      ...(write && integration.trim() ? {integration_test:integration.trim()} : {}),
      scopes:write ? Object.fromEntries(writers.map(({id})=>[id,{
        files:limits[id]?.files?.split("\n").map(f=>f.trim()).filter(Boolean), test:limits[id]?.test?.trim(),
      }])) : {},
      mode:write?"execute":"ask", previous:Object.fromEntries(swarm.members.map(m=>[m.id,m.history.at(-1)?.turn_id]))}
      : {...scope,id:board?.id,confirmed:op==="resume",...(op==="revoke" ? {
        revision:board?.revision || 0,version:board?.test_grant?.version} : {})};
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
          <legend>{l("组合测试","Combined regression")}</legend>
          <label>{writers.length>1 ? l("必填，所有作者需使用同一基线","Required for writers sharing a common base")
            : l("选填，使用独立副本验证","Optional check in a separate copy")}
            <input data-testid="board-integration-test" required={writers.length>1}
              value={integration} onChange={e=>setIntegration(e.target.value)} placeholder="tests/test_integration.py" /></label>
          <small>{l("使用基线中已有的测试文件。各作者的可写范围必须分开，且不能包含测试文件。",
            "Use an existing test on the base. Keep writer scopes separate and exclude the selected tests.")}</small>
        </fieldset>}
        <p className="zs-meta">{l("目标和看板回复在看板内共享，私聊保留。后台最多 1 小时，每位作者最多返工 2 次。",
          "Board members share this goal and replies. Private chats stay separate. Up to one hour and two revisions per author.")}</p>
        {!ready && <p>{l("请先完成成员当前轮次。","Finish current turns first.")}</p>}
        <button type="submit" className="zs-send" data-testid="board-start"
          disabled={!enabled||busy||!ready||!goal.trim()||goal.length>600||coordinator===verifier}>
          {write ? l("确认执行协作","Confirm execution") : l("启动只读协作","Start read-only board")}</button>
      </form> : <p>{l("需 3 至 8 位成员，其中至少两位只读成员分别协调和复核。",
        "Select 3–8 members including two reviewers for coordination and verification.")}</p>);
  return (
    <div className="zs-scroll zs-board" data-testid="swarm-board">
      {board && setup && initialGoal ? <details className="zs-new-board" open={initialGoal ? true : undefined}>
        <summary>{l("发起新一轮协作","Start a new board")}</summary>
        {setup}
      </details> : !board && setup}
      {error && <p role="alert">{error}</p>}
      {board && <>

        <div className="zs-line zs-phase">
          <b data-testid="board-phase" data-phase={board.phase}><CircleDot size={14}/>{running && board.clarification ? l("待确认业务规则","Decision needed")
            : running && board.pause ? l("派工已暂停","Dispatch paused")
            : running ? (board.armed ? l("协作中","Active") : l("等待重新授权","Awaiting authorization"))
            : board.acceptance ? l("已验收","Accepted") : board.phase==="summarized" ? l("已汇总，待验收","Summarized · Awaiting acceptance") : board.phase==="reviewed" ? l("复核完成，等待人工验收","Reviewed · Awaiting acceptance")
            : board.phase==="blocked" ? l("已阻塞","Blocked") : l("已停止","Stopped")}</b>
          {running && !swarm.archived && <>
            {!board.armed && <button disabled={busy||!enabled} onClick={()=>void submit("resume")}>
              {board.mode==="execute" ? l("恢复执行协作","Resume execution") : l("恢复只读协作","Resume read-only")}</button>}
            <button data-testid="board-stop" disabled={busy||!enabled} onClick={()=>void submit("stop")}>{l("停止后续派发","Stop new turns")}</button>
          </>}
        </div>
        {board.lite && <small className="zs-meta">Lite · {l("只读汇总，未独立复核","Read-only summary, no independent review")}</small>}
        <SwarmUsage board={board}/>
        {running && board.test_grant && !board.test_grant.closed && board.armed && board.test_grant.until*1000>Date.now() &&
          <div className="zs-line">
            <small>{l("首版测试已授权至","First revision tests approved until")} {new Date(board.test_grant.until*1000).toLocaleTimeString()}</small>
            <button disabled={busy || !enabled} onClick={()=>void submit("revoke")}>{l("撤销后续授权","Revoke remaining tests")}</button>
          </div>}
        {needsDecision(board) && !swarm.archived && enabled && (showDecision ?
          <button className="zs-jump" onClick={showDecision}>{l("在对话中处理","Respond in chat")}</button>
          : <SwarmDecision key={[board.id,board.pause?.turn,board.clarification?.version,board.revision].join("/")}
            {...{board,swarm,project,refresh,enabled}}/>)}
        {(board.phase==="reviewed" || board.phase==="summarized") && board.summary && <details className="zs-summary" data-testid="board-summary">
          <summary><FileText size={16}/>{l("查看完整交付","Read full delivery")}<ChevronDown size={15}/></summary>
          {board.final_review && <p data-testid="swarm-final-review">{reviewReceipt(board,l)}</p>}
          <SwarmEvidenceSummary board={board}/>
        </details>}
        {showDecision && !updateGoal && <History key={board.id} board={board} onMember={onMember} main/>}
        <div className="zs-overview">
          <details className="zs-goal"><summary title={board.goal}>
            {l("共同目标","Shared goal")}<span> · {board.goal}</span>
          </summary>
            <small>{l("看板共享","Board members")} · {l("协调","Coordinator")} @{board.names[board.coordinator]}{!board.lite && <> · {l("复核","Verifier")} @{board.names[board.verifier]}</>}</small>
            <p>{board.goal}</p>
          </details>
          {!board.lite && <Progress board={board}/>}
        </div>
        {!!board.changes?.length && <details data-testid="swarm-revisions"><summary>
          {l("目标修订","Goal revision")} · {board.revision}</summary>
          {board.changes.map((entry,i)=><div key={i}>
            {entry.resolution && <p>{l("已回应","Answered")} · {entry.resolution.question}</p>}
            <p>{entry.goal}</p><small>{l("已撤销审核","Invalidated reviews")} · {Object.keys(entry.invalidated).length}</small>
          </div>)}
        </details>}
        {running && board.armed && !swarm.archived && enabled && !board.pause && !board.clarification && <SwarmControls key={[board.id,board.revision,updateGoal].join("/")}
          {...{board,swarm,project,refresh,updateGoal}} done={onStarted}/>}
        {board.reason && <p role="status">{board.reason}</p>}
        {board.phase==="blocked" && earlyRevision && !combinedFailure && <p className="zs-meta">
          {l("独立复核","Independent review")} #{earlyRevision.review} → {l("返工","revision")} #{earlyRevision.number} ·{" "}
          {l("没有组合测试失败记录。如需演练组合失败，请在新一轮协作中明确失败条件，或改为验收独立复核发现的问题。",
             "No combined test failed on record. Start a new board to specify the integration failure or accept the earlier discovery as the goal.")}
        </p>}
        {!board.lite && board.mode==="ask" && <p className="zs-meta">{l("只读评审，未执行独立测试。","Read-only review. No independent tests run.")}</p>}
        {(board.design || board.quality) && <div className="zs-line zs-design" data-testid="design-status">
          <b>{l("终稿复核","Final review")} · {board.phase==="reviewed" ? l("通过","Passed")
            : l("尚未通过","Pending approval")}</b>
          <small>{board.profiles?.join(" · ")} {l("修正","Corrections")} {Math.max(0,board.posts.filter(p=>p.stage==="draft" && !p.superseded).length-1)}/2</small>
        </div>}
        <div className="zs-actions">
        {board.phase==="reviewed" && enabled && !swarm.archived && onWorkflow &&
          <WorkflowHandoff key={"handoff-"+board.id} board={board} swarm={swarm} open={onWorkflow}/>}
        {setup && !initialGoal && <details className="zs-new-board">
          <summary>{l("发起新一轮协作","Start a new board")}</summary>{setup}
        </details>}
        </div>
        {(!showDecision || !!updateGoal) && <History key={board.id} board={board} onMember={onMember}/>}
      </>}
      {swarm.boards?.slice(1).map(b=><details key={b.id}><summary>{b.round && "v"+b.round+" · "}{l("历史版本 · 只读","History · Read only")} · {b.goal} · {new Date(b.created).toLocaleString()}</summary>
        {b.acceptance && <small>{l("已验收","Accepted")} · {new Date(b.acceptance.at).toLocaleString()}</small>}
        <p>{b.summary||b.reason}</p><History board={b}/></details>)}
    </div>
  );
}
