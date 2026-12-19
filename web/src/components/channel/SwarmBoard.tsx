import { useRef, useState } from "react";
import { MarkdownText } from "../agent-session/MarkdownText";
import { mbFetch } from "../../api/mainBotClient";
import { teamRequestId, useTeamText } from "../main-bot/useAgentTeam";
import type { Swarm } from "./ChannelSwarm";

type Check = {
  path:string; command:string; blob:string; head:string; tree:string; checkout_id:string; request_id:string;
};
type Post = {
  check?: Check;
  evidence?: {status:string; artifact_ref:string; path:string; excerpt:string};
  number: number; ref: number; stage: string; sender: string; target: string; body: string;
  answer?: string; state: string; verdict?: string; version?: string; turn_id?: string;
  head?: string; tree?: string; delivery?: string; mode?: string;
};
export type Board = {
  id: string; phase: string; goal: string; reason: string; summary: string; mode: string;
  names: Record<string,string>; coordinator: string; verifier: string; posts: Post[];
  armed: boolean; created: string;
};

function Posts({board}: {board: Board}) {
  const l = useTeamText();
  const labels: Record<string,string> = {
    plan:l("分工","Plan"), work:l("交付","Work"), peer:l("同伴提问","Peer question"),
    integrate:l("整合","Integrate"), verify:l("复核","Verify"), revise:l("返工","Revise"),
    summary:l("汇总","Summary"), queued:l("待唤醒","Queued"), reserved:l("待投递","Reserved"),
    awaiting_check:l("等待批准测试","Awaiting test approval"),
    cancelled:l("已取消","Cancelled"), detached:l("已脱离看板，查看成员记录","Detached · See member history"),
    running:l("运行中","Running"), answered:l("已回答","Answered"), pass:l("复核通过","Passed"),
  };
  const name = (id:string) => id ? "@"+board.names[id] : l("你","You");
  return <ol className="zs-posts" data-testid="board-posts">{board.posts.map(p=>
    <li key={p.number} data-stage={p.stage} data-state={p.state}>
      <div className="zs-line"><b>#{p.number} {labels[p.stage]} · {name(p.sender)} → {name(p.target)}</b>
        <small>{labels[p.verdict || p.state]}</small></div>
      <details>
        <summary>{p.ref ? l("回复","Reply to")+" #"+p.ref+" · " : ""}{l("任务与依据","Brief and evidence")}</summary>
        <p>{p.body}</p>
        {p.turn_id && <small>{p.turn_id}</small>}
        {p.evidence && <><b>{p.evidence.path} · {p.evidence.status}</b>
          <code>{p.evidence.artifact_ref}</code><pre>{p.evidence.excerpt}</pre></>}
        {p.version && <code>{p.version}</code>}
        {p.delivery && <code>{p.delivery}</code>}
        {p.head && <small>HEAD {p.head} · tree {p.tree}</small>}
      </details>
      {p.answer && p.stage!=="summary" && <MarkdownText content={p.answer}/>}
    </li>)}</ol>;
}

export function SwarmBoard({swarm, project, enabled, refresh}: {
  swarm: Swarm; project: string; enabled: boolean; refresh: ()=>Promise<void>;
}) {
  const l = useTeamText();
  const reviewers = swarm.members.filter(m=>m.role==="review");
  const [coordinator, lead] = useState(reviewers.find(m=>/^pm$/i.test(m.name))?.id || reviewers[0]?.id || "");
  const [verifier, verify] = useState(reviewers.find(m=>/^qa$/i.test(m.name))?.id || reviewers.at(-1)?.id || "");
  const [goal, edit] = useState("");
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
  const check = async (member:string, review:Check) => {
    pending(true); fail("");
    try {
      await mbFetch(project, "/threads/"+encodeURIComponent(member)+"/review/checks", {
        method:"POST", body:{...review,confirmed:true},
      });
    } catch(e) { fail(String(e)); }
    finally { await refresh(); pending(false); }
  };
  const submit = async (op: "start"|"resume"|"stop")=>{
    const scope = {action:"swarm_board_"+op, swarm:swarm.id, channel:swarm.channel, topic:swarm.topic};
    const body = op === "start" ? {...scope, goal:goal.trim(), coordinator, verifier, confirmed:true,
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
      if(op==="start"){ edit(""); execute(false); }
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
        <p className="zs-meta">{l("目标和看板回复在团队内共享，私聊保留。后台最多 1 小时，每位作者最多返工 2 次。",
          "The team shares this goal and board replies. Private chats stay separate. Up to one hour and two revisions per author.")}</p>
        {!ready && <p>{l("请先完成成员当前轮次。","Finish current turns first.")}</p>}
        <button type="submit" className="zs-send" data-testid="board-start"
          disabled={!enabled||busy||!ready||!goal.trim()||coordinator===verifier}>
          {write ? l("确认执行协作","Confirm execution") : l("启动只读协作","Start read-only board")}</button>
      </form> : <p>{l("需 3 至 8 位成员，其中至少两位只读成员分别协调和复核。",
        "Select 3–8 members including two reviewers for coordination and verification.")}</p>);
  return (
    <div className="zs-scroll zs-board" data-testid="swarm-board">
      {board && setup ? <details className="zs-new-board">
        <summary>{l("发起新一轮协作","Start a new board")}</summary>
        {setup}
      </details> : setup}
      {error && <p role="alert">{error}</p>}
      {board && <>

        <div className="zs-line">
          <b data-testid="board-phase" data-phase={board.phase}>{running ? (board.armed ? l("协作中","Active") : l("等待重新授权","Awaiting authorization"))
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
        {board.reason && <p role="status">{board.reason}</p>}
        {board.mode==="ask" && <p className="zs-meta">{l("只读评审，未执行独立测试。","Read-only review. No independent tests run.")}</p>}
        {running && board.posts.map(p=>p.state==="awaiting_check" && p.check &&
          <section key={p.number} className="zs-check">
            <b>@{board.names[p.sender]} · {l("在成员工作树运行测试","Run in the member checkout")}</b>
            <code>{p.check.command}</code>
            <small>HEAD {p.check.head} · tree {p.check.tree} · blob {p.check.blob}</small>
            <p>{l("将在主机执行此版本的项目代码。请先检查工作树和测试文件。",
              "Runs this version of project code on the host. Inspect the checkout and test file first.")}</p>
            <button type="button" className="zs-send" data-testid="board-confirm-test"
              disabled={busy||!enabled||!board.armed} onClick={()=>void check(p.sender,p.check!)}>
              {l("确认运行此版本的测试","Run test on this version")}
            </button>
          </section>)}
        {board.summary && <section className="zs-summary" data-testid="board-summary"><MarkdownText content={board.summary}/></section>}
        <Posts board={board}/>
      </>}
      {swarm.boards?.slice(1).map(b=><details key={b.id}><summary>{b.goal} · {new Date(b.created).toLocaleString()}</summary>
        <p>{b.summary||b.reason}</p><Posts board={b}/></details>)}
    </div>
  );
}
