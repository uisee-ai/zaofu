import { useCallback, useEffect, useRef, useState } from "react";
import { Download, MonitorCheck, X, Image as ImageIcon, Play, CheckCircle2, XCircle, ArrowUpRight } from "lucide-react";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import { type AgentTeam, teamRequestId, useTeamText } from "./useAgentTeam";
import { GoalList, RepairBrief } from "./RepairGoal";
import "./BoardChecks.css";

type Binding = {
  backend: string; node: string; head: string; tree: string; scenario: string; checkout_id: string;
  policy: {journey?:Journey; runtime: string; container_engine: string; recording: string; timeout_seconds: number};
};
type Step = {
  op: string; items: number; ok: boolean; owner: string; status: string; elapsed_ms: number;
  ticket_status?: string; ticket_id_hash?: string;
  png: string; video?: string; mediaError?: boolean; dataHash: string;
};
type Run = {
  id: string; created: string; status: string; backend: string; binding: Binding;
  progress?: {mode: string; completed: number};
  reason?: string; stale?: boolean; digest?: string; calls?: unknown[];
  attempts?: {mode: string; status: string; reason?: string; engine: string; chrome?: string;
    version?: string; duration_ms: number; steps?: Step[]}[];
};
type Feed = {policy?:Binding["policy"]; enabled: boolean; runs?: Run[]};
const journey = "static.journey.v1";
type Journey = {entry:string;assets:string[];steps:{action:string;selector?:string;value?:string}[]};
const persist = "issue-board.persist.v1";
const reset = "issue-board.reset.v1";
const states: Record<string, string> = {
  running: "验证中", stopping: "停止中", passed: "通过", blocked: "阻塞", failed: "断言失败", fallback: "备用验证通过",
  stale: "已过期", cancelled: "已停止", unverified: "证据未核验", interrupted: "已中断",
};
const active = (r: Run) => ["running", "stopping"].includes(r.status);
const provider = (name: string) => name === "codex-headless" ? "Codex" : "Antigravity CLI";

