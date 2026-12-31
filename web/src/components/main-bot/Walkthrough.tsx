import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowLeft, Check, FileCode2, Play, RotateCcw, X } from "lucide-react";
import { replyText, Outcome } from "./TeamIdentity";
import { mbFetch } from "../../api/mainBotClient";
import type { ReviewView, TestChoice } from "./reviewModel";
import { latest, teamRequestId, useTeamText, type AgentTeam, type Member } from "./useAgentTeam";

type Version = ReviewView & {
  version: string; target_head: string; latest: boolean; can_review: boolean; can_accept: boolean;
  drift?: {paths:string[]; total:number; head_changed:boolean};
  delivery?: {phase:string; verified:boolean; digest?:string};
  preview?: {before: string; after: string}; truncated?: boolean;
};

function Compare({view, diff}: {view: Version; diff: boolean}) {
  const l = useTeamText();
  const [after, change] = useState(true);
  const rows = view.rows.filter(r => diff || r.kind !== (after ? "del" : "add"));
  const html = after ? view.preview?.after : view.preview?.before;
  return <>
    <div className="zt-row"><strong>{diff ? l("本轮改动", "Turn diff") : html ? l("静态页面", "Static preview") : l("变更片段", "Changed sections")}</strong>
      {diff ? <code>{view.files.length} files · +{view.additions} −{view.deletions}</code> :
        <div className="zt-tabs"><button onClick={() => change(false)} aria-pressed={!after}>{l("之前","Before")}</button>
          <button onClick={() => change(true)} aria-pressed={after}>{l("之后","After")}</button></div>}
    </div>
    {!diff && html ? <>
      <iframe sandbox="" title={l("静态效果对比","Static comparison")} srcDoc={html}/>
      <small>{l("仅预览此版本的静态结构，不执行脚本。","Static structure for this version. Scripts are disabled.")}</small>
    </> : <div className="zt-code">
      {rows.map((row, i) => <div key={i} data-line={row.kind}>
        {row.kind === "header" && <FileCode2 size={14}/>}
        {diff || row.kind === "header" || row.kind === "hunk" ? row.text : row.text.slice(1)}
      </div>)}
      {!rows.length && <p>{l("该回合没有文本改动。","No text changes in this turn.")}</p>}
    </div>}
    {view.truncated && <small>{l("改动较大，部分内容已截断。","Large diff. Some content was truncated.")}</small>}
  </>;
}

