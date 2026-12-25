import { useUiPreferences } from "../../app/UiPreferences";
import { CircleAlert, RefreshCw, X } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { getWorkflowRequestDetail, clarifyWorkflowRequest, prepareWorkflowProposal } from "../../api/client";
import type { ActionResponse, RecentEvent } from "../../api/types";
import type { ProjectionKind } from "../../app/sharedTypes";
import { asRecord, asRecordArray, asStringArray, textValue } from "../../app/shared";
import { WorkflowEmpty } from "./WorkflowProposalParts";
import { WorkflowPreviewReview } from "./WorkflowPreviewReview";
import { WorkflowProposalDetail } from "./WorkflowProposalDetail";
import { useWorkflowRequests } from "./useWorkflowRequests";
import { startWorkflow, workflowRecoveryPayload, workflowStartActions } from "./workflowStartModel";
import { WorkflowExecutionPlan, WorkflowPlanActions, usePlanText } from "./WorkflowExecutionPlan";
import { executionState, sameWorkflowVersion, type StageQuote } from "./executionPlanModel";
import "./workflowGraph.css";
import { preparationFeedback } from "./workflowProposalModel";
const WorkflowGraphWorkbench = lazy(() => import("./WorkflowGraphWorkbench"));

interface WorkflowProposalPageProps {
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
  actionReady,
  actionState,
  onAction,
  onOpenProjection,
  projectId,
  recentEvents = [],
  liveState = "",
}: WorkflowProposalPageProps) {
  const { t: uiText } = useUiPreferences();
  const t = usePlanText();
  const [stageQuote, setStageQuote] = useState<StageQuote | null>(null);
  const [view, setView] = useState<"plan" | "graph" | null>(() => {
    const query = new URLSearchParams(location.search);
    return query.has("graph") || query.has("node") ? "graph" : null;
  });
  const [busyAction, setBusyAction] = useState("");
  const [feedback, setFeedback] = useState<ActionResponse | null>(null);
  const [receipt, setReceipt] = useState("");
  const [agentOpen, setAgentOpen] = useState(false);
  const [agentAnchor, setAgentAnchor] = useState<HTMLDivElement | null>(null);
  const [panel, setPanel] = useState<"review" | "raw" | null>(null);
  const [goalExpanded, setGoalExpanded] = useState(false);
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
  }, []);
  const reviewBusy = useRef(false);
  const { requests, selectedId, setSelectedId, detail, loading, error, loadRequests, loadDetail }
    = useWorkflowRequests(projectId, reviewBusy);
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
      const latest = await getWorkflowRequestDetail(requestId, projectId, new AbortController().signal);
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
      setFeedback(workflowRequestFeedback(action, result));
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
  const resources = asStringArray(detail?.lifecycle.runtime_start_resources);
  const holders = asStringArray(detail?.lifecycle.runtime_start_holder_pids);
  const submitted = Boolean(detail?.lifecycle.submitted || detail?.links.run_id || current?.run_id
    || ["submitted", "running", "paused", "completed", "failed", "cancelled"].includes(phase));
  const ready = current?.status === "proposed" || (current?.status === "ready" && !!detail?.proposal.approval_status);
  const showPlan = view === "plan" || (!view && (ready || ["completed", "failed", "cancelled"].includes(phase)));
  const superseded = feedback && ["workflow-clarify", "workflow-prepare"].includes(feedback.action)
    && ["synthesis_queued", "synthesis_running"].includes(feedback.status) && phase !== "preparing";
  const phases: Record<string,string> = {
    submitted: t("已提交，等待运行","Submitted · waiting for run"),
    running: t("运行中","Running"), paused: t("已暂停","Paused"),
    completed: t("已完成","Completed"), failed: t("失败","Failed"), cancelled: t("已取消","Cancelled"),
    blocked: t("已阻塞","Blocked"), preparing: t("正在准备执行方案","Preparing execution plan"),
  };
  function changeView(next: "plan" | "graph") {
    if (reviewBusy.current) return;
    setPanel(null); setAgentOpen(false); setView(next);
    const url = new URL(location.href);
    if (next === "graph") url.searchParams.set("graph", "workflow");
    else { url.searchParams.delete("graph"); url.searchParams.delete("node"); }
    history.replaceState(null, "", url);
  }
  function openRaw() {
    if (reviewBusy.current) return;
    setAgentOpen(false); setPanel("raw");
  }
  const objective = textValue(detail?.requirement.objective) || textValue(current?.objective);
  const objectiveChars = Array.from(objective);
  const longObjective = objectiveChars.length > 140;
  const displayedObjective = !goalExpanded && longObjective ? `${objectiveChars.slice(0, 140).join("")}…` : objective;
  const acceptance = asStringArray(detail?.requirement.acceptance);
  const boundTask = textValue(current?.task_id);
  const sourceTask = new URLSearchParams(location.search).get("task") || "";
  const runId = textValue(detail?.links.run_id);
  const loopUrl = new URLSearchParams({ project: projectId, page: "behavior-loop", request: selectedId,
    ...(boundTask ? { task: boundTask } : {}), ...(runId ? { expected_run: runId } : {}) });

  function selectRequest(id: string) {
    if (reviewBusy.current) return;
    setView(view === "graph" ? "graph" : null); setStageQuote(null); setPanel(null); setAgentOpen(false); setFeedback(null); setSelectedId(id);
    const url = new URL(location.href); url.searchParams.set("request", id); url.searchParams.delete("node");
    url.searchParams.delete("expected_run"); if (view !== "graph") url.searchParams.delete("graph");
    history.replaceState(null, "", url);
    if (id === selectedId) void loadDetail();
  }

  return <div ref={pageRoot} className="workflow-proposal-page workflow-graph-page" data-testid="workflow-proposal-page">
    <header className="workflow-proposal-toolbar">
      <h2>{uiText("Workflow")}</h2>
      {(requests.length > 1 || (requests.length > 0 && error)) && <label className="workflow-selector">
        <select aria-label={uiText("Select workflow")} value={error && !detail ? "" : selectedId} disabled={Boolean(busyAction)} onChange={e => selectRequest(e.target.value)}>
          {error && !detail && <option value="" disabled>{uiText("Choose a workflow")}</option>}
          {requests.map(item => <option key={textValue(item.request_id)} value={textValue(item.request_id)}>{textValue(item.request_id)} · {textValue(item.selected_flow_family) || textValue(item.kind).toUpperCase()} · {uiText(textValue(item.status))} · R{textValue(item.revision)}</option>)}
        </select>
      </label>}
      {detail && !showPlan && (ready || submitted) && <button className="icon-button" type="button" disabled={!!busyAction}
        onClick={() => changeView("plan")}>{t("执行方案","Execution plan")}</button>}
      {submitted && !showPlan && !panel && <button type="button" className="icon-button" onClick={() => setPanel("review")}>{uiText("Run Controls")}</button>}
      {needsAnswers && <button className="icon-button" type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("review")}>{uiText("Answer Questions")}</button>}
      <button aria-label={uiText("Refresh workflows")} className="icon-button" type="button" disabled={Boolean(busyAction)} onClick={() => { void loadRequests(); void loadDetail(); }}><RefreshCw size={16} /></button>
    </header>
    {detail && <section className="workflow-goal-context" aria-label={uiText("Goal context")}>
      <div><small>{t("目标与需求","Goal / Requirement")}{phases[phase] && " · " + phases[phase]}</small><strong>{displayedObjective || t("目标尚未确认", "Goal not confirmed")}</strong>{longObjective && <button className="workflow-goal-toggle" type="button" aria-expanded={goalExpanded} onClick={() => setGoalExpanded(value => !value)}>{goalExpanded ? uiText("Collapse goal") : uiText("Expand goal")}</button>}</div>
      <div className="workflow-goal-meta"><span>{t("任务", "Task")} · {boundTask || t("未绑定", "Unassigned")}</span>{sourceTask && sourceTask !== boundTask && <span>{t("来源任务", "Source task")} · {sourceTask} {uiText("Link unconfirmed")}</span>}<span>{uiText("Run ·")} {runId || (submitted ? t("等待运行记录","Waiting for run record") : t("尚未启动","Not started"))}</span>
        {acceptance.length > 0 && <details><summary>{uiText("Acceptance criteria ·")} {acceptance.length}</summary><ul>{acceptance.map((item, index) => <li key={index}>{item}</li>)}</ul></details>}
        {runId && <a href={`/?${loopUrl}`}>{t("查看循环时间线", "View loop timeline")}</a>}</div>
    </section>}
    {error && <div className="workflow-proposal-notice tone-error" role="alert">{error}</div>}
    {phase === "blocked" && detail?.lifecycle.runtime_start_failed === true &&
      <div className="workflow-proposal-notice tone-error wf-start-failure" role="alert" data-testid="workflow-runtime-start-failure">
        <CircleAlert size={16} aria-hidden="true" />
        <strong>{t("运行环境启动失败", "Runtime failed to start")}</strong>
        <span>{t("审批已保留", "Approval saved")} · {selectedId}</span>
        {resources.length > 0 ? <span>{t("资源被占用", "Resource in use")} · {resources.join(", ")}
          {holders.length > 0 && " · PID " + holders.join(", ")} · {t("请等占用结束后重试。", "Retry after the resource is released.")}</span>
          : <span>{t("请先检查项目的启动日志，修复环境后再恢复运行。", "Check the project startup log and resolve the failure before resuming.")}</span>}
        {recovery && <button type="button" className="icon-button" disabled={!actionReady || !!busyAction || !!error}
          onClick={() => void execute("workflow-submit", recovery)}>{t("重试原请求", "Retry original request")}</button>}
      </div>}
    {preparationFailed && <div className="workflow-proposal-notice tone-error" role="alert" data-testid="workflow-preparation-failure">
      <strong>{current?.status === "preparation_blocked" ? uiText("Workflow preparation blocked") : uiText("Workflow preparation failed")}</strong>
      <span>{uiText("Review the failure and retry preparation before starting this workflow.")}</span>
      <button type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("review")}>{uiText("Review preparation")}</button>
    </div>}
    {feedback && !superseded && <div className={`workflow-proposal-notice ${feedback.ok ? "tone-ok" : "tone-error"}`} data-testid="workflow-proposal-feedback"><strong>{feedback.status}</strong><span>{feedback.reason || decisionFeedback(feedback)}</span></div>}
    {loading ? <WorkflowEmpty title={uiText("Loading workflows")} /> : !requests.length ? <WorkflowEmpty title={uiText("No workflows")} /> : !detail ? <WorkflowEmpty title={uiText("Loading workflow")} /> :
      <WorkflowPreviewReview key={`${projectId}:${selectedId}`} detail={detail} projectId={projectId} disabled={!actionReady || !!detail.prd_blocker} stageQuote={stageQuote}
        anchor={agentAnchor} open={agentOpen} onOpen={() => setAgentOpen(true)} onClose={() => setAgentOpen(false)}
        onBusy={busy => { reviewBusy.current = busy; setBusyAction(current => busy ? "preview-review" : current === "preview-review" ? "" : current); }}
        onRefresh={async () => { await loadRequests(); await loadDetail(); }}>
      <div className={`workflow-graph-layout${panel ? " has-panel" : ""}`}>
        {showPlan ? <main className="wf-review-scroll">
          <nav className="wf-plan-nav">
            <button type="button" aria-pressed={!panel} disabled={!!busyAction} onClick={() => setPanel(null)}>{t("执行方案","Execution plan")}</button>
            <button type="button" data-testid="workflow-plan-graph" disabled={!!busyAction} onClick={() => changeView("graph")}>{t("执行图","Execution graph")}</button>
            <button type="button" aria-label={uiText("Raw")} aria-pressed={panel === "raw"} disabled={!!busyAction} onClick={openRaw}>{t("配置原文","Raw YAML")}</button>
            <button type="button" aria-pressed={panel === "review"} disabled={!!busyAction} onClick={() => setPanel("review")}>
              {submitted && !panel ? uiText("Run Controls") : t("详情","Details")}</button>
          </nav>
          <WorkflowExecutionPlan detail={detail} key={String(current?.proposal_digest)} onRaw={openRaw} onGraph={() => changeView("graph")}
            onQuote={!busyAction && actionReady && !panel && !detail.prd_blocker ? quote => { setStageQuote(quote); setAgentOpen(true); } : undefined} />
          {!panel && <>
            {!submitted && ready ? <WorkflowPlanActions detail={detail} busy={!!busyAction}
              disabled={!actionReady || !!error} onStart={() => void start()}
              onAdjust={actionReady && !detail.prd_blocker && (!busyAction || busyAction === "preview-review") ? () => setAgentOpen(!agentOpen) : undefined}/>
              : <div className="wf-plan-outcome">
                <strong>{phases[phase]} · {selectedId}</strong>
                {actionReady && submitted && yaml && <button type="button" data-workflow-agent-trigger onClick={() => setAgentOpen(!agentOpen)}>{t("询问 Agent","Ask Agent")}</button>}
              </div>}
            <div ref={setAgentAnchor} className="wf-inline-agent" />
          </>}
        </main> : <main className="workflow-graph-main">
          <Suspense fallback={<p>{uiText("Loading graph…")}</p>}>
            <WorkflowGraphWorkbench key={`${projectId}:${selectedId}`} projectId={projectId} requestId={selectedId}
              revision={`${detail.result?.revision}:${detail.result?.proposal_digest}`} goalObjective={objective}
              recentEvents={recentEvents} liveState={liveState}
              inspectingProposal={panel === "raw" && !submitted} onOpenRaw={openRaw} />
          </Suspense>
        </main>}
        {panel && <aside className="workflow-review-drawer" aria-label={panel === "raw" ? uiText("Raw YAML") : uiText("Workflow Details")}>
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
              {(needsAnswers || submitted || !yaml) && <button type="button" disabled={Boolean(busyAction)} onClick={() => setPanel("review")}>{needsAnswers ? uiText("Answer Questions") : submitted ? "Run Controls" : "Prepare Workflow"}</button>}
            </section> : <WorkflowProposalDetail actionReady={actionReady} actionState={actionState} busyAction={busyAction} detail={detail}
              onCancel={payload => void execute("workflow-cancel", payload)} onClarify={payload => void executeRequestTransition("workflow-clarify", payload)}
              onOpenRuns={runId => onOpenProjection("run", runId)} onPrepare={payload => void executeRequestTransition("workflow-prepare", payload)}
              onReject={payload => void execute("workflow-reject", payload)} onRunCancel={payload => void execute("run-cancel", payload)}
              onRunPause={payload => void execute("run-pause", payload)} onRunResume={payload => void execute("run-resume", payload)} />}
          <div ref={setAgentAnchor} className="workflow-agent-anchor" />
        </aside>}
      </div>
      </WorkflowPreviewReview>}
  </div>;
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
): ActionResponse {
  const result = asRecord(response.result);
  const blockers = asRecordArray(result.blockers);
  const status = textValue(response.status);
  const remainingQuestions = asStringArray(result.open_questions).length;
  const reason = textValue(response.reason)
    || blockers.map((item) => textValue(item.message) || textValue(item.title)).filter(Boolean).join("; ")
    || (action === "workflow-clarify" && status === "clarifying"
      ? `Answers saved. ${remainingQuestions} clarification question${remainingQuestions === 1 ? "" : "s"} remain.`
      : preparationFeedback(status, response.ok === true));
  return {
    ok: response.ok === true,
    status: status || (response.ok === true ? "completed" : "failed"),
    action,
    reason,
    result,
  };
}
