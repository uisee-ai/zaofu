import { useUiPreferences } from "../../app/UiPreferences";
import { useEffect, useRef, useState } from "react";
import { Clock3, History, MessageSquarePlus, MonitorCheck, Reply, RotateCcw, ShieldCheck, UserRoundPlus } from "lucide-react";
import { mbFetch, type ChatWorktree } from "../../api/mainBotClient";
import { latest, teamRequestId, useTeamText, type AgentTeam } from "./useAgentTeam";
import { optionsFor, ProviderOptions, useProviders } from "./ProviderOptions";
import { useDeliveries, type Delivery } from "./useThreadDelivery";
import type { Retry } from "./mainBotRecovery";

type Card = {item: Delivery; projectId: string; onDraft: (text: string, marker: string) => void};

export function Intervention({item, projectId, onDraft}: Card) {
  const l = useTeamText();
  const { refresh, error: stale } = useDeliveries()!;
  const retry = item.retry;
  const [reason, explain] = useState("");
  const [notice, show] = useState("");
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const active = useRef<AbortController>();
  useEffect(() => () => active.current?.abort(), []);
  if (stale || item.status !== "blocked") return null;
  const marker = "[" + l("补充说明", "Clarification") + " · " + item.run_id + " · " + item.operation_id + "]";
  const submit = async () => {
    if (busy || active.current || notice || !reason.trim() || retry?.status !== "preview"
      || item.run_id !== retry.run_id || item.operation_id !== retry.operation_id) return;
    const controller = new AbortController();
    active.current = controller;
    lock(true); warn("");
    const { operation_id, run_id, next_stage, version } = retry;
    try {
      const result = await mbFetch<Retry>(projectId,
        "/threads/" + encodeURIComponent(item.thread_id) + "/recovery/retry",
        { method:"POST", signal:controller.signal, body:{operation_id, run_id, next_stage, version,
          confirmed:true, reason:reason.trim()} });
      if (!result.event_id || !["requested","already_requested"].includes(result.status)) {
        throw new Error(l("未确认受理，请刷新。", "Receipt unavailable. Refresh to check."));
      }
      if (!controller.signal.aborted) show(l("已请求重试，等待执行", "Retry requested, awaiting execution") + " · " + result.event_id);
    } catch (e) { if (!controller.signal.aborted) warn(String(e)); }
    finally {
      if (!controller.signal.aborted) {
        active.current = undefined; lock(false);
        void refresh();
      }
    }
  };
  const canRetry = retry?.status === "preview" && item.run_id === retry.run_id
    && item.operation_id === retry.operation_id && !!retry.version;
  const verifyOnly = retry?.next_stage === "verify";
  const target = item.operation_task_id || item.task_id || item.run_id;
  const clarify = <button className="mb-btn-ghost" type="button" disabled={busy}
    onClick={() => onDraft([marker, item.reason, l("补充信息","Additional context")].filter(Boolean).join("\n"), marker)}>
    <MessageSquarePlus size={15}/>{l("补充说明","Add context")}
  </button>;
  return <section className="mb-decision" aria-label={l("需要你的决定","Needs your decision")}>
    <div className="mb-decision-target">
      <span>{l("影响范围","Affected work")}</span>
      <b>{[target, item.role, item.stage || item.operation_id].filter(Boolean).join(" · ")}</b>
    </div>
    {item.reason ? <p>{item.reason}</p> : <p>{item.operation_verdict === "abstained"
      ? l("本轮验证没有得出结论。请检查验证环境和原始证据。", "Verification was inconclusive. Check the environment and evidence.")
      : [item.operation_verdict, l("缺少详细原因，请核对原始证据。","No details recorded. Check the original evidence.")].filter(Boolean).join(" · ")}</p>}
    {notice && <p role="status">{notice}</p>}
    {error && <p role="alert">{error}</p>}
    {!notice && (canRetry ? <form className="mb-retry" onSubmit={e=>{e.preventDefault(); void submit();}}>
      <div className="mb-retry-impact"><RotateCcw size={16} aria-hidden/>
        <strong>{verifyOnly ? l("仅重试验证，保留当前实现", "Retry verification only. Keep the current build.")
          : l("重新实现并验证，保留失败证据", "Repeat implementation and verification. Keep the failure evidence.")}</strong>
        <small>v{retry.next_operation_generation}</small>
      </div>
      <textarea value={reason} required maxLength={500} rows={2} data-testid="mb-retry-reason"
        aria-label={l("重试原因","Reason for retry")}
        placeholder={l("说明已处理的问题，便于下一轮核对…","What changed since this attempt?")}
        disabled={busy} onChange={e=>explain(e.target.value)}/>
      <div className="mb-delivery-actions">
        <button type="submit" className="mb-btn-primary" data-testid="mb-delivery-retry-confirm" disabled={busy || !reason.trim()}>
          {busy ? l("正在请求…","Requesting…") : verifyOnly ? l("确认重试验证","Confirm verification retry") : l("确认重新实现","Confirm implementation retry")}
        </button>
        {clarify}
      </div>
    </form> : <div className="mb-delivery-actions">{clarify}</div>)}
  </section>;
}