export function Walkthrough({ team, member, initial, close }: {
  team: AgentTeam; member: Member; initial: string; close: () => void;
}) {
  const l = useTeamText();
  const dialog = useRef<HTMLDialogElement>(null);
  const [id, select] = useState(initial);
  const [area, changeArea] = useState("comparison");
  const [drafts, setDrafts] = useState<Record<string,string>>({});
  const [loaded, setLoaded] = useState<{id: string; view: Version}>();
  const [error, setError] = useState("");
  const [seq, update] = useState(0);
  const [notes, setNotes] = useState<Record<string,string>>({});
  const lesson=notes[id] || "";
  const write=(value:string)=>setNotes(prev=>({...prev,[id]:value}));
  const [saved, mark] = useState("");
  const phase = team.goals.find(g => g.turn === id)?.phase;
  const [testing, setTesting] = useState(false);
  const versions = member.turns.filter(t => t.state === "completed");
  const turn = versions.find(t => t.turn_id === id);
  const last = latest(member);
  const suggestion = [...team.members].reverse().find(m=>m.turns[0].purpose==="lesson" && m.turns[0].previous===id)?.turns[0];
  const number = versions.findIndex(t => t.turn_id === id) + 1;
  const view = loaded?.id === id ? loaded.view : undefined;
  const canReview = !turn?.area?.startsWith("board:") && turn && !turn.acceptance && last.turn_id === id && view?.can_review && !testing && !team.busy;
  const key = id + area;
  const message = drafts[key] || "";
  const areas = {comparison:l("效果对比","Compare"), diff:l("代码改动","Code changes"), evidence:l("验证证据","Evidence")};
  const feedback = member.turns.find(t => t.previous === id && t.action === "revise");
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    const c = new AbortController();
    setError("");
    setLoaded(undefined);
    mbFetch<Version>(team.project, team.path + "?turn_id=" + encodeURIComponent(id), {signal: c.signal})
      .then(v => { if (!c.signal.aborted) setLoaded({id, view: v}); })
      .catch(e => { if (!c.signal.aborted) setError(String(e)); });
    return () => c.abort();
  }, [team.path, team.project, id, seq, phase, last.turn_id, turn?.acceptance?.id]);

  async function verify(test: TestChoice) {
    if (!view || testing) return;
    setTesting(true);
    setError("");
    try {
      await mbFetch(team.project, "/threads/" + encodeURIComponent(member.id) + "/review/checks", {
        method: "POST", body: {checkout_id: member.checkout_id, tree: view.target_tree, head: view.target_head,
          ...test, confirmed: true, request_id: teamRequestId()},
      });
      update(v => v + 1);
    } catch (e) { setError(String(e)); } finally { setTesting(false); }
  }
  const decide = async (action: "revise" | "accept") => {
    if (!canReview || !view) return;
    const ok = await team.act({action, member:member.id, previous:id, version:view.version,
      ...(action === "revise" ? {area, message} : {})});
    if (!ok) { update(v => v + 1); return; }
    if (action === "revise") close();
    else update(v => v + 1);
  };
  return createPortal(<dialog className="zt-walk zt-delivery" ref={dialog} onCancel={close} aria-label="Walkthrough" data-testid="walkthrough">
    <div className="zt-row">
      <button onClick={close}><ArrowLeft size={14}/>{l("父聊天","Parent chat")}</button>
      <strong>{l("交付验收","Delivery review")} · v{number}</strong>
      <div className="zt-tabs">{versions.map((t, i) => <button aria-pressed={t.turn_id === id} key={t.turn_id}
        onClick={() => select(t.turn_id)}>v{i+1}</button>)}</div>
      <button onClick={close} aria-label={l("关闭","Close")}><X size={16}/></button>
    </div>
    <div className="zt-row zt-heading">
      <h2>{member.name} · {l("交付预览","Delivery review")}</h2>
      <span className="zt-status" data-tone={turn?.acceptance ? "done" : "wait"}>
        {last.turn_id !== id ? l("历史版本 · 只读","History · Read only") : turn?.acceptance ? l("已验收","Accepted") :
          turn?.area?.startsWith("board:") ? l("协作记录 · 只读","Board evidence · Read only") :
          view?.stale ? l("工作树已变化","Worktree changed") : view?.can_accept ? l("等待验收","Awaiting review") : l("查看记录","View record")}
      </span>
    </div>
    {turn?.interactions.some(i=>i.kind==="tool_approval") && <div className="zt-decision">
      <strong>{l("执行回执","Execution receipt")}</strong><Outcome turn={turn}/>
    </div>}
    <p className="zt-reply">{turn?.answer ? replyText(turn,l) : turn?.message}</p>
    {number>1 && <details key={id} className="zt-previous"><summary>{l("对比上一版","Compare previous")} · v{number-1}</summary>
      <p>{replyText(versions[number-2],l)}</p></details>}
    {(error || team.error) && <div role="alert">{error || team.error}</div>}
    {view && <div className="zt-doc">
      <section>
        <div className="zt-tabs">{Object.entries(areas).map(([id, label]) =>
          <button aria-pressed={area === id} key={id} onClick={() => changeArea(id)}>{label}</button>)}</div>
        {area !== "evidence" ? <Compare key={id} view={view} diff={area === "diff"}/> : <>
          <h3>{l("验证清单", "Verification")}</h3>
          {!view.delivery && !view.checks.length && <p>{l("该版本暂无独立测试回执。","No independent checks on this version.")}</p>}
          {view.checks.map(c => <details key={c.id}><summary>{c.status} · {c.path}</summary>
            <pre>{c.command}{"\n"}{c.summary}</pre><small>{c.digest}</small></details>)}
          {canReview && view.tests.map(test => <div className="zt-row zt-check" key={test.path}>
            <code>{test.command}</code>
            <button onClick={() => void verify(test)}><Play size={13}/>{l("确认运行","Run check")}</button>
          </div>)}
          {testing && <p>{l("正在验证…","Testing…")}</p>}
          <h3>{l("审批与执行回执","Approvals and execution")}</h3>
          {turn?.interactions.map(i => <details key={i.interaction_id + i.revision}>
            <summary>{String(i.request.tool || i.kind)} · {String(i.response?.decision || i.status)}</summary>
            <pre>{JSON.stringify(i.request.input || i.request, null, 2)}</pre>
            <small>{i.interaction_id} · {i.request_digest}</small>
          </details>)}
          <small>{turn?.state} · {id}</small>
        </>}
      </section>
      <aside className="zt-block">
        <div className="zt-row"><strong>{l("交付信息","Delivery")}</strong><b>v{number}</b></div>
        <small>{l("项目 / 工作树","Project / worktree")}</small>
        <code>{team.project} · {member.branch}</code>
        <small>{l("提交 / 文件树","HEAD / tree")}</small>
        <code title={view.version}>{view.target_head.slice(0,9)} · {view.target_tree.slice(0,9)}</code>
        <details><summary>{l("任务原文","Assignment")}</summary><p>{turn?.message}</p></details>
        {view.delivery && <div className="zt-replay" data-verified={!!view.delivery.verified && !view.stale} data-testid="walk-replay" title={view.delivery.digest}>
          {view.delivery.verified && !view.stale ? <>
            <strong>{l("独立回归已通过","Independent replay passed")}</strong>
            <small>Playwright · {view.delivery.digest?.slice(0,19)}</small>
          </> : <strong>{view.stale ? l("当前工作树不能沿用历史回归","Replay does not cover the current worktree")
            : l("尚无当前版本的有效回归证据","No valid replay for this version")}</strong>}
        </div>}
        {(view.stale || (view.delivery && !view.delivery.verified)) && <div className="zt-drift" data-testid="walk-drift">
          {view.drift?.head_changed && <small>{l("HEAD 已变化","HEAD changed")}</small>}
          {!!view.drift?.total && <details open>
            <summary>{l("偏离交付版本的文件","Files changed since delivery")} · {view.drift.total}</summary>
            {view.drift.paths.map((path,i) => <div key={i}><code>{path}</code></div>)}
            {view.drift.total > view.drift.paths.length && <small>{l("仅显示前 12 项","First 12 shown")}</small>}
          </details>}
          {view.stale && <small>{l("恢复原版本后重新核对。若保留新改动，请为新版本单独验证。","Restore the reviewed version and recheck, or verify new changes separately.")}</small>}
          <button data-testid="walk-recheck" onClick={() => update(v => v + 1)}>
            <RotateCcw size={14}/>{l("重新核对当前版本","Recheck current version")}
          </button>
        </div>}
        {feedback && <p className="zt-answer">{feedback.area} · {feedback.message}</p>}
        {turn?.acceptance && <details><summary>{l("验收回执","Acceptance")} · {new Date(turn.acceptance.at).toLocaleDateString()}</summary>
          <small>{turn.acceptance.at}<br/>{turn.acceptance.id}</small></details>}
        {turn?.acceptance && view.latest && <details className="zt-learn">
          <summary data-testid="learn-open">{l("提炼为项目记忆","Remember a project lesson")}</summary>
          <div className="zt-row">
            <button data-testid="learn-extract" disabled={team.busy || view.stale || suggestion?.active} onClick={()=>void team.act({
              action:"lesson",member:member.id,previous:id,acceptance:turn.acceptance?.id,head:view.target_head,
            })}>{suggestion?.active ? l("提炼中…","Extracting…") : l("让 Agent 提炼","Suggest a lesson")}</button>
            {suggestion && !suggestion.active && <small>{suggestion.state==="completed" ? l("待确认","For review") : l("未生成","Unavailable")}</small>}
          </div>
          {suggestion?.state==="completed" && <blockquote>{suggestion.answer}
            <button data-testid="learn-adopt" onClick={()=>write(suggestion.answer.replace(/\s+/g," ").trim().slice(0,400))}>
              {l("采用并编辑","Use and edit")}</button></blockquote>}
          <label>{l("只保存你确认的经验，可在记忆中撤销。","Save only a reviewed lesson. Undo in Memory.")}
            <textarea data-testid="learn-note" rows={4} value={lesson} maxLength={400} onChange={e=>{mark("");write(e.target.value);}}/>
            <small>{lesson.length} / 400</small></label>
          <button className="zt-primary" data-testid="learn-save" disabled={!lesson.trim() || team.busy} onClick={async()=>{
            if (await team.act({action:"learn", member:member.id, acceptance:turn.acceptance?.id,
              version:view.version, confirmed:true, note:lesson})) {write(""); mark(id);}
          }}>{l("确认保存","Save memory")}</button>
          {saved===id && <small className="zt-saved" role="status">{l("已保存","Saved")}</small>}
        </details>}
        {canReview && <>
          {!view.delivery && <><label>{l("反馈给","Feedback for")} @{member.name} · {areas[area as keyof typeof areas]}
            <textarea rows={3} maxLength={4000} value={message} onChange={e=>setDrafts({...drafts,[key]:e.target.value})}/>
          </label>
          <button disabled={!message.trim()} onClick={() => void decide("revise")}><RotateCcw size={14}/>{l("要求修改","Request changes")}</button></>}
          {view.can_accept && !view.stale && (!view.delivery || view.delivery.verified) && <button className="zt-primary" data-testid="walk-accept" onClick={() => void decide("accept")}>
            <Check size={14}/>{l("验收","Accept")} v{number}</button>}
          <small>{l("验收仅记录当前版本，不合并或发布。","Records this version only. No merge or release.")}</small>
        </>}
        {last.turn_id !== id && last.state === "completed" &&
          <button onClick={() => select(last.turn_id)}>{l("查看新版","View latest")}</button>}
      </aside>
    </div>}
  </dialog>, document.body);
}
