import { useRef, type ReactNode } from "react";
import { ChevronRight, MessageSquarePlus, Play, ShieldCheck } from "lucide-react";
import type { WorkflowRequestDetail } from "../../api/types";
import { asRecord, asRecordArray, asStringArray, textValue } from "../../app/shared";
import { useUiPreferences } from "../../app/UiPreferences";
import { resolvedLanguage } from "../../lib/uiPreferences";
import { stageLabels } from "./sdlcGraphModel";
import { expectedOutputLabel } from "./workflowProposalModel";
import { executionState, planChanges, planningPath, planStages, stageGroups, stageQuote, type PlanStage, type StageQuote } from "./executionPlanModel";
import { workflowStartActions } from "./workflowStartModel";
import "./executionPlan.css";

export function usePlanText() {
  const { preferences } = useUiPreferences();
  const zh = resolvedLanguage(preferences) === "zh-CN";
  return (cn: string, en: string) => zh ? cn : en;
}

const englishStages: Record<string, string> = {
  "问题分析": "Triage", "修复": "Fix", "验证": "Verification", "最终验收": "Final review", "规划": "Planning",
  "需求扫描": "Review requirements", "实施": "Implementation", "扫描": "Discovery", "验证后扫描": "Post-verification review",
  "模块对账": "Module review", "验证衔接": "Verification handoff",
};

export function stageName(id: string, label: string, t: ReturnType<typeof usePlanText>) {
  const cn = stageLabels[id];
  return (label !== id && label) || (cn && t(cn, englishStages[cn] || id)) || id;
}

function valueList(value: unknown) {
  if (Array.isArray(value)) return value.map(item => typeof item === "string" ? item : JSON.stringify(item)).join(" · ");
  return typeof value === "object" && value ? JSON.stringify(value) : textValue(value);
}

