import { WorkflowDeliveryReview } from "./WorkflowDeliveryReview";
import { useUiPreferences } from "../../app/UiPreferences";
import { Layers, ChevronDown, Ellipsis, Maximize, Maximize2, Minimize2, Moon, Sun, ArrowLeft, CircleAlert, CircleDot, Clock3, Coins, Files, History, Info, ListChecks, Network, RefreshCw, Users, X } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { clarifyWorkflowRequest, prepareWorkflowProposal } from "../../api/client";
import type { ActionResponse, RecentEvent, Snapshot } from "../../api/types";
import type { ProjectionKind } from "../../app/sharedTypes";
import { asRecord, asRecordArray, asStringArray, textValue } from "../../app/shared";
import { WorkflowEmpty } from "./WorkflowProposalParts";
import { reviewablePreview } from "./workflowReviewModel";
import { WorkflowPreviewReview } from "./WorkflowPreviewReview";
import { WorkflowClarificationPanel } from "./WorkflowClarificationPanel";
import { WorkflowProposalDetail } from "./WorkflowProposalDetail";
import { useWorkflowRequests } from "./useWorkflowRequests";
import { startWorkflow, workflowRecoveryPayload, workflowStartActions } from "./workflowStartModel";
import { WorkflowWaits } from "./WorkflowWaits";
import { WorkflowExecutionPlan, WorkflowPlanActions, usePlanText } from "./WorkflowExecutionPlan";
import { executionState, sameWorkflowVersion, type StageQuote } from "./executionPlanModel";
import { defaultQuery, duration, metrics, statusInfo } from "./workflowIndexModel";
import { WorkflowRunPanels } from "./WorkflowRunPanels";
import "./workflowGraph.css";
import "./workflowDetails.css";
import "./workflowIntake.css";
import { preparationFeedback } from "./workflowProposalModel";
const CandidateReaderRetry = lazy(() => import("./CandidateReaderRetry"));
const CandidateRecoveryReview = lazy(() => import("./CandidateRecoveryReview"));
const loadStudio = () => import("./WorkflowStudio");
const WorkflowStudio = lazy(loadStudio);
const WorkflowIndex = lazy(() => import("./WorkflowIndex"));
type Section = "plan" | "graph" | "activity" | "artifacts";
const WorkflowGraphWorkbench = lazy(() => import("./WorkflowGraphWorkbench"));

const deliveryEvents = new Set(["run.goal.completion.blocked", "run.delivery.blocked", "run.delivery.failed",
  "run.delivery.approved", "run.delivery.reviewed", "run.delivery.settled"]);

function useDeliveryCheckpointKey(events: RecentEvent[], project: string, request: string, run: string, phase: string) {
  // A gate can change while the run stays in "waiting". Only invalidate the scoped GET.
  const signal = run && events.find(({ id, type, payload }) =>
    id && deliveryEvents.has(type) && payload && (payload.run_id || payload.workflow_run_id)
    && (!payload.run_id || payload.run_id === run)
    && (!payload.workflow_run_id || payload.workflow_run_id === run)
    && (!payload.project_id || payload.project_id === project)
    && (!payload.request_id || payload.request_id === request))?.id;
  // Eviction from the recent event window is not a new checkpoint.
  const [lastSignal, setLastSignal] = useState(signal);
  useEffect(() => { if (signal) setLastSignal(signal); }, [signal]);
  return JSON.stringify([phase, signal || lastSignal]);
}

interface WorkflowProposalPageProps {
  snapshot: Snapshot | null;
  onOpenPage: (page: "issues" | "features" | "workflows" | "chat") => void;
  onSelectTask: (id: string) => void;
  actionReady: boolean;
  actionState: string;
  onAction: (
    action: string,
    payload: Record<string, unknown>,
  ) => Promise<ActionResponse>;
  onOpenProjection: (kind: ProjectionKind, id: string) => void;
  projectId: string;
  recentEvents?: RecentEvent[];
  liveState?: string;
}

export function WorkflowProposalPage(props: WorkflowProposalPageProps) {
  return <WorkflowProposalWorkbench key={props.projectId} {...props} />;
}