function Evidence({run, close, download, team, trees}: {team: AgentTeam; trees:ChatWorktree[]; run: Run; close: () => void; download: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const l = useTeamText();
  useEffect(() => { dialog.current?.showModal(); }, []);
  const spec = run.binding.policy.journey;
  const persistence = run.binding.scenario === persist;
  const labels: Record<string, string> = {create:l("创建工单","Create"), refresh:l("首次刷新","First reload"),
    edit:l("修改状态","Edit status"), seed: l("创建工单","Create"), filter: l("组合筛选","Filter"),
    clear: l("清除筛选","Clear"), reload: l("刷新","Reload")};
  const [index, setIndex] = useState(()=>{
    if (run.status==="fallback") {
      return Math.max(0, run.attempts?.findIndex(a=>a.mode==="fallback" && a.status==="passed") ?? -1);
    }
    if (run.status!=="failed") return 0;
    return Math.max(0,run.attempts?.findIndex(a=>a.status==="failed") ?? -1);
  });
  const [op, select] = useState("");
  const [recording,play] = useState(false);
  const attempt = run.attempts?.[index];
  const steps = attempt?.steps || [];
  const step = steps.find(s=>s.op===op) || steps.find(s=>!s.ok) || steps.at(-1);
  const last = steps.at(-1);
  const tree=trees.find(t=>t.id===run.binding.checkout_id);
  const reviewed = team.goals.some(g=>g.source===run.id || g.history?.some(h=>h.source===run.id));
  const title = spec?.entry || (persistence ? l("工单创建与编辑","Create and edit") : l("工单筛选与清除","Issue board reset"));
  const canRepair=!spec && run.status==="failed" && run.digest && !run.stale && !reviewed;
  const label=(s:Step,i:number)=>{
    const instruction=spec?.steps[i];
    if (!instruction) return labels[s.op] || s.op;
    const actions:Record<string,string>={fill:l("填写","Fill"),click:l("点击","Click"),expect:l("核对","Expect"),reload:labels.reload};
    const {action,selector,value}=instruction;
    return [actions[action] || action,action==="expect" ? value : selector].filter(Boolean).join(" ");
  };
  return <dialog className="zt-walk zb-proof" ref={dialog} onClose={close} aria-label={l("浏览器验证回执","Browser receipt")}>
    <header className="zb-top">
      <div><small>{l("浏览器验证","Browser check")}　/　{provider(run.backend)}</small>
        <h2>{title} <span className="zt-status" data-tone={run.status==="passed"?"done":run.status==="failed"?"error":run.status==="fallback"?"wait":""}>
          {l(states[run.status]||run.status,run.status)}</span></h2></div>
      {run.digest && <button data-testid="browser-html" onClick={download}><Download size={15}/>HTML</button>}
      <button onClick={close} aria-label={l("关闭","Close")}><X size={16}/></button>
    </header>
    <small>{tree?.branch || tree?.name || run.binding.checkout_id} · {run.binding.head.slice(0,8)} · {run.calls?.length ?? 0} MCP</small>
    {run.stale && <p className="zb-alert" role="alert">{l("工作树或策略已变化，仅供查阅。","Checkout or policy changed. Historical evidence only.")}</p>}
    {run.status==="fallback" && <div className="zb-fallback" role="status">
      <strong>{l("备用浏览器已完成验证","Fallback check passed")}</strong>
      <span>{l("主浏览器未启动，模型没有执行操作。可查看备用结果和独立回放。",
        "The primary browser could not start. No model actions ran. Review the fallback and independent replay below.")}</span>
    </div>}
    <div className="zb-tabs">{run.attempts?.map((a,i)=>
      <button key={a.mode} aria-pressed={index===i} onClick={()=>{setIndex(i);select("");play(false);}}>
        {a.mode==="model" ? l("模型操作","Model") : a.mode==="fallback" ? l("备用接替","Fallback") : l("独立重放","Replay")}
        {" · "}{a.engine} · {l(states[a.status] || a.status, a.status)}
      </button>)}</div>
    {run.reason && !steps.some(s=>!s.ok) && <p role="alert">{run.reason}</p>}
    <div className="zb-layout">
      <section className="zb-frame">
        {step && <>
          <div className="zt-row"><strong data-testid="browser-current-step">
            {label(step,steps.indexOf(step))} · {step.ok ? l("通过","Passed") : l("断言失败","Failed")}
          </strong>
          {last?.video && <button className="zb-play" aria-pressed={recording} onClick={()=>play(!recording)}>
            {recording ? <><ImageIcon size={14}/>{l("截图","Screenshot")}</> : <><Play size={14}/>{l("查看录屏","Recording")}</>}</button>}</div>
          {recording && last?.video ? <video controls autoPlay muted playsInline src={"data:video/webm;base64,"+last.video}/>
            : <img src={"data:image/png;base64,"+step.png} alt={label(step,steps.indexOf(step))}/>}
          <div className="zt-row"><strong>{spec ? Object.values(spec.steps[steps.indexOf(step)]||{}).join(" · ")
            : persistence ? <>{l("工单状态","Ticket status")} · {step.ticket_status || "—"} · {step.ticket_id_hash?.slice(0,10)}</>
            : <>{step.owner || l("全部负责人","All owners")} · {step.status || l("全部状态","All statuses")}</>}</strong>
            <small title={step.dataHash}>{step.elapsed_ms} ms · SHA-256 {step.dataHash.slice(0,10)}</small></div>
        </>}
        {last?.mediaError && <small>{l("录屏不可用","Recording unavailable")}</small>}
        {!step && <p className="zb-empty">{attempt?.reason || l("暂无步骤截图","No step captured")}</p>}
      </section>
      <aside>
        <div className="zt-row"><strong>{l("验证步骤","Steps")}</strong>
          <small>{steps.length ? <>{steps.filter(s=>s.ok).length} / 4 {l("通过","passed")}</>
            : l("未执行","No steps run")}</small></div>
        <div className="zb-tabs zb-steps">{steps.map((s,i)=>
          <button data-testid="browser-step" data-ok={s.ok} key={s.op} aria-pressed={step===s}
            onClick={()=>{select(s.op);play(false);}}>
            <span>{i+1}</span><b>{label(s,i)}</b>
            {!spec && <small>{s.items} {l("条","items")}</small>}
            {s.ok ? <CheckCircle2 size={16} aria-label={l("通过","Passed")}/> : <XCircle size={16} aria-label={l("失败","Failed")}/>}
          </button>)}</div>
        {steps.some(s=>!s.ok) && <p className="zb-alert">{spec ? l("页面与预期不符，请核对步骤和截图。","Review the step against the captured page.") :
          persistence ? l("刷新前后的工单内容或状态不符合预期。","The ticket or persisted state did not match.") :
          l("核对两个筛选条件和工单数量，预期为 2 → 1 → 2 → 2。","Check both filters and the expected counts 2 → 1 → 2 → 2.")}</p>}
        {attempt && <small>{attempt.version && attempt.version+" · "}{(attempt.duration_ms/1000).toFixed(1)} s</small>}
      </aside>
    </div>
    {canRepair && <RepairBrief persistence={persistence} team={team} tree={tree}
      source={run.id} digest={run.digest!} provider={provider(run.backend)} close={()=>{close();team.visit("browser");}}/>}
    <details className="zb-meta"><summary>{l("环境与回执摘要","Runtime and digests")}</summary>
      <small>{run.binding.node} · {attempt?.chrome} · HEAD {run.binding.head} · tree {run.binding.tree}</small>
      <small>{attempt?.reason || run.reason}</small><code>{run.digest}</code></details>
  </dialog>;
}

import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";

export function BoardChecks({team, trees, checkout, providers, visible, recent}: {visible:boolean; recent:boolean; providers?: Backend[]; team: AgentTeam; trees: ChatWorktree[]; checkout?: string}) {
  const l = useTeamText();
  const [feed, show] = useState<Feed>();
  const options = optionsFor(providers, "browser");
  const [chosen, setBackend] = useState("");
  const backend = chosen || options.find(p => !p.reason)?.id || "";
  const [scenario, setScenario] = useState(reset);
  const [tree, setTree] = useState<string>();
  const [preview, setPreview] = useState<{binding: Binding; key: string}>();
  const [proof, open] = useState<Run>();
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const id = tree ?? checkout ?? trees[0]?.id ?? "";
  const current = trees.find(t => t.id === id);
  const path = "/threads/" + encodeURIComponent(team.parent) + "/browser";
  const post = useCallback(<T,>(body: Record<string, unknown>) =>
    mbFetch<T>(team.project, path, {method: "POST", body}), [path, team.project]);
  const running = feed?.runs?.some(active);
  const goalRuns = team.goals.map(g => g.id + g.phase).join();
  const seq = useRef(0);
  const refresh = useCallback(async () => {
    const generation = ++seq.current;
    try {
      const data = await post<Feed>({action: "list"});
      if (generation === seq.current) show(data);
    } catch (e) {
      if (generation === seq.current) warn(String(e));
    }
  }, [post]);
  useEffect(() => {
    void refresh();
    if (running) {
      const timer = setInterval(refresh, 2000);
      return () => clearInterval(timer);
    }
  }, [refresh, running, goalRuns]);
  async function act(action: string, run?: Run) {
    lock(true); warn("");
    try {
      if (action === "read") open(await post<Run>({action, id: run?.id}));
      else if (action === "report") {
        const {html} = await post<{html: string}>({action, id: run?.id});
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([html], {type:"text/html;charset=utf-8"}));
        link.download = "board-" + run?.id.slice(0,12) + ".html";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 5000);
      } else if (action === "preview") {
        const binding = await post<Binding>({action, backend, checkout_id: id, scenario});
        setPreview({binding, key: teamRequestId()});
      } else {
        await post(action === "stop" ? {action, id: run?.id} : {action, backend, checkout_id: id,
          scenario, binding: preview?.binding, request_id: preview?.key, confirmed: true});
        setPreview(undefined);
        await refresh();
      }
    } catch (e) { warn(String(e)); } finally { lock(false); }
  }
  if (!feed?.enabled) return visible ? <p role={error ? "alert" : "status"}>{error || (feed ?
    l("项目未启用浏览器验证。","Browser checks disabled.") : l("正在加载验证记录…","Loading checks…"))}</p> : null;
  const b = preview?.binding;
  const recordings: Record<string, string> = {always:"全程", on_failure:"仅失败时保留", off:"关闭"};
  return <>
    <section className="zb-controls zt-form" hidden={!visible} data-testid="browser-checks">
    <div className="zt-row"><strong className="zt-title"><MonitorCheck size={16}/>{l("浏览器验证","Browser check")}</strong>
      <small>{scenario === journey ? feed?.policy?.journey?.entry : scenario === persist ? l("工单创建与编辑","Create and edit") : l("工单筛选与清除","Issue board reset")}</small></div>
    <GoalList team={team}/>
    {!running && !preview && <>
      <label>{l("验证场景","Scenario")}<select data-testid="browser-scenario" disabled={busy} value={scenario} onChange={e => setScenario(e.target.value)}>
        {feed?.policy?.journey && <option value={journey}>{l("本地场景","Local journey")} · {feed.policy.journey.entry}</option>}
        <option value={reset}>{l("工单筛选与清除","Issue board reset")}</option>
        <option value={persist}>{l("创建、编辑与刷新","Create, edit and reload")}</option>
      </select></label>
      <div className="zb-inputs">
        <label>{l("工具","Provider")}<select data-testid="browser-backend" disabled={busy} value={backend} onChange={e => setBackend(e.target.value)}>
          <ProviderOptions options={options}/>
        </select></label>
        <label>{l("工作树","Worktree")}<select data-testid="browser-tree" disabled={busy} value={id} onChange={e => setTree(e.target.value)}>
          {trees.map(t => <option key={t.id} value={t.id}>{t.branch || t.name} · {t.head.slice(0,7)}</option>)}
        </select></label>
      </div>
      <button className="zt-primary" data-testid="browser-preview" disabled={busy || !current || !backend} onClick={() => act("preview")}>{l("核对验证范围","Review scope")}</button>
    </>}
    {b && !running && <>
      <strong>{provider(backend)} · {current?.branch || current?.name} · {b.head.slice(0,8)}</strong>
      <small>{b.node} · tree {b.tree.slice(0,8)} · {b.policy.timeout_seconds} s</small>
      <small>agent-browser ({b.policy.runtime}) → Playwright ({b.policy.container_engine})</small>
      {b.policy.journey ? <div>
        <strong>{b.policy.journey.entry}</strong><small>{b.policy.journey.assets.join(" · ")}</small>
        <ol>{b.policy.journey.steps.map((step,i)=><li key={i}>{[step.action,step.selector,step.value].filter(Boolean).join(" · ")}</li>)}</ol>
        <small>{l("隔离容器，仅合成数据。只验证，不派修复。","Isolated container. Synthetic data and checks only.")}</small>
      </div> : <span>{b.scenario === persist ? l("仅加载三个本地文件。创建一张工单，刷新后标为已完成，再次刷新。核对编号、内容和状态。","Three local files. Create one ticket, reload, mark it done and reload again. Verify identity, content and status.") : l("仅加载三个本地文件。创建林和王的测试工单，筛选、清除并刷新，核对 2 → 1 → 2 → 2。","Three local files. Create two test issues, filter, clear and reload. Expect 2 → 1 → 2 → 2.")}</span>}
      <small>{l("逐步截图 · 录屏","Screenshots · recording")} {l(recordings[b.policy.recording], b.policy.recording)} · {l("启动失败可自动接替一次","One fallback on startup failure")}</small>
      <div className="zt-row">
        <button disabled={busy} onClick={() => setPreview(undefined)}>{l("取消","Cancel")}</button>
        <button data-testid="browser-start" disabled={busy || !current || b.checkout_id !== id || (b.scenario ?? reset) !== scenario || b.backend !== backend} className="zt-primary"
          onClick={() => act("start")}>{l("确认并运行","Confirm and run")}</button>
      </div>
    </>}
    {error && <div role="alert">{error}</div>}
    </section>
    {(visible || recent) && !!feed.runs?.length && <section className="zb-list">
      <div className="zt-row"><strong>{visible ? l("验证记录","History") : l("最近验证","Last check")}</strong>
        {!visible && <button className="zt-quiet" onClick={()=>team.visit("browser")}>{l("全部","All")} <ArrowUpRight size={14}/></button>}
      </div>
      {!visible && error && <div role="alert">{error}</div>}
      {(visible ? feed.runs : feed.runs.slice(0,1)).map(run=>
        <div className="zb-run" key={run.id} data-run={run.status}>
          <div className="zt-row"><b>{run.binding.scenario===journey ? run.binding.policy.journey?.entry :
            run.binding.scenario===persist ? l("创建与编辑","Create and edit") : l("筛选与清除","Filter and reset")}</b>
            <span className="zt-status" data-tone={run.status==="passed"?"done":run.status==="failed"?"error":active(run)?"live":""}>
              {l(states[run.status] || run.status,run.status)}
            </span></div>
          {run.progress && active(run) && <div>
            <small>{run.progress.mode==="model"?"agent-browser":"Playwright"} · {run.progress.completed}/4</small>
            <progress max={4} value={run.progress.completed}/></div>}
          <div className="zt-row">
            <small>{provider(run.backend)} · {trees.find(t=>t.id===run.binding.checkout_id)?.branch || run.binding.tree.slice(0,7)}
              <br/>{new Date(run.created).toLocaleString()} · {run.binding.tree.slice(0,7)}</small>
            {active(run) ? <button disabled={busy || run.status==="stopping"} onClick={()=>act("stop",run)}>{l("停止","Stop")}</button>
              : <button disabled={busy} data-testid="browser-read" onClick={()=>act("read",run)}>{l("查看回执","Evidence")}</button>}
          </div>
        </div>)}
    </section>}
    {proof && <Evidence run={proof} team={team} trees={trees} close={()=>open(undefined)} download={()=>act("report",proof)}/>}
  </>;
}
