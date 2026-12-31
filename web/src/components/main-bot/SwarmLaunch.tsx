import { useEffect, useState } from "react";
import { ArrowRight, Settings2, ShieldCheck, GitBranch, Eye, Zap } from "lucide-react";
import { listMainBotFiles, type ChatWorktree } from "../../api/mainBotClient";
import { optionsFor, ProviderOptions, type Backend } from "./ProviderOptions";
import { type AgentTeam, useTeamText } from "./useAgentTeam";
import { authorCount, suggestPlan, writerPlan, testFile, type Assignment } from "./swarmPlan";
import { useChannelChoices } from "./useChannelChoices";
import { useTestScope } from "./SwarmTestScope";

export type LaunchOptions = {trees: ChatWorktree[]; checkout?: string; providers?: Backend[]};

export function SwarmLaunch({team,trees,checkout,providers}: LaunchOptions & {team:AgentTeam}) {
  const l = useTeamText();
  const draft = team.swarmDraft!;
  const options = optionsFor(providers,"team");
  const goal=draft.text;
  const [manualCount,resize] = useState<number>();
  const [initialCount]=useState(()=>authorCount(draft.text));
  const count=manualCount ?? authorCount(goal,initialCount);
  const [lite,light]=useState(!!draft.lite);
  const [batch,allow]=useState(false);
  const consent=useTestScope(team);
  const [writers,write] = useState(false);
  const [destination, setDestination] = useState("chat");
  const [channel, setChannel] = useState("");
  const [topic, setTopic] = useState("");
  const existing = destination==="existing";
  const {channels,choices,error,loaded} = useChannelChoices(team.project,existing,channel);
  const selectedTopic = topic || choices[0];
  const targetReady = !existing || (!error && channels.some(c=>c.channel_id===channel) && choices.includes(selectedTopic));
  const tree = trees.find(t=>t.id===checkout);
  const linked = trees.filter(t=>t.linked && t.id!==tree?.id);
  const [catalog,setCatalog]=useState<{id:string;paths:string[]}>();
  const [changes,change]=useState<Record<number,Partial<Assignment>>>({});
  const [integration,test]=useState<string>();
  useEffect(()=>{
    change({});
    test(undefined);
    allow(false);
    consent.reset();
  },[checkout,tree?.head]);
  const [lead,renameLead]=useState<string>();
  const [qa,renameQa]=useState<string>();
  const [backend,select]=useState<string>();
  const provider=options.find(p=>p.id===backend) || options.find(p=>!p.reason);
  const id=tree?.id;
  useEffect(()=>{
    if(!writers || !id) return;
    let live=true;
    listMainBotFiles(team.project,"",200,id).then(data=>{
      if(live)setCatalog({id,paths:data.items.map(f=>f.path)});
    }).catch(()=>{if(live)setCatalog({id,paths:[]});});
    return ()=>{live=false;};
  },[writers,id,team.project]);
  const paths=writers && catalog && catalog.id===id ? catalog.paths : [];
  const reserved=[...team.members.map(m=>m.name),...team.swarms.flatMap(s=>s.phase==="pending" ? s.names || [] : [])];
  const plan=suggestPlan(goal,count,linked,paths,reserved);
  const rows=plan.assignments.map((row,i)=>({...row,...changes[i]}));
  const combined=integration ?? plan.combined;
  const {workers,problem}=writerPlan(rows,linked,combined);
  const names=[lead??plan.lead,...(lite?[]:[qa??plan.qa]),...rows.map(r=>r.name)].map(n=>n.trim().toLowerCase());
  const taken=reserved.map(n=>n.toLowerCase());
  const duplicate=names.some(n=>!n || taken.includes(n)) || new Set(names).size!==names.length;
  const issue=!goal.trim() ? "" : !tree?.head ? l("请在主对话中确认可用的项目分支。","Choose an available project branch in the main chat.")
    : goal.length>600 ? l("目标不能超过 600 字。","Shorten the goal to 600 characters.")
    : !provider || provider.reason ? l("请在设置中选择可用工具。","Choose an available provider in settings.")
    : duplicate ? l("请为每位成员填写不同的名称。","Choose a unique name for each member.")
    : !writers ? "" : linked.length<count ? l("每人需独立工作树。请在主对话的分支菜单中添加工作树，或减少并行人数。","Add a linked worktree from the chat branch menu for each worker or reduce the worker count.")
    : problem==="missing" ? l("请补全工作树、可写文件和测试路径。","Complete the checkouts, allowed files and tests.")
    : problem==="tree" ? l("请为每位成员选择不同的工作树。","Choose different checkouts for each worker.")
    : problem==="overlap" ? l("可写文件不能重叠或包含验证用例。","Allowed files must be distinct and exclude validation tests.")
    : problem ? l("使用项目内相对路径，每人最多 12 个文件，测试须为 Python 或 Node 用例。",
      "Use relative paths, up to 12 files each and a Python or Node test.") : "";
  const ready=targetReady && tree && goal.trim() && !issue && !team.busy && !consent.loading && (!writers || catalog?.id===id);
  const update=(i:number,patch:Partial<Assignment>)=>change(prev=>({...prev,[i]:{...prev[i],...patch}}));
  const workerName=(i:number)=><label>{l("成员","Worker")} {i+1}<input name={"worker"+i} required maxLength={40}
    value={rows[i].name} onChange={e=>update(i,{name:e.target.value})}/></label>;
  return <form className="zt-form zs-launch" data-testid="swarm-launch" onChange={consent.reset} onSubmit={async event=>{
    event.preventDefault();
    if(!ready || !tree || !provider) return;
    const form = new FormData(event.currentTarget);
    const value = (key:string) => String(form.get(key)||"").trim();
    const body={action:"swarm_launch",confirmed:true,destination,...(lite ? {lite:true} : {}),
      ...(value("retry") ? {retry_read:true} : {}),
      ...(existing ? {channel,topic:selectedTopic} : {}),quality:!!value("quality"),backend:provider.id,
      workers:writers ? workers : workers.map(({name})=>({name})),label:value("label"),goal:goal.trim(),
      lead:value("lead"),...(lite ? {} : {qa:value("qa")}),checkout_id:tree.id,head:tree.head,
      mode:writers?"execute":"ask",...(writers ? {integration_test:combined.trim()} : {design:value("design")})};
    if(writers && batch) await consent.submit(body);
    else await team.act(body);
  }}>
    <div className="zs-goal-field">
      <div className="zs-goal-line">
        <label htmlFor="zs-launch-goal">{l("协作目标","Shared goal")}</label>
        <label className="zs-count">{l("并行成员","Workers")}
          <select data-testid="launch-count" value={count} onChange={e=>resize(+e.target.value)}>
            {[1,2,3,4,5,6].map(n=><option key={n}>{n}</option>)}
          </select>
        </label>
      </div>
      <textarea id="zs-launch-goal" data-testid="launch-goal" rows={3} autoFocus={!goal} placeholder={l("描述目标、范围和验收标准","Describe the goal, boundaries and acceptance criteria")} required maxLength={600}
      value={goal} onChange={e=>team.editAssignment(e.target.value)}/>
    </div>
    <div>
      <div className="zs-modes" role="group" aria-label={l("协作方式","Collaboration mode")}>
        <button type="button" data-testid="launch-lite" aria-pressed={lite} onClick={()=>{light(true);write(false);consent.reset();}}><Zap size={15}/>Lite</button>
        <button type="button" aria-pressed={!writers && !lite} onClick={()=>{light(false);write(false);consent.reset();}}><Eye size={15}/>{l("只读评审","Read-only review")}</button>
        <label className={writers?"is-selected":""}><input type="checkbox" data-testid="launch-writers" checked={writers}
          onChange={e=>{light(false);write(e.target.checked);}}/><GitBranch size={15}/>{l("隔离开发","Isolated development")}</label>
      </div>
      <small className="zs-method">{lite
        ? l("成员只读并行，直接汇总，无独立复核。预计","Read only, direct summary without QA. Expected") + " "+(count+1)+" "+l("轮","turns")
        : writers ? l("每人独立修改，测试和复核通过后再汇总。","Isolated changes, tests and review before summary.")
        : l("并行分析，独立复核后汇总。只读，不改文件。","Parallel read-only analysis with independent review.")}</small>
    </div>
    {writers && linked.length>=count && <div className="zs-scopes">
      <small>{l("核对每位成员的写入范围。点击成员可编辑。","Review each writer’s scope. Open a row to edit.")}</small>
      {rows.map((row,i)=>{
        const choice=linked.find(t=>t.id===row.tree);
        return <details key={i} onInvalidCapture={e=>{e.currentTarget.open=true;}}>
          <summary><b>{row.name || "…"}</b> · {choice?.branch || choice?.name || l("选择工作树","Choose checkout")}
            <small>{row.files.trim() ? row.files.trim().split("\n").join(" · ") : l("选择可写文件","Choose allowed files")}</small>
            {!!row.test && <small>{l("验证","Test")} · {row.test}</small>}
          </summary>
          {workerName(i)}
          <label>{l("写入位置","Writer checkout")}<select name={"tree"+i} value={choice?.id || ""} required onChange={e=>update(i,{tree:e.target.value})}>
            <option value="">{l("请选择","Select")}</option>
            {linked.map(t=><option key={t.id} value={t.id}>{t.branch||t.name} · {t.head.slice(0,7)}</option>)}
          </select></label>
          <label>{l("可写文件，每行一个","Allowed files, one per line")}<textarea name={"files"+i} rows={2}
            value={row.files} onChange={e=>update(i,{files:e.target.value})} required/></label>
          <label>{l("独立测试","Regression")}<input name={"test"+i} required list="zs-test-options"
            value={row.test} onChange={e=>update(i,{test:e.target.value})}/></label>
        </details>;
      })}
      <label>{l("组合测试","Integration test")}<input name="integration" required={count>1} list="zs-test-options"
        value={combined} onChange={e=>test(e.target.value)}/></label>
      <datalist id="zs-test-options">{paths.filter(testFile).map(p=><option key={p} value={p}/>)}</datalist>
    </div>}
    <details className="zs-advanced zs-options-panel" data-testid="launch-settings" onInvalidCapture={e=>{e.currentTarget.open=true;}}>
      <summary>
        <span><Settings2 size={15}/>{l("更多设置","Settings")}</span>
        <small title={tree?.branch || tree?.name}>{[provider?.label,tree?.branch || tree?.name,
          destination==="chat" ? l("仅此对话","Chat only") : existing ? l("关联频道","Linked channel") : l("新建频道","New channel")].filter(Boolean).join(" · ")}</small>
      </summary>
      <label>{l("看板位置","Board location")}
        <select data-testid="launch-destination" value={destination} onChange={e=>setDestination(e.target.value)}>
          <option value="chat">{l("仅当前对话","This chat only")}</option>
          <option value="existing">{l("关联已有频道","Link an existing Channel")}</option>
          <option value="new">{l("新建频道","Create a Channel")}</option>
        </select>
      </label>
      {existing && <div className="zt-pair">
        <label>{l("频道","Channel")}<select data-testid="launch-channel" value={channel} required onChange={e=>{
          setChannel(e.target.value);setTopic("");
        }}>
          <option value="">{l("选择频道","Select a Channel")}</option>
          {channels.map(c=><option key={c.channel_id} value={c.channel_id}>{c.name}</option>)}
        </select></label>
        <label>{l("话题","Topic")}<select required value={selectedTopic} disabled={!channel} onChange={e=>setTopic(e.target.value)}>
          {choices.map(id=><option key={id}>{id}</option>)}
        </select></label>
      </div>}
      {existing && (error || loaded && !channels.length) && <small>{error || l("暂无可选频道，可选择新建。","No available channels. You can create one.")}</small>}
      <div className="zt-pair">
        <label>{destination==="new" ? l("频道名称","Channel name") : l("看板名称","Board name")}<input name="label" required maxLength={64} defaultValue={"Swarm "+draft.nonce.slice(0,6)}/></label>
        <label>{l("执行工具","Provider")}<select name="backend" required value={provider?.id || ""} onChange={e=>select(e.target.value)}><ProviderOptions options={options}/></select></label>
      </div>
      <details className="zs-names" onInvalidCapture={e=>{e.currentTarget.open=true;}}>
        <summary>{l("成员命名","Member names")}</summary>
        <div className="zt-pair">
          <label>{l("协调","Coordinator")}<input required name="lead" maxLength={40} value={lead??plan.lead} onChange={e=>renameLead(e.target.value)}/></label>
          {!lite && <label>{l("复核","Verifier")}<input required name="qa" maxLength={40} value={qa??plan.qa} onChange={e=>renameQa(e.target.value)}/></label>}
        </div>
        {!writers && <div className="zt-pair">{rows.map((_,i)=><div key={i}>{workerName(i)}</div>)}</div>}
      </details>
      <details className="zs-names">
        <summary>{lite ? l("中断恢复","Recovery") : l("复核与恢复","Review and recovery")}</summary>
        {!writers && !lite && <label>{l("只读协作方式","Read-only method")}<select name="design">
          <option value="">{l("常规汇总","Standard summary")}</option>
          <option value="review">{l("终稿复核","Final review")}</option>
          <option value="risk">{l("风险分工与终稿复核","Risk assignments and final review")}</option>
        </select></label>}
        {!lite && <label className="zs-inline"><input type="checkbox" data-testid="launch-quality" name="quality" defaultChecked/>
          {l("核对业务假设、边界和终稿","Check assumptions, boundaries and final output")}</label>}
        <label className="zs-inline"><input type="checkbox" name="retry" data-testid="launch-retry"/>
          {l("只读回合因服务中断失联时，允许自动重试一次","Retry a lost read-only turn once after service interruption")}</label>
      </details>
      <small className="zs-budget">{l("最多 1 小时或 48 轮。","Up to one hour or 48 turns.")}</small>
    </details>
    {writers && linked.length>=count && <label className="zs-inline"><input type="checkbox" data-testid="launch-batch" checked={batch} onChange={e=>allow(e.target.checked)}/>
      {l("一次授权首版主机测试（15 分钟）","Approve first revision host tests together (15 minutes)")}</label>}
    {writers && batch && linked.length>=count && consent.panel}
    {(writers || destination!=="chat") && <small className="zs-sharing"><ShieldCheck size={16}/><span>
      {writers && (batch ? l("仅写入所列文件。","Only listed files are writable.") :
        l("仅写入所列文件，主机测试逐次确认。","Only listed files are writable. Approve each host test separately."))}
      {destination!=="chat" && l("频道可查看目标和看板动态，主对话不共享。","Share the goal and board activity, not your chat.")}</span></small>}
    {!!issue && <small role="alert">{issue}</small>}
    <button type="submit" data-testid="launch-confirm" className="zt-primary" disabled={!ready}>
      {lite ? l("开始 Lite 协作","Start Lite") : writers && batch ? consent.offered ? l("授权以上测试并启动","Authorize listed tests and start")
        : l("查看授权范围","Review test scope") : writers?l("确认范围并启动","Approve scope and start"):l("开始只读评审","Start read-only review")} <ArrowRight size={15}/></button>
  </form>;
}