export function DeliveryTrail({item}: {item:Delivery}) {
  const l = useTeamText();
  const {items} = useDeliveries()!;
  const prior = items.find(r=>r.run_id === item.parent_run_id);
  const next = items.find(r=>r.run_id === item.continuation_run_id);
  return <>
    {(prior || next) && <div className="mb-delivery-target">
      {prior && <a href={"#delivery-"+encodeURIComponent(prior.id)}>{l("原交付","Previous run")} ↗</a>}
      {next && <a href={"#delivery-"+encodeURIComponent(next.id)}>{l("接续交付","Next run")} ↗</a>}
    </div>}
    {item.status === "running" && item.stage === "retry_requested" && item.progress_event_id &&
      <div role="status" className="mb-retry-receipt"><Clock3 size={17} aria-hidden/>
        <div>{l("已受理，等待执行","Accepted, awaiting execution")} · {item.operation_task_id || item.task_id} · {item.operation_id}
          <small>{l("回执","Receipt")}　{item.progress_event_id}</small></div></div>}
  </>;
}

export function DeliveryHistory({item}: {item:Delivery}) {
  const l = useTeamText();
  const { t } = useUiPreferences();
  const history = item.history || [];
  if (!history.length) return null;
  return <details data-testid="mb-attempt-history"><summary><History size={14}/>
    {l("执行记录","Execution history")} · {history.length}{history.length === 48 && l("（最近）"," (latest)")}
  </summary><ol className="mb-attempts">{history.map(receipt=>
    <li key={receipt.event_id} data-state={receipt.state}>
      <b>{t(receipt.state)}</b> · {receipt.task_id} <time dateTime={receipt.ts} title={receipt.ts}>
        {new Date(receipt.ts).toLocaleString()}</time>
      {receipt.reason && <p>{receipt.reason}</p>}
      <code>{[receipt.operation_id, receipt.attempt_id, receipt.event_id].filter(Boolean).join(" · ")}</code>
    </li>)}</ol></details>;
}

function origin(item:Delivery) {
  return {id:item.id, run_id:item.run_id, commit:item.commit};
}

type Props = {item: Delivery; team: AgentTeam; tree: ChatWorktree};
const modes = ["question", "handoff", "review"] as const;
type Recipient = {id: string; previous: string};
function Assign({team, tree, item, follow, onSent}: Props & {follow?: Recipient; onSent: () => void}) {
  const l = useTeamText();
  const [selection, choose] = useState(follow);
  const recipient = selection?.id || "";
  const [mode, select] = useState<typeof modes[number]>(follow ? "question" : "review");
  const [brief, edit] = useState("");
  const candidates = team.members.filter(m=>m.role==="review" && m.checkout_id===tree.id
    && !/^(helper|goal):/.test(m.turns[0]?.area || "") && m.turns.length);
  const member = candidates.find(m=>m.id===recipient);
  const outdated = !!selection && (!member || latest(member).turn_id !== selection.previous);
  const blocked = outdated || member && latest(member).active;
  const options = optionsFor(useProviders(team.project,team.parent),"team");
  const labels = {question:l("提问","Question"),handoff:l("委托检查","Handoff"),review:l("独立评审","Review")};
  const hints = {
    question:l("请根据当前版本回答问题，并给出依据。","Answer from this version and cite evidence."),
    handoff:l("独立完成以下检查，列出实际结果和限制。","Perform these checks independently. Report results and limitations."),
    review:l("独立审查变更，列出影响、证据与复现步骤。","Review changes independently. Give impact, evidence and reproduction steps."),
  };
  return <form className="mb-delivery-form mb-assign" onSubmit={async e=>{
    e.preventDefault();
    if (team.busy || blocked || !brief.trim()) return;
    const inputs = Object.fromEntries(new FormData(e.currentTarget));
    const address = member ? {action:"message", member:member.id, previous:latest(member).turn_id}
      : {action:"dispatch", role:"review", checkout_id:tree.id, head:tree.head, name:inputs.name, backend:inputs.backend};
    if (await team.act({...address, delivery:origin(item), mode, confirmed:true, message:hints[mode]+"\n"+brief.trim()})) {
      onSent();
    }
  }}>
    <div className="mb-assign-grid">
    <label>{l("委托类型","Assignment")}<select value={mode} onChange={e=>{ select(e.target.value as typeof mode); }}>
      {modes.map(m=><option value={m} key={m}>{labels[m]}</option>)}
    </select></label>
    <label>{l("接收方","Recipient")}<select value={recipient} onChange={e=>{
      const pick = candidates.find(m=>m.id===e.target.value);
      choose(pick && {id:pick.id, previous:latest(pick).turn_id});
    }}>
      <option value="">{l("新建只读成员","New read-only member")}</option>
      {candidates.map(m=><option key={m.id} value={m.id} disabled={latest(m).active}>
        {m.name} · {m.turns.length} {l("轮",m.turns.length === 1 ? "turn" : "turns")}{latest(m).active && l(" · 忙碌"," · Busy")}
      </option>)}
    </select></label>
    </div>
    {outdated && <p role="alert">{l("成员记录已更新，请重新选择接收方。","Member history changed. Select the recipient again.")}</p>}
    {!recipient ? <div className="mb-assign-grid">
      <label>{l("成员名","Name")}<input name="name" required maxLength={48}/></label>
      <label>{l("执行工具","Provider")}<select name="backend" required><ProviderOptions options={options}/></select></label>
    </div> : member && <details><summary>{l("过往经验 · 按需引用","Prior findings · quote selectively")}</summary>
      {member.turns.filter(t=>!t.active && t.answer && t.state==="completed").slice(-5).reverse().map(t=>
        <div key={t.turn_id}><p>{t.answer}</p><button type="button" className="mb-btn-ghost"
          onClick={()=>edit(text=>(text+"\n"+l("历史参考，需重新验证","Historical context, recheck")+" · "+t.turn_id+"\n"+t.answer).slice(0,3600))}>
          {l("引用到委托","Quote in brief")}</button></div>)}</details>}
    <label>{hints[mode]}<textarea required maxLength={3600} rows={3} value={brief} onChange={e=>edit(e.target.value)}/></label>
    <small><ShieldCheck size={14}/> {l("仅可读取当前工作树。评审结论不改变验收状态。","Read only. Findings do not change acceptance.")}</small>
    <button className="mb-btn-primary" disabled={team.busy || !!blocked || !brief.trim()
      || (!recipient && !options.some(x=>!x.reason))}>{l("确认委托","Confirm assignment")}</button>
    {team.error && <p role="alert">{team.error}</p>}
  </form>;
}