function planBlockers({ proposal, preparation }: WorkflowRequestDetail) {
  const blockers = asRecordArray(proposal.blockers);
  // Automatic preparation also wraps the proposal's blockers in a single failure message.
  const summary = blockers.map(item => textValue(item.message || item.kind)).filter(Boolean).join("; ");
  const failures = asRecordArray(asRecord(preparation).blockers).filter(item =>
    !(summary && item.kind === "workflow_preparation_failed" && item.message === `proposal_materialization: ${summary}`));
  const stops = asRecordArray(asRecord(proposal.preflight).diagnostics).filter(item => item.severity === "STOP");
  const seen = new Set<string>();
  return [...blockers, ...failures, ...stops].filter(item => {
    const key = JSON.stringify([item.kind, item.message, item.reason, item.path, item.command_digest, item.fix_it]);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function WorkflowExecutionPlan({ detail, onQuote, onRaw, onGraph }: {
  detail: WorkflowRequestDetail;
  onQuote?: (quote: StageQuote) => void;
  onRaw: () => void;
  onGraph: () => void;
}) {
  const t = usePlanText();
  const { proposal, requirement, lifecycle, artifacts } = detail;
  const refs = asRecord(lifecycle.refs);
  const permissions = asStringArray(proposal.permissions);
  const receipt = textValue(asRecord(refs.completion_receipt_ref).ref || refs.completion_receipt_ref);
  const dossier = textValue(asRecord(refs.goal_dossier_ref).ref || refs.goal_dossier_ref);
  const profile = asRecord(proposal.completion_profile);
  const outputs = asRecordArray(profile.required_delivery_artifacts).map(expectedOutputLabel);
  const acceptance = asStringArray(requirement.acceptance);
  const constraints = asStringArray(requirement.constraints).map(item =>
    item === "Use only the approved Task verification commands for Light workflow synthesis."
      ? t("轻量流程仅使用任务中已批准的验证命令。", item) : item);
  const blockers = planBlockers(detail);
  const stages = planStages(detail);
  const planning = planningPath(stages);
  const names = new Map(stages.map(s => [s.id, stageName(s.id, s.label, t)]));
  const sections = useRef(new Map<string, HTMLDetailsElement>());
  const changes = planChanges(detail);
  const labels: Record<string,string> = {
    stage: t("阶段","Stage"), roles: t("角色","Roles"), dependencies: t("依赖","Dependencies"), topology: t("拓扑","Topology"),
    trigger: t("触发条件","Trigger"), permissions: t("权限","Permissions"), change_mode: t("配置影响","Configuration"),
    risk_class: t("风险类型","Risk class"), delivery_policy: t("产出方式","Output policy"), input_ports: t("输入","Inputs"),
    output_ports: t("输出","Outputs"), gate_profile: t("验收规则","Checks"), dependency_events: t("依赖事件","Dependency events"),
    dependency_failure_events: t("失败分支","Failure branch"), config_diff: t("配置差异","Configuration diff"),
  };
  const unknown = t("未提供","Not provided");
  const comparison = asRecord(artifacts.config_diff);
  const diff = textValue(proposal.config_diff || comparison.unified_diff);
  const emptyDiff = comparison.unified_diff === "" && typeof comparison.changed === "boolean"
    && comparison.status !== "unreadable";
  const policy = textValue(profile.delivery_policy);
  const applied = Boolean(lifecycle.config_applied);
  const modified = proposal.change_mode === "config_change";
  const limited = ["run_parameters_only","unchanged"].includes(textValue(proposal.change_mode));
  const state = executionState(detail);
  const settled = ["completed","failed","cancelled"].includes(state) || !!lifecycle.terminal;
  const shipped = asRecord(lifecycle.shipped);
  const commit = textValue(shipped.final_commit);
  const branch = textValue(shipped.target_branch);
  const candidate = policy === "ship_candidate" && state === "completed" && commit && branch;
  function focusStage(id: string) {
    const target = sections.current.get(id);
    if (!target) return;
    target.open = true;
    target.closest<HTMLDetailsElement>(".wf-plan-group")?.setAttribute("open", "");
    target.querySelector("summary")?.focus();
    target.scrollIntoView({ block: "nearest" });
  }
  const related = (ids: string[]) => ids.map(id => names.has(id)
    ? <button type="button" className="wf-link" key={id} onClick={() => focusStage(id)}>{names.get(id)}</button>
    : <code key={id}>{id}</code>);
  function stageRow(s: PlanStage) {
    const downstream = stages.filter(next => next.dependencies.includes(s.id)).map(next => next.id);
    const roleSummary = s.roles.length > 3
      ? t(`${s.roles.length} 个计划角色`, `${s.roles.length} planned roles`)
      : s.roles.join(" · ") || textValue(s.node.operation) || unknown;
    return <details className="wf-plan-step" key={s.id} ref={el => {
      if (el) sections.current.set(s.id,el); else sections.current.delete(s.id);
    }}>
      <summary><span className="wf-step-num">{String(stages.indexOf(s) + 1).padStart(2, "0")}</span>
        <span><strong>{names.get(s.id)}</strong>
          <small>{roleSummary}
            {s.topology.startsWith("fanout") && s.roles.length > 1 && <em>{t("并行","Parallel")}</em>}
          </small></span><ChevronRight size={16} /></summary>
      <dl><dt>{t("阶段标识","Stage ID")}</dt><dd><code>{s.id}</code></dd>
        <dt>{t("计划角色","Planned roles")}</dt><dd>{s.roles.join(", ") || unknown}</dd>
        <dt>{labels.trigger}</dt><dd>{s.trigger || unknown}</dd>
        <dt>{t("上游","Upstream")}</dt><dd>{s.dependencies.length ? related(s.dependencies) : unknown}</dd>
        {downstream.length > 0 && <><dt>{t("下游","Downstream")}</dt><dd>{related(downstream)}</dd></>}
        {["dependency_events","dependency_failure_events","input_ports","output_ports","gate_profile"].map(field =>
          <div key={field}><dt>{labels[field]}</dt><dd>{valueList(s.node[field]) || unknown}</dd></div>)}
      </dl>
      {onQuote && <button type="button" data-workflow-agent-trigger className="wf-link wf-quote-stage"
        onClick={() => onQuote(stageQuote(detail,s))}><MessageSquarePlus size={13}/>{t("引用此阶段","Quote this stage")}</button>}
    </details>;
  }
  return <div className="wf-plan" data-testid="workflow-execution-plan">
    <section className="wf-plan-steps">
      <div className="wf-plan-head"><h3>{t("执行步骤","Execution steps")}</h3>
        <small>{stages.length} {t("个阶段","stages")} · {textValue(proposal.flow_family || detail.result.kind)}</small></div>
      {planning && <div className="wf-planning-path" data-testid="workflow-planning-path">
        <strong>{planning.kind === "task-map" ? t("使用已有任务图","Existing task map")
          : planning.kind === "triage" ? t("问题分析与任务拆分","Triage and task breakdown")
          : t("生成实施计划","Plan generation")}</strong>
        <span>{planning.kind === "task-map"
          ? t("未配置独立规划阶段，等待 task_map.ready。","No separate planning stage. Requires task_map.ready.")
          : planning.stage.roles.join(" · ") || unknown}</span>
        {related([planning.stage.id])}
      </div>}
      {stageGroups(stages).map(group => group.length === 1 ? stageRow(group[0]) :
        <details key={group[0].id} className="wf-plan-group">
          <summary>{t("同一上游的分支","Branches sharing dependencies")} · {group.length}</summary>
          {group.map(stageRow)}
        </details>)}
      {!stages.length && <p>{t("尚无已绑定的阶段信息。","No stages are available for this revision.")}</p>}
      <div className="wf-plan-footnote">{t("仅列计划角色，实际进度和依赖见","Planned roles only. Inspect live activity and dependencies in")}
        <button type="button" className="wf-link" onClick={onGraph}>{t("执行图","Graph")}</button></div>
    </section>
    <aside className="wf-plan-impact">
      {settled && <><h3>{t("交付记录","Delivery record")}</h3>
        <p>{receipt || t("尚无交付凭据","No delivery receipt")}</p>
        {dossier && <p>{dossier}</p>}<hr/></>}
      <h3><ShieldCheck size={16}/>{t("启动影响","Launch impact")}</h3>
      <p className={limited ? "wf-safe" : "wf-warning"}>{applied ? t("配置已提交到本地 Git","Configuration committed locally")
        : modified ? t("将应用并提交 zf.yaml 到本地 Git","Applies and commits zf.yaml to local Git")
        : limited ? t("不修改 zf.yaml","No changes to zf.yaml") : t("未提供配置影响","Configuration impact unavailable")}</p>
      <dl>
        <dt>{labels.delivery_policy}</dt><dd>{policy === "report_only" ? t("仅报告","Report only")
          : profile.delivery_approval === "before_delivery" ? t("验收后需在 Web 批准本地合并", "Web approval required after verification and before local merge")
          : profile.delivery_approval === "automatic" ? t("自动合并到本地目标分支", "Automatic merge to the local target branch")
          : policy === "ship_candidate" ? t("交付候选版本","Deliver candidate") : policy || unknown}</dd>
        <dt>{labels.permissions}</dt>
        <dd>{permissions.length > 3 ? <details><summary>{permissions.length} {t("个角色","roles")}</summary>
          {permissions.map((item,i) => <div key={i}>{item}</div>)}</details> : permissions.join(" · ") || unknown}</dd>
        <dt>{t("需求范围","Scope")}</dt><dd>{valueList(requirement.scope) || unknown}</dd>
      </dl>
      {detail.prd_blocker && <p role="alert">{detail.prd_blocker}</p>}
      {blockers.map((item,i) => <p role="alert" key={i}>{textValue(item.message || item.reason || item.kind)} {textValue(item.fix_it)}</p>)}
      <button className="wf-link" type="button" onClick={onRaw}>{t("查看配置原文","View configuration")} ↗</button>
      <hr/><h3>{t("验收条件","Acceptance criteria")}</h3>
      {acceptance.length ? acceptance.map((item,i) => <p key={i} data-review-field={'requirement.acceptance.' + i}>{item}</p>) : <p>{unknown}</p>}
      {asRecordArray(requirement.clarification_answers).map((answer,i) => <blockquote key={i}>
        <small>{t("澄清时补充","Clarification")}</small>{textValue(answer.answer)}</blockquote>)}
      {!!constraints.length && <><h3>{t("约束","Constraints")}</h3>{constraints.map((item,i) => <p key={i}>{item}</p>)}</>}
      <h3>{t("交付物","Deliverables")}</h3>
      <div data-testid="workflow-deliverables">
        {outputs.length > 0 && <p>{outputs.join(" · ")}</p>}
        {candidate ? <p>{t("已交付到","Shipped to")} <code>{branch}</code> · <code title={commit}>{commit.slice(0, 8)}</code></p>
          : policy === "ship_candidate" ? <p>{settled
            ? t("候选版本尚无可核对的交付提交。","No confirmed delivery commit for this candidate.")
            : t("计划交付通过验证的候选版本，包含本次任务的代码变更。","Planned delivery includes the code changes in the verified candidate.")}</p>
          : !outputs.length && <p>{unknown}</p>}
      </div>
    </aside>
    <details className="wf-plan-delta" open={modified && !applied}>
      <summary>{t("方案与配置变化","Proposal and configuration changes")}{changes?.length ? ' · ' + changes.length : ''}</summary>
      {changes === null ? <p>{t("无可核对的上一版，无法比较方案。","No verified previous revision to compare.")}</p>
        : !changes.length ? <p>{t("可核对的阶段、角色、依赖和权限未改变。","No differences in the comparable plan fields.")}</p>
        : changes.map(c => <div key={JSON.stringify([c.id,c.field])} className="wf-change">
          <strong>{c.id && (names.has(c.id) ? related([c.id]) : c.id + ' · ')}{labels[c.field] || c.field}</strong>
          {c.before && <del>{c.before}</del>}{c.after && <ins>{c.after}</ins>}</div>)}
      <button type="button" className="wf-link" onClick={onRaw}>{t("查看本版原文","View this version")} ↗</button>
      {modified && <><h3>{t("本地配置差异","Local configuration diff")}</h3>
        {diff ? <pre>{diff}</pre> : emptyDiff ? <p>{comparison.changed
          ? t("文件摘要已变化。脱敏后的生效配置没有可显示的差异。", "The file digest changed. The redacted effective configuration shows no differences.")
          : t("脱敏后的生效配置没有可显示的差异。", "The redacted effective configuration shows no differences.")}</p>
          : <p>{t("配置差异不可用，请刷新后核对。","Diff unavailable. Refresh before approving.")}</p>}</>}
    </details>
  </div>;
}

export function WorkflowPlanActions({ detail, disabled, busy, onStart, onAdjust, children, testId = "workflow-start" }: {
  detail: WorkflowRequestDetail; disabled: boolean; busy: boolean;
  onStart: () => void; onAdjust?: () => void; children?: ReactNode; testId?: string;
}) {
  const t = usePlanText();
  const modified = detail.proposal.change_mode === "config_change";
  const applied = detail.lifecycle.config_applied === true;
  return <div className="wf-launch">
    <div>{onAdjust && ["IssueFlow", "PrdFlow"].includes(textValue(detail.proposal.flow_family))
        && asRecord(detail.proposal.completion_profile).delivery_policy === "report_only" &&
        <strong data-testid="workflow-report-only">{t("仅报告，不合入应用改动", "Report only. No application changes will be merged.")} · </strong>}
      {asRecord(detail.proposal.completion_profile).delivery_approval === "before_delivery" &&
        <strong>{t("启动后，合并还需另行批准", "Merge requires separate approval after startup")} · </strong>}
      <strong>{t("版本","Revision")} {String(detail.result.revision || "—")}</strong>
      <small>{detail.prd_blocker || (modified
        ? applied ? t("配置已提交，工作流未提交","Config committed, workflow not submitted")
          : t("将提交 zf.yaml 到本地 Git","Commits zf.yaml to local Git")
        : detail.proposal.change_mode === "run_parameters_only" ? t("仅提交运行参数","Run parameters only") : "")}</small>
    </div>
    <div className="wf-launch-buttons">
      {children}
      {onAdjust && <button type="button" data-workflow-agent-trigger onClick={onAdjust}>{t("请 Agent 调整","Ask Agent to revise")}</button>}
      <button type="button" className="primary" data-testid={testId}
        disabled={disabled || busy || !workflowStartActions(detail).length} onClick={onStart}>
        <Play size={13}/>{modified ? t("批准配置变更并启动","Approve config and start") : t("批准并启动","Approve and start")}
      </button>
    </div>
  </div>;
}