function WorkflowProposalWorkbench({
  actionReady: canAct,
  actionState,
  onAction,
  onOpenProjection,
  projectId,
  snapshot, onOpenPage, onSelectTask,
  recentEvents = [],
  liveState = "",
}: WorkflowProposalPageProps) {
  const { t: uiText, updatePreferences } = useUiPreferences();
  const t = usePlanText();
  const [stageQuote, setStageQuote] = useState<StageQuote | null>(null);
  const [query, setQuery] = useState(defaultQuery);
  const [view, setView] = useState<Section | null>(() => {
    const query = new URLSearchParams(location.search);
    const section = query.get("section");
    if (section === "plan") return "plan";
    if (query.has("graph") || query.has("node")) return "graph";
    return section === "activity" || section === "artifacts" ? section : null;
  });
  const [legacy, setLegacy] = useState(() => {
    const q = new URLSearchParams(location.search);
    return !["studio","stages","attempts"].includes(q.get("graph") || "") && (q.has("graph") || q.has("node") && !q.has("section"));
  });
  const [taskCount, setTaskCount] = useState(0);
  const [focus, setFocus] = useState(true);
  const [reviewStatus, setReviewStatus] = useState("");
  const [busyAction, setBusyAction] = useState("");
  const [feedback, setFeedback] = useState<ActionResponse | null>(null);
  const [receipt, setReceipt] = useState("");
  const [agentOpen, setAgentOpen] = useState(false);
  const [agentAnchor, setAgentAnchor] = useState<HTMLDivElement | null>(null);
  const [panel, setPanel] = useState<"review" | "raw" | null>(null);
  const [goalExpanded, setGoalExpanded] = useState(false);
  const reviewBusy = useRef(false);
  const [fromList, setFromList] = useState("");
  const { requests, selectedId, setSelectedId, detail, loading, error, detailStale, loadRequests, loadDetail, recheckForStart, snapshotGraph }
    = useWorkflowRequests(projectId, reviewBusy, fromList);
  const actionReady = canAct && !detailStale;
  // Start the task read before chunk downloads occupy every HTTP connection.
  useEffect(() => {
    if (fromList && fromList === selectedId) void loadStudio().catch(() => {});
  }, [fromList, selectedId]);
  const pageRoot = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const element = pageRoot.current;
    if (!element) return;
    let frame = 0;
    const resize = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const top = element.getBoundingClientRect().top;
        const bottom = Math.min(window.innerHeight - 12, element.parentElement?.getBoundingClientRect().bottom ?? window.innerHeight);
        const height = Math.max(0, bottom - top);
        element.style.setProperty("--workflow-page-height", `${height}px`);
      });
    };
    const observer = new ResizeObserver(resize);
    if (element.parentElement) observer.observe(element.parentElement);
    const workspace = element.closest(".workspace");
    if (workspace) observer.observe(workspace);
    window.addEventListener("resize", resize); resize();
    return () => { observer.disconnect(); window.removeEventListener("resize", resize); cancelAnimationFrame(frame); };
  }, [selectedId]);
  const actionSelection = useRef(selectedId);
  actionSelection.current = selectedId;
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => { setBusyAction(""); setFeedback(null); setGoalExpanded(false); }, [selectedId]);

  async function execute(
    action:
      | "workflow-submit"
      | "workflow-reject"
      | "workflow-config-apply"
      | "workflow-cancel"
      | "run-pause"
      | "run-resume"
      | "run-cancel",
    payload: Record<string, unknown>,
  ) {
    if (busyAction || !detail || payload.request_id !== selectedId) return;
    const requestId = selectedId;
    const current = () => mounted.current && actionSelection.current === requestId;
    setBusyAction(action);
    setFeedback(null);
    try {
      const result = await onAction(action, payload);
      if (!current()) return;
      setFeedback(result);
      await loadRequests();
      await loadDetail();
    } catch (reason) {
      if (!current()) return;
      setFeedback({
        ok: false,
        status: "failed",
        action,
        reason: reason instanceof Error ? reason.message : String(reason),
      });
      if (action === "workflow-submit") {
        await loadRequests();
        await loadDetail();
      }
    } finally {
      if (current()) setBusyAction("");
    }
  }

  async function start() {
    if (!detail || busyAction || reviewBusy.current || !actionReady || submitted || error) return;
    const requestId = selectedId;
    const isCurrent = () => mounted.current && actionSelection.current === requestId;
    reviewBusy.current = true;
    setBusyAction("workflow-start"); setFeedback(null);
    let applied = false;
    try {
      const latest = await recheckForStart();
      if (!isCurrent()) return;
      if (latest.prd_blocker || !sameWorkflowVersion(detail, latest)) {
        throw new Error(latest.prd_blocker || t("方案已更新，请重新审阅。","Proposal changed. Refresh and review before submitting."));
      }
      const result = await startWorkflow(latest, onAction, () => { applied = true; });
      if (!isCurrent()) return;
      if (result.ok) setReceipt(receiptKey);
      setFeedback(!result.ok && applied ? { ...result, reason:
        t("配置已提交，工作流未提交","Config committed, workflow not submitted") + " · " + (result.reason || result.status) } : result);
    } catch (reason) {
      if (isCurrent()) setFeedback({ ok: false, status: "failed", action: "workflow-submit",
        reason: (applied ? t("配置已提交，请刷新确认工作流状态。","Config committed. Refresh to check workflow status. ") : "") + String(reason) });
    } finally {
      if (isCurrent()) {
        reviewBusy.current = false; setBusyAction("");
        await loadRequests(); await loadDetail();
      }
    }
  }

  async function executeRequestTransition(
    action: "workflow-clarify" | "workflow-prepare",
    payload: Record<string, unknown>,
  ) {
    if (busyAction || !detail || payload.request_id !== selectedId) return;
    const requestId = selectedId;
    const current = () => mounted.current && actionSelection.current === requestId;
    setBusyAction(action);
    setFeedback(null);
    try {
      let result = action === "workflow-clarify"
        ? await clarifyWorkflowRequest(projectId, payload)
        : await prepareWorkflowProposal(projectId, payload);
      if (
        current()
        && action === "workflow-clarify"
        && result.ok === true
        && textValue(result.status) === "ready"
      ) {
        setBusyAction("workflow-prepare");
        result = await prepareWorkflowProposal(projectId, {
          request_id: payload.request_id,
          intake_ref: payload.intake_ref,
          kind: payload.kind,
          expected_revision: asRecord(result.result).revision,
          expected_requirement_digest: asRecord(result.result).requirement_spec_digest,
          allow_missing_env: true,
        });
      }
      if (!current()) return;
      // An empty graph deep link must not pin the operator to the graph after answering.
      if (intake && action === "workflow-clarify" && result.ok && result.status !== "clarifying") {
        setView(null);
        const url = new URL(location.href);
        url.searchParams.delete("graph");
        url.searchParams.delete("section");
        history.replaceState(null, "", url);
      }
      if (revisionAllowed && action === "workflow-clarify" && result.ok) changeView("plan");
      setFeedback(workflowRequestFeedback(action, result, t));
      await loadRequests();
      await loadDetail();
    } catch (reason) {
      if (!current()) return;
      setFeedback({
        ok: false,
        status: "failed",
        action,
        reason: reason instanceof Error ? reason.message : String(reason),
      });
    } finally {
      if (current()) setBusyAction("");
    }
  }

  const current = detail?.result;
  const needsAnswers = current?.status === "clarifying";
  const preparationFailed = ["preparation_failed", "preparation_blocked"].includes(textValue(current?.status));
  const effectiveConfig = asRecord(detail?.artifacts.effective_config);
  const yaml = textValue(effectiveConfig.yaml);
  const receiptKey = JSON.stringify([selectedId, current?.revision, current?.proposal_digest]);
  const projected = detail ? executionState(detail) : "unknown";
  const phase = receipt === receiptKey && projected === "review" ? "submitted" : projected;
  const recovery = detail && workflowRecoveryPayload(detail);
  const exitCode = detail?.lifecycle.runtime_start_exit_code;
  const resources = asStringArray(detail?.lifecycle.runtime_start_resources);
  const holders = asStringArray(detail?.lifecycle.runtime_start_holder_pids);
  const submitted = Boolean(detail?.lifecycle.submitted || detail?.links.run_id || current?.run_id
    || ["submitted", "running", "recovering", "waiting_human", "waiting", "paused", "completed", "failed", "cancelled"].includes(phase));
  const revisionAllowed = current?.status === "rejected" && !submitted && !detail?.prd_blocker
    && !!detail?.links.intake_ref && !!current.requirement_spec_digest && Number(current.revision) > 0
    && current.revision === detail.requirement.revision;
  const repairScope = preparationFailed && !!detail && reviewablePreview(detail);
  const ready = repairScope || current?.status === "proposed" || (current?.status === "ready" && !!detail?.proposal.approval_status);
  const completedGraph = detail?.links.run_id && asRecordArray(asRecord(detail.proposal.stage_graph).nodes).length;
  const section = view ?? (receipt === receiptKey ? "plan" : phase === "completed" ? (completedGraph ? "graph" : "artifacts") : ready ? "plan"
    : phase === "failed" && detail?.links.run_id ? "activity"
    : ["failed", "cancelled"].includes(phase) ? "plan" : "graph");
  // A background transition must not replace the section the operator is reading.
  useEffect(() => {
    if (!view && detail && (ready || submitted)) setView(section);
  }, [view, detail, ready, submitted, section]);
  const superseded = feedback && ["workflow-clarify", "workflow-prepare"].includes(feedback.action)
    && ["synthesis_queued", "synthesis_running"].includes(feedback.status) && phase !== "preparing";
  const phases: Record<string,string> = {
    submitted: t("已提交，等待运行","Submitted · waiting for run"),
    running: t("运行中","Running"), paused: t("已暂停","Paused"),
    recovering: t("正在恢复","Recovering"), waiting: t("等待执行","Waiting for execution"),
    waiting_human: t("等待人工决策", "Waiting for your input"),
    completed: t("已完成","Completed"), failed: t("失败","Failed"), cancelled: t("已取消","Cancelled"),
    blocked: t("已阻塞","Blocked"), preparing: t("正在准备执行方案","Preparing execution plan"),
  };
  const phaseTitle = (["running", "recovering", "waiting_human", "paused"].includes(phase) ? phases[phase] : reviewStatus)
    || phases[phase] || statusInfo(textValue(current?.status), t).label;
  function changeView(next: Section) {
    if (reviewBusy.current) return;
    setPanel(null); setAgentOpen(false); setView(next);
    const url = new URL(location.href);
    if (next === "graph") {
      url.searchParams.delete("section");
      url.searchParams.set("graph", runId && !legacy ? "studio" : "workflow");
    } else {
      url.searchParams.set("section", next);
      url.searchParams.delete("graph"); url.searchParams.delete("node");
    }
    history.replaceState(null, "", url);
  }
  function openRaw() {
    if (reviewBusy.current) return;
    setAgentOpen(false); setPanel("raw");
  }
  const preview = !detail && !!snapshotGraph;
  const objective = textValue(detail?.requirement.objective) || textValue(current?.objective)
    || (preview ? textValue(requests.find(item => item.request_id === selectedId)?.objective) : "");
  const title = goalTitle(objective);
  const longObjective = objective.length > 72 && title !== objective;
  const displayedObjective = longObjective && !goalExpanded ? title : objective;
  const acceptance = asStringArray(detail?.requirement.acceptance);
  const boundTask = textValue(current?.task_id) || (preview ? snapshotGraph.root : "");
  const sourceTask = new URLSearchParams(location.search).get("task") || "";
  const runId = textValue(detail?.links.run_id || current?.run_id) || (preview ? snapshotGraph.graph.scope.run_id : "");
  const checkpointKey = useDeliveryCheckpointKey(recentEvents, projectId, selectedId, runId, phase);
  const revision = Number(current?.revision ?? snapshotGraph?.graph.scope.revision);
  const digest = textValue(current?.proposal_digest ?? snapshotGraph?.graph.scope.proposal_digest);
  const loopUrl = new URLSearchParams({ project: projectId, page: "behavior-loop", request: selectedId, workflow_section: section,
    ...(boundTask ? { task: boundTask } : {}), ...(runId ? { expected_run: runId } : {}) });

  function selectRequest(id: string, run = "") {
    if (reviewBusy.current || busyAction) return;
    const keepGraph = Boolean(id && selectedId && new URL(location.href).searchParams.has("graph"));
    setLegacy(false);
    setView(keepGraph ? "graph" : null);
    setStageQuote(null); setPanel(null); setAgentOpen(false); setFeedback(null); setReviewStatus("");
    const openCanvas = !!id && !selectedId && (!!run || loading);
    setFromList(openCanvas ? id : "");
    setSelectedId(id);
    const url = new URL(location.href);
    for (const key of ["request", "expected_run", "task", "node", "graph", "section"]) url.searchParams.delete(key);
    if (id) url.searchParams.set("request", id);
    if (run) url.searchParams.set("expected_run", run);
    if (keepGraph) url.searchParams.set("graph", "studio");
    history.replaceState(null, "", url);
    if (id && id === selectedId) void loadDetail(true, "review");
  }

  const studio = !!runId && (preview || !!current) && !legacy && !ready && (section === "plan" || section === "graph");
  useEffect(() => {
    if (!studio || panel || agentOpen) return;
    function key(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing ||
          (event.target as HTMLElement).closest("input,textarea,select,dialog,[contenteditable]") || document.querySelector("dialog[open]")) return;
      if (event.key.toLowerCase() === "f") setFocus(value => !value);
      if (event.key === "Escape" && !document.fullscreenElement && !document.querySelector(".ws-pop, .ws-head details[open]") && innerWidth > 810) setFocus(false);
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [studio, panel, agentOpen]);
  function switchGraph(old: boolean) {
    if (busyAction) return;
    setLegacy(old); setPanel(null); setView("graph"); setAgentOpen(false);
    const url = new URL(location.href);
    url.searchParams.delete("node"); url.searchParams.delete("section");
    url.searchParams.set("graph",old ? "workflow" : "studio");
    history.replaceState(null,"",url);
  }
  if (!selectedId) return <Suspense fallback={<WorkflowEmpty title={uiText("Loading workflows")} />}>
    <WorkflowIndex project={projectId} requests={requests} snapshot={snapshot} error={error} loading={loading}
      query={query} update={setQuery} open={selectRequest} refresh={() => void loadRequests()}
      onOpenPage={onOpenPage} onSelectTask={onSelectTask} />
  </Suspense>;

  const observed = metrics(requests.find(item => item.request_id === selectedId && runId && item.run_id === runId));
  const params = new URLSearchParams(location.search);
  const intake = (phase === "clarifying" || phase === "preparing") && !submitted && !yaml
    && !asRecordArray(asRecord(detail?.proposal.stage_graph).nodes).length
    && !params.has("node") && (!params.has("graph") || params.get("graph") === "workflow");
  const showIntake = intake && section !== "activity" && section !== "artifacts";
  const clarification = detail && <WorkflowClarificationPanel
    key={JSON.stringify([selectedId, detail.requirement.revision, current?.requirement_spec_digest])}
    detail={detail} focused={intake} actionReady={actionReady && !(revisionAllowed && error)} actionState={actionState} busyAction={busyAction}
    onClarify={payload => void executeRequestTransition("workflow-clarify", payload)}
    onPrepare={payload => void executeRequestTransition("workflow-prepare", payload)} />;
  const sections = [
    ["graph", Network, t("执行图", "Execution graph")],
    ["plan", ListChecks, t("执行方案", "Execution plan")],
    ["activity", History, t("运行记录", "Activity")],
    ["artifacts", Files, t("产物", "Artifacts")],
  ] as const;
  const executionPlan = detail && (
<main className="wf-review-scroll">
          <WorkflowExecutionPlan detail={detail} key={String(current?.proposal_digest)} onRaw={openRaw} onGraph={() => changeView("graph")}
            onQuote={!busyAction && actionReady && !panel && !detail.prd_blocker ? quote => { setStageQuote(quote); setAgentOpen(true); } : undefined} />
          {!panel && <>
            {!submitted && ready ? <WorkflowPlanActions detail={detail} busy={!!busyAction}
              disabled={!actionReady || !!error} onStart={() => void start()}
              onAdjust={actionReady && !detail.prd_blocker && (!busyAction || busyAction === "preview-review") ? () => setAgentOpen(!agentOpen) : undefined}/>
              : <div className="wf-plan-outcome">
                <strong>{phaseTitle} · {selectedId}</strong>
                {actionReady && submitted && yaml && <button type="button" data-workflow-agent-trigger onClick={() => setAgentOpen(!agentOpen)}>{t("询问 Agent","Ask Agent")}</button>}
              </div>}
            <div ref={setAgentAnchor} className="wf-inline-agent" />
          </>}
        </main>
  );
  return <div ref={pageRoot} className={`workflow-proposal-page workflow-graph-page${studio?" ws-page":""}${studio&&focus?" ws-focus":""}`} data-testid="workflow-proposal-page">
    {studio ? <header className="ws-head">
      <button disabled={!!busyAction} onClick={()=>selectRequest("")} title={t("工作流","Workflows")}><img alt="ZaoFu" src="/assets/zaofu-steed-48.png"/><span>{t("工作流","Workflows")}</span><ChevronDown size={13}/></button>
      <div className="ws-heading" role="region" aria-label={uiText("Goal context")}>
        <div><label title={objective}><b>{displayedObjective || selectedId}</b><ChevronDown size={14}/>
          <select value={selectedId} aria-label={uiText("Select workflow")} onChange={e=>selectRequest(e.target.value)} disabled={!!busyAction}>
            {requests.map(r=><option key={textValue(r.request_id)} value={textValue(r.request_id)}>{textValue(r.objective)||textValue(r.request_id)} · R{textValue(r.revision)}</option>)}
          </select></label>
          <small data-phase={phase}>{preview ? t("任务快照", "Task snapshot") : phaseTitle}</small></div>
        <div className="ws-metrics">
          <span>{[textValue(current?.kind).toUpperCase(), current?.revision != null && "R" + current.revision].filter(Boolean).join(" · ")}</span>
          <span title={t("历时","Elapsed")}><Clock3/>{duration(observed.elapsed)}</span>
          {!!taskCount && <span><Layers/>{taskCount} {t("项任务", taskCount === 1 ? "task" : "tasks")}</span>}
          <span><Users/>{observed.agents ?? "—"} {t("位 Agent", observed.agents === 1 ? "Agent" : "Agents")}</span>
          {boundTask&&<button onClick={()=>onSelectTask(boundTask)}>{boundTask}</button>}</div>
      </div>
      <nav>{sections.map(([id,Icon,label])=><button key={id} aria-pressed={section===id} disabled={preview || !!busyAction}
        data-testid={"workflow-plan-"+id} onClick={()=>changeView(id)}><Icon/>{id==="plan"?t("执行计划","Plan"):label}</button>)}</nav>
      <div className="ws-actions">
        <button title={t("切换外观","Toggle theme")} onClick={()=>updatePreferences({theme:document.documentElement.dataset.theme==="dark"?"light":"dark"})}><Sun/><Moon/></button>
        <details onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))e.currentTarget.open=false;}}>
          <summary title={t("更多","More")}><Ellipsis/></summary>
          <div onClick={e=>{e.currentTarget.closest("details")!.open=false;}}>
            <button disabled={preview || !!busyAction} onClick={()=>setPanel("review")}>{uiText("Run Controls")}</button>
            <button disabled={preview || !!busyAction} onClick={openRaw}>{t("配置原文","Raw YAML")}</button>
            <button disabled={preview || !!busyAction} onClick={()=>switchGraph(true)}>{t("结构与角色","Structure and roles")}</button>
            <button onClick={()=>{void loadRequests();void loadDetail(true, "review");}}>{uiText("Refresh workflows")}</button>
          </div>
        </details>
        <button title={t("专注模式 · F","Focus mode · F")} onClick={()=>setFocus(!focus)}>{focus?<Minimize2/>:<Maximize2/>}</button>
        {document.fullscreenEnabled&&<button title={t("全屏","Full screen")} onClick={()=>void (document.fullscreenElement?document.exitFullscreen():document.documentElement.requestFullscreen()).catch(()=>setFocus(true))}><Maximize/></button>}
      </div>
    </header> : <header className={`workflow-proposal-toolbar${intake ? " wf-intake-toolbar" : ""}`}>
      <button className="wfr-back" disabled={!!busyAction} onClick={() => selectRequest("")}>
        <ArrowLeft size={15}/>{t("工作流", "Workflows")}
      </button>
      <span className="wfr-slash">/</span>
      {requests.length <= 1 && !error && <code title={selectedId}>{selectedId}</code>}
      {(requests.length > 1 || (requests.length > 0 && error)) && <label className="workflow-selector">
        <select aria-label={uiText("Select workflow")} value={error && !detail ? "" : selectedId} disabled={Boolean(busyAction)} onChange={e => selectRequest(e.target.value)}>
          {error && !detail && <option value="" disabled>{uiText("Choose a workflow")}</option>}
          {requests.map(item => <option key={textValue(item.request_id)} value={textValue(item.request_id)}>{textValue(item.request_id)} · {textValue(item.selected_flow_family) || textValue(item.kind).toUpperCase()} · {statusInfo(textValue(item.activity_phase) || textValue(item.status), t).label} · R{textValue(item.revision)}</option>)}
        </select>
      </label>}
      {intake && <div className="wf-intake-tools">
        <button disabled={!!busyAction} onClick={() => changeView(showIntake ? "activity" : "graph")}>
          {showIntake ? <History size={15}/> : <ArrowLeft size={15}/>}
          {showIntake ? t("活动记录", "Activity") : needsAnswers ? uiText("Answer Questions") : t("返回", "Back")}
        </button>
        <button aria-pressed={panel === "review"} disabled={!!busyAction}
          onClick={() => setPanel(panel === "review" ? null : "review")}>
          <Info size={15}/>{t("详情", "Details")}
        </button>
      </div>}
      {needsAnswers && !intake && <button className="icon-button" type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("review")}>{uiText("Answer Questions")}</button>}
      {(!intake || error) && <button aria-label={uiText("Refresh workflows")} className="icon-button" type="button" disabled={Boolean(busyAction)} onClick={() => { void loadRequests(); void loadDetail(true, "review"); }}><RefreshCw size={16} /></button>}
    </header>}
    {!studio && detail && !intake && <section className="workflow-goal-context" aria-label={uiText("Goal context")}>
      <div className="wfr-summary">
        <div className="wfr-heading">
          <h2>{displayedObjective || t("目标尚未确认", "Goal not confirmed")}</h2>
          <span data-phase={phase}>{phaseTitle}</span>
          {longObjective && <button className="workflow-goal-toggle" type="button" aria-expanded={goalExpanded}
            onClick={() => setGoalExpanded(value => !value)}>{goalExpanded ? uiText("Collapse goal") : uiText("Expand goal")}</button>}
        </div>
        <div className="wfr-meta">
          {boundTask ? <button onClick={() => onSelectTask(boundTask)}><CircleDot size={13}/>{boundTask}</button>
            : <span>{t("任务未绑定", "No task linked")}</span>}
          {runId ? <>
            <span><Users size={14}/>{observed.agents ?? "—"} {t("位 Agent", "Agents")}</span>
            <span><Clock3 size={13}/>{duration(observed.elapsed)}</span>
            <span><Coins size={14}/>{observed.tokens?.toLocaleString() ?? "—"} Tokens</span>
          </> : <span>{submitted ? t("等待运行记录","Waiting for run record") : t("尚未启动","Not started")}</span>}
          {sourceTask && sourceTask !== boundTask && <span>{t("来源任务", "Source task")} · {sourceTask} {uiText("Link unconfirmed")}</span>}
        </div>
      </div>
      <div className="workflow-goal-meta">
        {runId && <span>{uiText("Run ·")} {runId}</span>}
        {acceptance.length > 0 && <details><summary>{uiText("Acceptance criteria ·")} {acceptance.length}</summary><ul>{acceptance.map((item, index) => <li key={index}>{item}</li>)}</ul></details>}
        {runId && <a href={`/?${loopUrl}`}>{t("查看循环时间线", "View loop timeline")} ↗</a>}</div>
    </section>}
    {runId && <WorkflowWaits inline projectId={projectId} waits={detail?.workflow_waits?.filter(wait => wait.run_id === runId)} />}
    {runId && detail?.candidate_reader_retry?.run_id === runId && <Suspense fallback={null}>
      <CandidateReaderRetry key={[projectId, selectedId, runId, detail.candidate_reader_retry.failure_event_id].join("/")}
        projectId={projectId} requestId={selectedId} retry={detail.candidate_reader_retry}
        disabled={!actionReady || Boolean(error || busyAction)} onAction={onAction}
        onRefresh={async () => { await loadDetail(); await loadRequests(); }} />
    </Suspense>}
    {runId && detail?.candidate_recovery?.status && <Suspense fallback={null}>
      <CandidateRecoveryReview key={[projectId, runId, detail.candidate_recovery.plan_id, detail.candidate_recovery.revision].join("/")}
        plan={detail.candidate_recovery} disabled={!actionReady || Boolean(error || busyAction)}
        onAction={onAction} onRefresh={async () => { await loadDetail(); await loadRequests(); }} />
    </Suspense>}
    {detail && runId && <WorkflowDeliveryReview key={projectId + runId} projectId={projectId} runId={runId} actionReady={actionReady} checkpointKey={checkpointKey} onStatus={setReviewStatus} />}
    {error && <div className="workflow-proposal-notice tone-error" role="alert">{error}</div>}
    {phase === "blocked" && detail?.lifecycle.runtime_start_failed === true &&
      <div className="workflow-proposal-notice tone-error wf-start-failure" role="alert" data-testid="workflow-runtime-start-failure">
        <CircleAlert size={16} aria-hidden="true" />
        <strong>{t("运行环境启动失败", "Runtime failed to start")}</strong>
        <span>{t("审批已保留", "Approval saved")} · {selectedId}</span>
        {resources.length > 0 ? <span>{t("资源被占用", "Resource in use")} · {resources.join(", ")}
          {holders.length > 0 && " · PID " + holders.join(", ")} · {t("请项目负责人确认资源已释放。", "Project owner should confirm the resource is free.")}</span>
          : <span>{typeof exitCode === "number" && Number.isInteger(exitCode) &&
              <strong>{t("退出码", "Exit code")} {exitCode} · </strong>}
            {t("请项目负责人检查项目状态目录下的启动日志", "The project owner should check the startup log in the project state directory at")} <code>logs/workflow-runtime-start.log</code>
            {t("，并修复运行环境。", " and repair the runtime environment.")}</span>}
        <span>{recovery
          ? t("恢复后重试原请求，无需重新审批配置。", "Once ready, retry the original request with the saved approval.")
          : t("暂时无法重试，请刷新并核对原请求。", "Retry unavailable. Refresh and review the original request.")}</span>
        {recovery && <button type="button" className="icon-button" disabled={!actionReady || !!busyAction || !!error}
          onClick={() => void execute("workflow-submit", recovery)}>{t("重试原请求", "Retry original request")}</button>}
      </div>}
    {revisionAllowed && <div className="workflow-proposal-notice">
      <button type="button" className="icon-button" disabled={!actionReady || !!error || !!busyAction}
        onClick={() => setPanel("review")}>{t("修订原请求", "Revise request")}</button>
      <span>{t("新方案仍需单独审批，保存不会启动工作流。", "Saving prepares a new preview for approval. It does not start a run.")}</span>
    </div>}
    {preparationFailed && <div className="workflow-proposal-notice tone-error" role="alert" data-testid="workflow-preparation-failure">
      <strong>{current?.status === "preparation_blocked" ? uiText("Workflow preparation blocked") : uiText("Workflow preparation failed")}</strong>
      <span>{repairScope
        ? t("验证命令超出任务范围。请在执行计划中让 Agent 移除新增的越界检查，再审批新版本。", "A check exceeds the task scope. In Execution plan, ask the agent to remove the added check, then review the new revision.")
        : uiText("Review the failure and retry preparation before starting this workflow.")}</span>
      <button type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("review")}>{uiText("Review preparation")}</button>
    </div>}
    {feedback && !superseded && <div className={`workflow-proposal-notice ${feedback.ok ? "tone-ok" : "tone-error"}`} data-testid="workflow-proposal-feedback"><strong>{feedback.status}</strong><span>{feedback.reason || decisionFeedback(feedback)}</span></div>}
    {!studio && detail && !intake && <nav className="wf-plan-nav wfr-nav" aria-label={t("工作流详情", "Workflow details")}>
      {sections.map(([id, Icon, label]) =>
        <button key={id} aria-pressed={section === id} disabled={!!busyAction}
          data-testid={"workflow-plan-" + id} onClick={() => changeView(id)}><Icon size={15}/>{label}</button>)}
      {runId && legacy && <button onClick={()=>switchGraph(false)}>{t("执行画布","Execution canvas")}</button>}
      {section !== "graph" && <button aria-label={uiText("Raw")} aria-pressed={panel === "raw"}
        disabled={!!busyAction} onClick={openRaw}>{t("配置原文", "Raw YAML")}</button>}
      <button aria-pressed={panel === "review"} disabled={!!busyAction} onClick={() => setPanel(panel === "review" ? null : "review")}>
        {submitted ? uiText("Run Controls") : t("详情", "Details")}</button>
    </nav>}
    {!detail && !preview ? !error && <WorkflowEmpty title={uiText(loading ? "Loading workflows" : "Loading workflow")} /> :
      <WorkflowPreviewReview key={`${projectId}:${selectedId}`} detail={detail} projectId={projectId} disabled={!detail || !actionReady || !!detail.prd_blocker} stageQuote={stageQuote}
        anchor={agentAnchor} open={agentOpen} onOpen={() => setAgentOpen(true)} onClose={() => setAgentOpen(false)}
        onBusy={busy => { reviewBusy.current = busy; setBusyAction(current => busy ? "preview-review" : current === "preview-review" ? "" : current); }}
        onRefresh={async () => { await loadRequests(); await loadDetail(); }}>
      <div className={`workflow-graph-layout${intake ? " wf-intake-layout" : ""}${panel ? " has-panel" : ""}`}>
        {detail && intake && <main className="wf-intake-scroll" hidden={!showIntake}>
          <div className="wf-intake-content">
            <header aria-label={uiText("Goal context")}>
              <div className="wf-intake-status" role="status">
                <span>{!needsAnswers ? phases.preparing : detail.input_confirmation
                  ? t("等待你确认", "Awaiting confirmation") : t("等待你回答", "Awaiting your input")}</span>
                {current?.revision != null && <small>{uiText("Revision")} {textValue(current.revision)}</small>}
                {boundTask && <button onClick={() => onSelectTask(boundTask)}>{boundTask}</button>}
                {sourceTask && sourceTask !== boundTask && <small>{sourceTask} · {uiText("Link unconfirmed")}</small>}
              </div>
              <h2>{title || t("目标尚未确认", "Goal not confirmed")}</h2>
            </header>
            {needsAnswers ? clarification : <p className="wf-intake-pending">
              {t("方案准备好后会自动显示，你可以先查看活动记录。", "The plan will appear here when ready. You can check Activity for updates.")}
            </p>}
          </div>
        </main>}
        {showIntake ? null : detail && (section === "activity" || section === "artifacts") ? <main className="wf-review-scroll">
          <WorkflowRunPanels key={section} detail={detail} activity={section === "activity"}
            onRaw={openRaw} onOpenRun={id => onOpenProjection("run", id)} />
        </main> : studio ? <main className="workflow-graph-main">
          <Suspense fallback={<p>{uiText("Loading graph…")}</p>}>
            <WorkflowStudio key={JSON.stringify([projectId,selectedId,runId,revision,digest])}
              project={projectId} request={selectedId} run={runId} revision={revision} digest={digest}
              taskCanvas={snapshotGraph?.graph} previewExpired={snapshotGraph?.expired} awaitingDetail={preview}
              count={setTaskCount} root={boundTask} observed={observed} recent={recentEvents} live={liveState} plan={section==="plan"}
              phase={phase} reloadDetail={loadDetail}
              switchPlan={enabled=>changeView(enabled?"plan":"graph")} legacy={()=>switchGraph(true)}>
              {executionPlan}
            </WorkflowStudio>
          </Suspense>
        </main> : !detail ? null : section === "plan" ? executionPlan : <main className="workflow-graph-main">
          <Suspense fallback={<p>{uiText("Loading graph…")}</p>}>
            <WorkflowGraphWorkbench key={`${projectId}:${selectedId}`} projectId={projectId} requestId={selectedId}
              revision={`${detail.result?.revision}:${detail.result?.proposal_digest}`} goalObjective={objective}
              observations={observed} observedRun={runId}
              recentEvents={recentEvents} liveState={liveState} reloadDetail={loadDetail}
              inspectingProposal={panel === "raw" && !submitted} onOpenRaw={openRaw} />
          </Suspense>
        </main>}
        {detail && panel && <aside className="workflow-review-drawer" aria-label={panel === "raw" ? uiText("Raw YAML") : uiText("Workflow Details")}>
          <header><div><h3>{panel === "raw" ? uiText("Raw YAML") : uiText("Workflow Details")}</h3><small>{uiText("Revision")} {textValue(current?.revision)} · {submitted ? uiText("Run snapshot") : uiText("Preview")}</small></div>
            {panel === "review" && <button type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("raw")}>{uiText("Raw YAML")}</button>}
            <button type="button" aria-label={uiText("Close workflow panel")} disabled={Boolean(busyAction)} onClick={() => { setPanel(null); setAgentOpen(false); }}><X size={16} /></button>
          </header>
            {panel === "raw" ? <section className="workflow-raw-yaml" data-testid="workflow-yaml-preview">
              <p>{effectiveConfig.yaml_source === "compiled_snapshot" ? uiText("Compiled configuration snapshot · original YAML unavailable · secrets redacted") : uiText("Version-bound configuration · secrets redacted")}</p>
              {yaml ? <pre tabIndex={0} data-review-field="yaml">{yaml}</pre> : <p>{submitted || effectiveConfig.status === "unreadable" ? uiText("The bound configuration snapshot is unavailable.") : uiText("YAML will be available after clarification and workflow preparation.")}</p>}
              {!yaml && asRecordArray(asRecord(detail.preparation).blockers).map((blocker, index) => <p role="alert" key={index}>{textValue(blocker.message)} {textValue(blocker.fix_it)}</p>)}
              {submitted && <p>{uiText("This run uses an immutable snapshot. Changes require a new reviewed proposal.")}</p>}
              {!submitted && yaml && detail.proposal.change_mode === "config_change" && <p>{uiText("Starting commits only this approved zf.yaml to the local Git baseline. Other tracked changes must be resolved first.")}</p>}
              {!submitted && yaml && <button type="button" className="primary" data-testid="workflow-start"
                disabled={!actionReady || !!error || Boolean(busyAction) || !workflowStartActions(detail).length}
                title={!actionReady ? actionState : uiText("Apply and commit this exact approved configuration, then start its workflow")}
                onClick={() => void start()}>{busyAction === "workflow-start" ? uiText("Starting…") : uiText("Start Workflow")}</button>}
              <button type="button" data-workflow-agent-trigger aria-expanded={agentOpen} onClick={() => setAgentOpen(!agentOpen)}>{uiText("Agent")}</button>
              {(needsAnswers || submitted || !yaml) && <button type="button" disabled={Boolean(busyAction)} onClick={() => intake ? changeView("graph") : setPanel("review")}>{needsAnswers ? uiText("Answer Questions") : submitted ? uiText("Run Controls") : t("准备工作流", "Prepare Workflow")}</button>}
            </section> : <WorkflowProposalDetail actionReady={actionReady} actionState={actionState} busyAction={busyAction} detail={detail}
              clarification={intake || (current?.status === "rejected" && !revisionAllowed) ? null : clarification} onCancel={payload => void execute("workflow-cancel", payload)}
              onOpenRuns={runId => onOpenProjection("run", runId)}
              onReject={payload => void execute("workflow-reject", payload)} onRunCancel={payload => void execute("run-cancel", payload)}
              onRunPause={payload => void execute("run-pause", payload)} onRunResume={payload => void execute("run-resume", payload)} />}
          <div ref={setAgentAnchor} className="workflow-agent-anchor" />
        </aside>}
      </div>
      </WorkflowPreviewReview>}
  </div>;
}