type Binding = {checkout_id:string; delivery:ReturnType<typeof origin>; policy:{journey?:{entry:string;steps:unknown[]}}; scenario:string};
type Receipt = {id:string; status:string; binding:Binding; stale?:boolean; digest?:string; reason?:string};
function BrowserCheck({item,team,tree}:Props) {
  const l = useTeamText();
  const {openBrowser} = useDeliveries()!;
  const [review, set] = useState<{binding:Binding; backend:string; key:string}>();
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const [receipt, save] = useState<Receipt>();
  const options = optionsFor(useProviders(team.project,team.parent),"browser");
  const path = "/threads/" + encodeURIComponent(team.parent) + "/browser";
  const post = <T,>(body:Record<string,unknown>,signal?:AbortSignal)=>mbFetch<T>(team.project,path,{method:"POST",body,signal});
  const receiptId = receipt?.id;
  const checking = receiptId && ["running","stopping"].includes(receipt.status);
  useEffect(()=>{
    const c = new AbortController();
    let timer: number;
    const refresh=async()=>{
      try {
        const {runs} = await post<{runs?:Receipt[]}>({action:"list"},c.signal);
        const match = runs?.find(r=>r.binding.delivery?.id===item.id && r.binding.checkout_id===tree.id);
        if (receiptId || match) {
          const next = await post<Receipt>({action:"read",id:receiptId || match?.id},c.signal);
          if (!c.signal.aborted && next.binding.delivery?.id===item.id) {
            save(next);
            if (["running","stopping"].includes(next.status)) timer=window.setTimeout(refresh,2000);
          }
        }
      } catch(e) { if (!c.signal.aborted) warn(String(e)); }
    };
    void refresh();
    return ()=>{c.abort();window.clearTimeout(timer);};
  },[team.parent,team.project,item.id,tree.id,receiptId]);
  return <form className="mb-delivery-form" onSubmit={async e=>{
    e.preventDefault();
    if (busy || checking) return;
    const backend=review?.backend || String(new FormData(e.currentTarget).get("backend")||"");
    const common={backend,checkout_id:tree.id,scenario:"static.journey.v1",delivery:origin(item)};
    lock(true); warn("");
    try {
      if (!review) {
        const binding=await post<Binding>({...common,action:"preview"});
        if (binding.delivery?.id!==item.id || !binding.policy.journey) throw new Error(l("旅程不可用","Journey unavailable"));
        set({binding,backend,key:teamRequestId()});
      } else {
        const run=await post<Receipt>({...common,action:"start",binding:review.binding,request_id:review.key,confirmed:true});
        if (run.binding.delivery.id!==item.id) throw new Error(l("交付版本不一致","Delivery mismatch"));
        save(run); set(undefined);
      }
    } catch(e) { warn(String(e)); } finally { lock(false); }
  }}>
    <label>{l("浏览器验收","Browser check")}<select name="backend" required disabled={!!review || busy}><ProviderOptions options={options}/></select></label>
    <small>{l("隔离验收只执行旅程中列出的本地脚本。请将内联脚本拆成文件并加入 assets。",
      "The isolated check blocks inline scripts. List local script files in the journey assets.")}</small>
    {review && <><p>{review.binding.policy.journey?.entry} · {review.backend} · {item.commit.slice(0,8)}</p>
      <pre>{JSON.stringify(review.binding.policy.journey?.steps,null,2)}</pre>
      <button type="button" className="mb-btn-ghost" disabled={busy} onClick={()=>set(undefined)}>{l("取消","Cancel")}</button></>}
    <button className="mb-btn-primary" disabled={busy || !!checking || !options.some(p=>!p.reason)}>
      {review ? l("确认执行旅程","Confirm browser run") : l("检查验收场景","Review browser journey")}</button>
    {error && <p role="alert">{error}</p>}
    {receipt && <div role="status">
      {receipt.stale ? l("已过期","Stale") : receipt.status}
      {!checking && !receipt.digest && l(" · 证据未核验"," · Evidence unavailable")}
      {" · "}{receipt.reason || receipt.id.slice(0,10)}
      <button className="mb-btn-ghost" type="button" onClick={openBrowser}>{l("查看步骤与证据","Steps and evidence")}</button>
    </div>}
  </form>;
}

