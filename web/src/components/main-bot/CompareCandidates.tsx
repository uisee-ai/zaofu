import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, GitCompareArrows, Play, RefreshCw, X } from "lucide-react";
import { mbFetch } from "../../api/mainBotClient";
import { optionsFor, ProviderOptions, useProviders } from "./ProviderOptions";
import type { ReviewLine, TestChoice } from "./reviewModel";
import { teamRequestId, useTeamText, type AgentTeam, type Comparison } from "./useAgentTeam";
import "./CompareCandidates.css";

type Source = {message_id: string; checkout_id: string; checkpoint_id: string; head: string; tree: string; test?: TestChoice};
type Preview = {source: Source; tests: TestChoice[]};
type Delivery = {
  rows: ReviewLine[]; file_count: number; additions: number; deletions: number; truncated: boolean;
  selectable: boolean; stale: boolean; latest: boolean; aligned: boolean; target_tree: string;
  version: string; target_head: string; check: string; check_id?: string;
};
type Candidate = {
  slot: string; backend: string; attempt: string; branch: string; state: string; active?: boolean;
  member: string; checkout_id: string; reason?: string; answer?: string; cost_usd: number | null;
  history: {attempt: string; state: string; reason: string; branch: string}[];
  started?: string; updated?: string; delivery?: Delivery;
};
type Group = {id: string; source: Source; candidates: Candidate[]; winner: string};

function CandidateCard({candidate: c, group, onAction, busy}: {
  candidate: Candidate; group: Group; busy: boolean; onAction: (action: string) => void;
}) {
  const l = useTeamText();
  const d = c.delivery;
  const [context, showContext] = useState(false);
  const winner = group.winner === c.slot;
  const seconds = c.started && c.updated ? Math.max(0, (Date.parse(c.updated) - Date.parse(c.started)) / 1000) : null;
  const status: Record<string, string> = {
    unknown:l("派发待核实","Unconfirmed"), start_failed:l("未启动","Start failed"), completed:l("已回复","Replied"),
    running:l("运行中","Running"), waiting_input:l("待处理","Needs input"), submitted:l("已派发","Submitted"),
    cancelled:l("已停止","Stopped"), failed:l("执行失败","Failed"), passed:l("通过","Passed"),
    uncovered:l("未覆盖","Not checked"), test_changed:l("测试文件已变化","Test changed"), stale:l("回执过期","Stale"),
  };
  return <article className="zt-block" data-selected={winner} data-testid={"candidate-" + c.slot}>
    <div className="zt-row"><strong className="zt-title">{c.slot} · {c.backend === "codex-headless" ? "Codex" : "Antigravity"}</strong>
      <span className="zt-status" data-tone={winner || d ? "done" : c.active ? "live" : "wait"}>
        {winner ? l("已选中","Selected") : status[c.state] || c.state}</span></div>
    <code>{c.branch}</code>
    <small>{seconds !== null ? seconds.toFixed(1) + " s" : "—"} · {c.cost_usd == null ? l("费用未提供","Cost unavailable") : "$" + c.cost_usd}</small>
    {c.reason && <p role="alert">{c.reason}</p>}
    {c.state === "unknown" && <p>{l("请核对助手状态，暂不可重试。","Check subagents before retrying. Automatic retry is blocked.")}</p>}
    {c.history.length > 0 && <details><summary>{l("启动记录","Attempts")} · {c.history.length}</summary>
      {c.history.map(h => <p key={h.attempt}><code>{h.attempt.slice(0,8)}</code> · {status[h.state] || h.state} · {h.reason || h.branch}</p>)}
    </details>}
    {c.state === "start_failed" && !group.winner && <button disabled={busy} onClick={() => onAction("retry")}
      data-testid={"retry-" + c.slot}><RefreshCw size={14}/>{l("仅重试 ","Retry only ") + c.slot}</button>}
    {c.answer && <details><summary>{l("成员回复","Response")}</summary><p>{c.answer}</p></details>}
    {d && <>
      <div className="zt-row"><b>{d.file_count} {l("个文件","files")} · +{d.additions} −{d.deletions}</b>
        <code>{d.target_tree.slice(0,9)}</code></div>
      {(!d.aligned || d.stale || !d.latest) && <strong role="alert">
        {l("起点不一致或已有更新，仅供查阅。","Base mismatch or newer work. Historical evidence only.")}</strong>}
      {d.rows.length > 0 && <div className="zt-code">{d.rows.filter(r => context || r.kind !== "context" && r.kind !== "hunk").map((r,i) =>
        <div key={i} data-line={r.kind}>{r.text}</div>)}</div>}
      {d.rows.length > 0 && <label className="zc-context"><input type="checkbox" checked={context}
        onChange={e => showContext(e.target.checked)}/>{l("显示上下文","Show context")}</label>}
      {d.truncated && <small>{l("仅显示部分改动","Partial diff")}</small>}
      <div className="zt-row"><b title={d.check_id}>{l("同一测试","Common check")} · {status[d.check] || d.check}</b>
        {group.source.test && d.aligned && !d.stale && d.latest && d.check !== "test_changed" &&
          <button disabled={busy} data-testid={"check-" + c.slot} onClick={() => onAction("check")}>
            <Play size={12}/>{l("确认运行","Run check")}</button>}</div>
      {d.check_id && <small>{l("回执","Receipt")} · {d.check_id}</small>}
      {!group.winner && <button className="zt-primary" disabled={busy || !d.selectable} data-testid={"select-" + c.slot}
        onClick={() => onAction("select")}><Check size={14}/>{l("选择 ","Choose ") + c.slot}</button>}
    </>}
    {winner && <button className="zt-primary" disabled={busy} data-testid="compare-continue"
      onClick={() => onAction("continue")}>{l("继续与该成员对话","Continue with member")}</button>}
  </article>;
}