function goalTitle(objective: string) {
  const first = objective.split(/[。！？\n]|[.!?](?=\s)/u, 1)[0].trim();
  const chars = Array.from(first.length >= 6 && first.length < objective.trim().length - 1 ? first : objective);
  return chars.length > 72 ? chars.slice(0, 72).join("") + "…" : chars.join("");
}

function decisionFeedback(result: ActionResponse): string {
  if (result.action === "workflow-submit" && result.ok) return "Run submitted.";
  if (result.action === "workflow-reject" && result.ok) return "Proposal rejected.";
  if (result.action === "workflow-config-apply" && result.ok) return "Config applied.";
  return result.ok ? "Action completed." : "Action failed.";
}

function workflowRequestFeedback(
  action: "workflow-clarify" | "workflow-prepare",
  response: Record<string, unknown>,
  t: ReturnType<typeof usePlanText>,
): ActionResponse {
  const result = asRecord(response.result);
  const blockers = asRecordArray(result.blockers);
  const status = textValue(response.status);
  const remainingQuestions = asStringArray(result.open_questions).length;
  const reason = textValue(response.reason)
    || blockers.map((item) => textValue(item.message) || textValue(item.title)).filter(Boolean).join("; ")
    || (action === "workflow-clarify" && status === "clarifying"
      ? t(`回答已保存，还有 ${remainingQuestions} 个问题待确认。`, remainingQuestions === 1
        ? "Answers saved. 1 clarification question remains."
        : `Answers saved. ${remainingQuestions} clarification questions remain.`)
      : preparationFeedback(status, response.ok === true));
  return {
    ok: response.ok === true,
    status: status || (response.ok === true ? "completed" : "failed"),
    action,
    reason,
    result,
  };
}