export function DeliveryActions({item}: {item:Delivery}) {
  const l = useTeamText();
  const {team, checkout, browserEnabled, error} = useDeliveries()!;
  const [panel, open] = useState<"assign" | "browser">();
  const [follow, setFollow] = useState<Recipient>();
  const [sentAt, setSentAt] = useState<string>();
  if (!team || team.parent !== item.thread_id || error) return null;
  const ready = checkout && checkout.head === item.commit;
  const receipts = team.members.flatMap(member => member.turns.filter(turn => member.role === "review"
    && modes.some(mode => turn.area === "delivery/" + mode + "/" + item.id)).map(turn => ({member, turn})));
  const receiptVersion = JSON.stringify(receipts.map(({turn}) => turn.turn_id));
  const labels = {question:l("提问","Question"), handoff:l("委托检查","Handoff"), review:l("独立评审","Review")};
  return <div className="mb-delegation">
    <div className="mb-delivery-actions">
      <button type="button" className="mb-btn-ghost" aria-expanded={panel === "assign"} disabled={team.busy}
        onClick={() => { setFollow(undefined); open(panel === "assign" ? undefined : "assign"); }}>
        <UserRoundPlus size={15}/>{l("委托只读成员","Delegate to reviewer")}</button>
      <button type="button" className="mb-btn-ghost" aria-expanded={panel === "browser"} disabled={team.busy}
        onClick={()=>open(panel === "browser" ? undefined : "browser")}>
        <MonitorCheck size={15}/>{l("浏览器验收","Browser check")}</button>
    </div>
    {!panel && sentAt === receiptVersion &&
      <p role="status">{l("已发送，回复将显示在本次交付中。","Sent. The reply will appear in this delivery.")}</p>}
    {receipts.map(({member,turn}) => <div className="mb-review-reply" key={turn.turn_id}>
      <details>
        <summary><b>{member.name}</b> · {labels[turn.area.split("/")[1] as keyof typeof labels]} · {turn.state}</summary>
        <p>{turn.message}</p><p>{turn.answer}</p><code>{[turn.turn_id,turn.previous].filter(Boolean).join(" · ")}</code>
      </details>
      {ready && !panel && !team.busy && sentAt !== receiptVersion && member.checkout_id === checkout.id && latest(member) === turn && turn.state === "completed" &&
        <button type="button" className="mb-btn-ghost" onClick={() => {
          setFollow({id:member.id, previous:turn.turn_id}); open("assign");
        }}><Reply size={14}/>{l("追问","Follow up")}</button>}
    </div>)}
    {panel && (!ready ? <small>{l("先选择与已验版本相同的干净工作树。","Select a clean checkout at the verified version.")}</small>
      : panel === "assign" ? <Assign key={checkout.id} item={item} team={team} tree={checkout} follow={follow}
          onSent={() => { setSentAt(receiptVersion); setFollow(undefined); open(undefined); }}/>
      : browserEnabled ? <BrowserCheck key={checkout.id} item={item} team={team} tree={checkout}/>
      : <small>{l("项目未启用浏览器验收，请检查 zf.yaml 中的浏览器策略。","Browser checks are disabled in zf.yaml.")}</small>)}
  </div>;
}