export function CompareCandidates({team, target, continueWith}: {
  team: AgentTeam; target: Comparison; continueWith: (member: string) => void;
}) {
  const l = useTeamText();
  const dialog = useRef<HTMLDialogElement>(null);
  const [busy, lock] = useState(false);
  const [error, warn] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [group, setGroup] = useState<Group>();
  const [revision, refresh] = useState(0);
  const [request] = useState(teamRequestId);
  const {path, project} = team;
  const groupId = "group" in target ? target.group : "";
  const options = optionsFor(useProviders(project, team.parent, !groupId), "team");
  const running = group?.candidates.some(c => c.active || c.state === "submitted");
  const source = group?.source || preview?.source;
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let reading = false;
    const load = async () => {
      if (reading || signal.aborted) return;
      reading = true;
      try {
        if ("group" in target) {
          const data = await mbFetch<Group>(project, path + "?group_id=" + encodeURIComponent(target.group), {signal});
          if (!signal.aborted) setGroup(data);
        } else {
          const data = await mbFetch<Preview>(project, path, {method:"POST", signal, body:{
            action:"compare_preview", message_id:target.message_id, checkout_id:target.checkout_id,
          }});
          if (!signal.aborted) setPreview(data);
        }
      } catch (e) { if (!signal.aborted) warn(String(e)); } finally { reading = false; }
    };
    // Skip the preview POST if React discards this effect before the first read.
    queueMicrotask(load);
    const timer = running ? window.setInterval(load, 3000) : undefined;
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [project, path, target, revision, running]);

  async function perform(fn: () => Promise<void>) {
    if (busy) return;
    warn(""); lock(true);
    try { await fn(); }
    catch (e) { warn(String(e)); }
    finally {
      lock(false);
      if (groupId) refresh(n => n+1);
      void team.refresh();
    }
  }
  async function action(c: Candidate, command: string) {
    if (!group) return;
    if (command === "continue") {
      continueWith(c.member); team.compare(); return;
    }
    if (command === "check" && group.source.test && c.delivery) {
      await mbFetch(project, "/threads/" + encodeURIComponent(c.member) + "/review/checks", {
        method:"POST", body:{...group.source.test, confirmed:true, checkout_id:c.checkout_id,
          tree:c.delivery.target_tree, head:c.delivery.target_head, request_id:teamRequestId()},
      });
    } else {
      await mbFetch(project, path, {method:"POST", body:{
        action:"compare_" + command, group_id:group.id, slot:c.slot, attempt:c.attempt,
        version:c.delivery?.version, request_id:teamRequestId(),
      }});
    }
  }
  return createPortal(<dialog className="zt-walk zc-dialog" data-testid="compare-dialog" ref={dialog}
    onCancel={e => { e.preventDefault(); if (!busy) team.compare(); }} aria-labelledby="zc-title">
    <div className="zt-row"><h2 className="zt-title" id="zc-title"><GitCompareArrows size={21}/>
      {groupId ? l("对比候选","Compare candidates") : l("并行尝试","Try in parallel")}</h2>
      <div className="zt-row">{groupId && <button disabled={busy} onClick={() => refresh(n=>n+1)}><RefreshCw size={13}/>{l("刷新","Refresh")}</button>}
        <button data-testid="compare-close" disabled={busy} onClick={() => team.compare()}><X size={14}/>{l("返回聊天","Back to chat")}</button></div></div>
    {"excerpt" in target && <p className="zt-answer">{target.excerpt.slice(0,210)}</p>}
    {error && <p role="alert">{error}</p>}
    {!source && !error && <p>{l("核对回复与快照…","Checking reply and snapshot…")}</p>}
    {source && <div className="zc-source">
      <span title={source.message_id}>{l("回复","Reply")} · {source.message_id.slice(0,12)}</span>
      <span title={source.checkpoint_id}>{l("检查点","Checkpoint")} · {source.checkpoint_id.slice(0,12)}</span>
      <span title={source.head}>HEAD · {source.head.slice(0,9)}</span>
      <span title={source.tree}>Tree · {source.tree.slice(0,9)}</span>
    </div>}
    {!groupId && error && !preview && <small>{l("请切换到原工作树，或选择另一条已完成的回复。", "Choose the original checkout or another completed reply.")}</small>}
    {!groupId && preview && "message_id" in target && <form className="zt-block" onSubmit={e => {
      e.preventDefault();
      const form = new FormData(e.currentTarget);
      void perform(async () => {
        const result = await mbFetch<{group_id:string}>(project, path, {method:"POST", body:{
          action:"compare_start", message_id:target.message_id, checkout_id:target.checkout_id,
          source:preview.source, A:form.get("A"), B:form.get("B"), message:form.get("message"),
          test:preview.tests.find(t => t.path === form.get("test")) || null, request_id:request,
        }});
        team.compare({group:result.group_id});
      });
    }}>
      <label>{l("共同需求与验收条件","Shared request and acceptance criteria")}
        <textarea name="message" required rows={4} maxLength={4000} data-testid="compare-message"/></label>
      <div className="zt-pair">{["A","B"].map(slot => <label key={slot}>{l("候选 ","Candidate ")+slot}
        <select required name={slot} key={options.map(p=>p.id).join(",")}><ProviderOptions options={options}/></select></label>)}</div>
      <label>{l("共同测试 · 交付后逐项确认运行","Common test · confirm separately after delivery")}
        <select name="test">{preview.tests.map(t=><option key={t.path} value={t.path}>{t.command}</option>)}
          <option value="">{l("不指定测试","No check selected")}</option></select></label>
      <small>{l("基于回复时的文件创建两个独立工作树。后续改动不会带入，写入逐项审批。",
        "Two isolated worktrees use this reply’s files. Later changes are excluded. Approve edits separately.")}</small>
      <button className="zt-primary" disabled={busy || !options.some(p=>!p.reason)} data-testid="compare-start">
        <Play size={14}/>{l("启动两个候选","Start both")}</button>
    </form>}
    {group && <>
      {group.candidates[0]?.delivery?.aligned && group.candidates[1]?.delivery?.aligned
        && group.candidates[0].delivery.target_tree === group.candidates[1].delivery.target_tree &&
        <strong className="zc-equal">{l("A 和 B 的交付文件完全一致","A and B produced identical files")}</strong>}
      <p>{group.source.test ? <code title={group.source.test.blob}>{group.source.test.command} · {group.source.test.blob.slice(0,9)}</code>
        : l("未指定共同测试","No common test selected")}</p>
      <small>{l("在父聊天审批改动。选择后可继续对话，两个工作树都会保留，不会自动合并或验收。",
        "Approve edits in the parent chat. Selection keeps both worktrees without merging or accepting either.")}</small>
      <div className="zc-grid">{group.candidates.map(c => <CandidateCard key={c.slot} candidate={c} group={group}
        busy={busy} onAction={command => void perform(() => action(c,command))}/>)}</div>
    </>}
  </dialog>, document.body);
}
