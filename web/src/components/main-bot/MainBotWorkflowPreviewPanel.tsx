import { matchesDelivery, useDeliveries } from "./useThreadDelivery";
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Code2,
  GitBranch,
  Layers,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { getWorkflowRequestDetail, postAction } from "../../api/client";
import {
  previewMainBotWorkflow,
  type MainBotWorkflowPreviewResponse,
} from "../../api/mainBotClient";
import type { RecentEvent, WorkflowRequestDetail } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import { startWorkflow } from "../workflow/workflowStartModel";
import { belongsToChat, checkWorkflowReview, openChatWorkflow, prepareWorkflowPayload } from "./mainBotWorkflowModel";
import { ThreadWorkflows, type WorkflowHistory } from "./ThreadWorkflows";
import { WorkflowExecutionPlan, WorkflowPlanActions, stageName, usePlanText } from "../workflow/WorkflowExecutionPlan";
import { sameWorkflowVersion, stageQuote, type StageQuote } from "../workflow/executionPlanModel";
import type { MainBotWorkflowPreviewTarget, ReviewBinding } from "./types";

const WorkflowGraphWorkbench = lazy(() => import("../workflow/WorkflowGraphWorkbench"));

interface MainBotWorkflowPreviewPanelProps {
  projectId: string;
  conversationId: string;
  threadId: string;
  target: MainBotWorkflowPreviewTarget | null;
  workflowHistory: WorkflowHistory;
  events: RecentEvent[];
  onTargetChange: (next: MainBotWorkflowPreviewTarget | null) => void;
  onWorkflowSubmitted: (info: { requestId?: string; runId?: string; routeId?: string }) => Promise<void>;
  onQuoteStage?: (label: string, value: string, binding?: ReviewBinding) => void;
  onApproveProposal?: (reviewEventId?: string) => void;
  onSelectRoute?: () => void;
  proposalBusy?: boolean;
  onOpenPage?: (page: string) => void;
}

export function MainBotWorkflowPreviewPanel(props: MainBotWorkflowPreviewPanelProps) {
  const key = JSON.stringify([props.projectId, props.conversationId, props.threadId, props.target]);
  return <WorkflowPreview key={key} {...props} />;
}

function WorkflowPreview({
  projectId,
  conversationId,
  threadId,
  target,
  workflowHistory,
  events,
  onTargetChange,
  onWorkflowSubmitted,
  onOpenPage, onQuoteStage, onApproveProposal, onSelectRoute, proposalBusy,
}: MainBotWorkflowPreviewPanelProps) {
  const { t } = useUiPreferences();
  const [preview, setPreview] = useState<MainBotWorkflowPreviewResponse | null>(null);
  const [subTab, setSubTab] = useState<"plan" | "graph" | "yaml" | "diff">("plan");
  const [review, setReview] = useState<WorkflowRequestDetail | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const label = usePlanText();
  const [loading, setLoading] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const fetching = useRef(false);
  const [busy, setBusy] = useState("");
  const [submittedRequestId, setSubmittedRequestId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const scope = { projectId, conversationId, threadId };

  const loadPreview = useCallback(async (background = false) => {
    if (!projectId || !target || fetching.current) return;
    fetching.current = true;
    setLoading(true);
    setError("");
    if (!background) {
      setPreview(null);
      setReview(null);
      setSubTab("plan");
      setPreparing(false);
    }
    try {
      const res = await previewMainBotWorkflow(projectId, {
        request_id: target.requestId || undefined,
        route_id: target.routeId || undefined,
        task_id: target.taskId || undefined,
        objective: target.objective || undefined,
        parameters: target.parameters || undefined,
        config_digest: target.configDigest || undefined,
      });
      if (res.project_id !== projectId || (target.requestId && res.request_id !== target.requestId)) {
        throw new Error("Workflow preview identity mismatch");
      }
      if (res.request_id && !belongsToChat(res.origin_binding, { projectId, conversationId, threadId })) {
        throw new Error("This workflow belongs to another chat. Open it from the original conversation.");
      }
      if (res.preview_mode === "static_route" && target.routeId && res.route.route_id !== target.routeId) {
        throw new Error("Workflow route changed. Refresh before continuing.");
      }
      let pending = ["synthesis_queued", "synthesis_running", "preparing"].includes(res.status);
      if (res.request_id && !res.proposal_digest && res.status === "ready") {
        // The request may still say ready while the synthesis operation is queued.
        const detail = await getWorkflowRequestDetail(res.request_id, projectId, new AbortController().signal);
        if (detail.result.request_id !== res.request_id || !belongsToChat(detail.result.origin_binding, { projectId, conversationId, threadId })) {
          throw new Error("Workflow preparation identity mismatch");
        }
        pending = ["synthesis_queued", "synthesis_running", "proposed"].includes(String(detail.result.status))
          || ["queued", "running"].includes(String(detail.operation?.queue_status));
        if (!pending) res.status = String(detail.result.status || res.status);
      }
      if (res.request_id && res.proposal_digest && ["proposed", "ready"].includes(res.status)) {
        const detail = await getWorkflowRequestDetail(res.request_id, projectId, new AbortController().signal);
        checkWorkflowReview(res, detail, { projectId, conversationId, threadId });
        if ((res.prd_review_event_id || "") !== (detail.prd_review_event_id || "")) {
          throw new Error("PRD approval changed. Refresh and review before submitting.");
        }
        setReview(detail);
        setSubTab("plan");
      } else if (res.request_id && !pending) setSubTab("graph");
      setPreparing(!!res.request_id && !res.prd_blocker && !res.run_id && pending);
      setPreview(res);
    } catch (err) {
      setPreparing(false);
      setPreview(null);
      setError(err instanceof Error ? err.message : "Failed to load workflow preview");
    } finally {
      fetching.current = false;
      setLoading(false);
    }
  }, [projectId, conversationId, threadId, target]);

  useEffect(() => {
    void loadPreview();
  }, [loadPreview]);

  useEffect(() => {
    if (!preparing || loading) return;
    const refresh = () => void loadPreview(true);
    const timer = window.setTimeout(refresh, 1500);
    window.addEventListener("online", refresh);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("online", refresh);
    };
  }, [preparing, preview, loading, loadPreview]);

  const handlePrepareRequest = async () => {
    if (!preview || !target || busy || preview.prd_blocker) return;
    setBusy("prepare");
    setError("");
    setNotice("");
    try {
      const res = await postAction("workflow-request", prepareWorkflowPayload(scope, target, preview), projectId, threadId);
      if (!res.ok || res.status === "duplicate_pending") {
        throw new Error(res.reason || res.status || "Failed to prepare workflow request");
      }
      const resRec = res as unknown as Record<string, unknown>;
      const reqId = String(resRec.request_id || "");
      if (!reqId) throw new Error("Missing workflow request ID. Check this chat's workflows before retrying.");
      onTargetChange({ ...target, requestId: reqId });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to prepare workflow graph");
    } finally {
      setBusy("");
    }
  };

  const handleSubmitPrepared = async () => {
    if (!preview || !preview.request_id || !review || busy || preview.prd_blocker) return;
    setBusy("submit");
    let applied = false;
    setError("");
    try {
      // An explicit signal bypasses the shared GET cache for this final review.
      const detail = await getWorkflowRequestDetail(preview.request_id, projectId, new AbortController().signal);
      checkWorkflowReview(preview, detail, scope);
      if (!sameWorkflowVersion(review, detail) || detail.prd_blocker) {
        throw new Error(detail.prd_blocker || "Proposal changed. Refresh and review before submitting.");
      }
      if (detail.lifecycle.submitted || detail.links.run_id) {
        setSubmittedRequestId(preview.request_id);
        setNotice(`Already submitted (${preview.request_id})`);
        return;
      }
      const res = await startWorkflow(detail,
        (action, payload) => postAction(action, payload, projectId, threadId),
        () => { applied = true; });
      if (!res.ok) {
        const failure = res.reason || res.status || "Failed to submit workflow";
        setError(applied ? label("配置已提交，工作流未提交","Config committed, workflow not submitted") + " · " + failure : failure);
        return;
      }
      setSubmittedRequestId(preview.request_id);
      setNotice(`Workflow submitted (${preview.request_id})`);
      await onWorkflowSubmitted({
        requestId: preview.request_id,
        routeId: preview.route.route_id || target?.routeId,
      });
    } catch (err) {
      const failure = err instanceof Error ? err.message : "Failed to submit workflow";
      setError(applied ? label("配置已提交，请刷新确认工作流状态。","Config committed. Refresh to check workflow status. ") + failure : failure);
    } finally {
      setBusy("");
    }
  };

  const accepted = matchesDelivery(useDeliveries()?.items || [], preview?.request_id || target?.requestId, target?.taskId);
  const submitted = Boolean(preview?.request_id && (
    accepted || review?.lifecycle.submitted || review?.links.run_id || submittedRequestId === preview.request_id || preview.run_id || ["running", "submitted"].includes(preview.status)
  ));
  const history = onOpenPage && <ThreadWorkflows history={workflowHistory} onOpenPage={onOpenPage}
    onReview={requestId => onTargetChange({ requestId })} />;
  const reading = !!target && (!accepted || !!target.requestId || !!preview?.request_id);
  useEffect(() => {
    const element = dialog.current;
    if (!reading || !element) return;
    element.showModal();
    return () => element.close();
  }, [reading]);

  if (!target || !reading) {
    return (
      <div className="mb-surface-panel mb-wf-preview-panel" data-testid="mb-workflow-preview-panel">
        {history}
        <div className="mb-empty-surface">
          <GitBranch size={20} />
          <p>{t("Continue in chat or preview a workflow.")}</p>
          <small className="mb-muted">
            {t(accepted ? "This request was already accepted. Check its progress in this conversation." : "Choose Preview Workflow on a proposed route to review it before starting.")}
          </small>
        </div>
      </div>
    );
  }

  const route = preview?.route || {};
  const nodes = preview?.static_graph?.nodes || [];
  const edges = preview?.static_graph?.edges || [];

  const quote = onQuoteStage && !submitted && review && !review.prd_blocker && !preview?.prd_blocker
    ? ({ label, text, requestId, revision, digest }: StageQuote) => onQuoteStage(label, text, { requestId, revision, digest })
    : undefined;
  const blocked = !!preview?.prd_blocker || preview?.preflight !== "ready" || !!preview?.preflight_errors?.length;
  // A route choice can only request a proposal. Only a previously bound, valid proposal has an approval handler.
  const staticRoute = preview?.preview_mode === "static_route" && !preview.request_id
    && !!target.routeId && route.route_id === target.routeId && (!target.taskId || preview.task_id === target.taskId);
  const staticApproval = staticRoute && !target.planKey && target.proposalKey && onApproveProposal
    ? () => onApproveProposal(preview.prd_review_event_id) : undefined;
  const staticSelection = staticRoute && target.planKey && target.optionId && onSelectRoute;
  const outline = nodes.filter(node => node.kind !== "entry" && node.kind !== "output");
  const title = preview?.request_id
    ? submitted ? label("工作流进度","Workflow progress") : label("执行方案","Execution plan")
    : label("路线预览","Route preview");

  return (
    <dialog ref={dialog} className="wf-reader" data-testid="mb-workflow-preview-panel" aria-label={title}
      onCancel={event => { event.preventDefault(); if (!busy && !proposalBusy) onTargetChange(null); }}>
      <header className="wf-reader-head">
        <GitBranch size={16}/><strong>{title}{route.route_id && ' · ' + route.route_id}</strong>
        {preview?.request_id && onOpenPage && <button type="button"
          onClick={() => openChatWorkflow(onOpenPage, preview.request_id, preview.run_id)}>
          {label("工作流详情","Full view")} <ArrowUpRight size={12} />
        </button>}
        <button type="button" aria-label={t("Refresh workflow preview")} title={t("Refresh workflow preview")}
          disabled={loading || !!busy || proposalBusy} onClick={() => void loadPreview()}>
          <RefreshCw size={14} />
        </button>
        <button type="button" disabled={!!busy || proposalBusy} data-testid="mb-wf-cancel-btn"
          onClick={() => onTargetChange(null)}>{label("返回对话","Back to chat")}</button>
      </header>
      <div className="wf-review-scroll">
        {loading && !preview && <p className="wf-reader-inner" role="status">{label("正在读取…","Loading…")}</p>}
        {notice && <div className="wf-reader-inner" role="status"><CheckCircle2 size={14} /> {notice}</div>}
        {error && <div className="wf-reader-inner" role="alert"><AlertTriangle size={14} /> {error}</div>}
        {preview && <div className="wf-reader-inner">

        <div className="mb-wf-review" data-testid="mb-wf-review">
          <dl className="mb-proposal-dl">
            {preview.task_id && <div className="mb-proposal-row"><dt>{label("任务编号","Task")}</dt><dd>{preview.task_id}</dd></div>}
            <div className="mb-proposal-row"><dt>{t("Objective")}</dt><dd>{preview.objective || target.objective || target.title}</dd></div>
            {(!review || subTab !== "plan") && <>
            <div className="mb-proposal-row"><dt>{t("Scope")}</dt><dd>{preview.scope?.join(", ") || t("See objective")}</dd></div>
            <div className="mb-proposal-row"><dt>{t("Executors")}</dt><dd>{route.writer_roles?.join(", ") || route.roles?.join(", ") || t("See graph")}</dd></div>
            <div className="mb-proposal-row"><dt>{t("Acceptance")}</dt><dd>{preview.acceptance?.join(" · ") || t("No explicit criteria")}</dd></div>
            </>}
          </dl>
          {preview.change_mode === "config_change" && !submitted && (!review || subTab !== "plan") && <small>{t("Starting applies and commits the reviewed zf.yaml to the local Git baseline.")}</small>}
        </div>

          {blocked && <div role="alert"><ShieldCheck size={14} /> {preview.prd_blocker || preview.preflight}
            {preview.preflight_errors?.map((msg,i) => <p key={i}>{msg}</p>)}</div>}
          {!preview.request_id && <small>{label("仅预览路线，尚未启动","Route preview only. Nothing has started.")}</small>}
          {preparing && <p role="status" data-testid="mb-wf-preparing">{label("正在准备执行方案…","Preparing execution plan…")}</p>}
          {!!preview.request_id && !preparing && !review && !submitted && <p role="status">{preview.status} · {label("暂不可启动，请刷新查看最新进度。","Not ready to start. Refresh to check progress.")}</p>}
        </div>}
        {preparing ? null : preview?.preview_mode === "request_graph" && preview.request_id ? <>
          <nav className="wf-plan-nav">
            {review && <button type="button" aria-pressed={subTab === "plan"} onClick={() => setSubTab("plan")}>{label("执行方案","Execution plan")}</button>}
            <button type="button" aria-pressed={subTab === "graph"} onClick={() => setSubTab("graph")}><Layers size={12}/> {label("执行图","DAG graph")}</button>
            <button type="button" aria-pressed={subTab === "yaml"} onClick={() => setSubTab("yaml")}><Code2 size={12}/> {label("配置原文","Effective YAML")}</button>
            {preview.config_diff && <button type="button" aria-pressed={subTab === "diff"} onClick={() => setSubTab("diff")}>{label("变更","Diff")}</button>}
          </nav>
          {subTab === "plan" && review && <WorkflowExecutionPlan detail={review} onQuote={quote}
            onGraph={() => setSubTab("graph")} onRaw={() => setSubTab("yaml")} />}
          {subTab === "graph" && (
            <div className="mb-wf-graph-host" data-testid="mb-wf-request-graph">
              <Suspense fallback={<div className="mb-muted">{t("Loading workflow graph…")}</div>}>
                <WorkflowGraphWorkbench
                  projectId={projectId}
                  requestId={preview.request_id}
                  revision={preview.revision || "1"}
                  goalObjective={target.objective || ""}
                  recentEvents={events}
                  liveState="live"
                />
              </Suspense>
            </div>
          )}
          {subTab === "yaml" && (
            <pre className="mb-prd-source mono">{preview.effective_config_yaml || label("未提供配置原文","No configuration provided")}</pre>
          )}
          {subTab === "diff" && (
            <pre className="mb-prd-source mono">{preview.config_diff}</pre>
          )}


          {submitted ? <div className="wf-static-actions">
            <button type="button" className="primary" data-testid="mb-wf-open-workflows-btn"
              onClick={() => onOpenPage && openChatWorkflow(onOpenPage, preview.request_id, preview.run_id)}>
              {t("View Workflows")} <ArrowUpRight size={12} />
            </button>
          </div> : review && <WorkflowPlanActions detail={review} testId="mb-wf-submit-prepared-btn"
            busy={!!busy} disabled={blocked || !!error || preview.status !== "proposed"}
            onAdjust={quote && !busy ? () => quote(stageQuote(review)) : undefined}
            onStart={() => void handleSubmitPrepared()} />}
        </> : preview && <div className="wf-reader-inner">
          {!!outline.length && <section className="wf-route-summary" data-testid="mb-wf-static-graph">
            <h3>{label("路线示意","Route outline")}</h3>
            <ol>{outline.map((node,i) => {
              const title = stageName(node.id, "", label);
              const text = node.stage === "task_map_only" ? label("根据已批准需求拆分任务","Map approved requirements to tasks")
                : title === node.id ? node.label : title;
              return <li key={node.id}><span className="wf-step-num">{String(i + 1).padStart(2, "0")}</span>
                <strong>{text}</strong>{node.stage === "fanout" && <small>{label("并行","Parallel")}</small>}</li>;
            })}</ol>
            {!!route.verify_roles?.length && <p>{label("验收角色","Reviewers")} · {route.verify_roles.join(", ")}</p>}
          </section>}
          {!!nodes.length && <details className="wf-route-source">
            <summary>{label("路线节点、触发条件与角色","Nodes, triggers and roles")}</summary>
            <div className="mb-wf-static-graph">
              <div className="mb-wf-node-list">
                {nodes.map((node) => (
                  <div key={node.id} className={`mb-wf-node-chip is-${node.kind}`}>
                    <span className="mb-wf-node-stage mono">{node.stage || node.kind}</span>
                    <strong>{node.label}</strong>
                  </div>
                ))}
              </div>
              {edges.length > 0 && (
                <div className="mb-wf-edge-list">
                  {edges.slice(0, 12).map((e, i) => (
                    <div key={i} className="mb-wf-edge-row mono">
                      <span>{e.source}</span>
                      <span className="mb-muted">→</span>
                      <span>{e.target}</span>
                      {e.label && <span className="mb-muted">({e.label})</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>

          {(route.roles?.length || route.verify_roles?.length || route.writer_roles?.length) ? (
            <dl className="mb-proposal-dl">
              {route.roles && route.roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>{t("Roles")}</dt>
                  <dd className="mono">{route.roles.join(", ")}</dd>
                </div>
              )}
              {route.writer_roles && route.writer_roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>{t("Writers")}</dt>
                  <dd className="mono">{route.writer_roles.join(", ")}</dd>
                </div>
              )}
              {route.verify_roles && route.verify_roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>{t("Verifiers")}</dt>
                  <dd className="mono">{route.verify_roles.join(", ")}</dd>
                </div>
              )}
              {route.output_profile && (
                <div className="mb-proposal-row">
                  <dt>{t("Output")}</dt>
                  <dd className="mono">{route.output_profile}</dd>
                </div>
              )}
            </dl>
          ) : null}
          </details>}

          <div className="wf-static-actions">
            {preview.can_prepare_request && staticRoute ? <button type="button" className="primary"
              data-testid="mb-wf-prepare-graph-btn" disabled={!!busy || blocked}
              onClick={() => void handlePrepareRequest()}>
              <Layers size={13} />{busy === "prepare" ? label("正在生成…","Preparing…") : label("生成执行方案","Prepare execution plan")}
            </button> : staticApproval || staticSelection ? <button type="button" className="primary"
              data-testid={staticApproval ? "mb-wf-approve-proposal-btn" : "mb-wf-select-route-btn"}
              disabled={!!proposalBusy || blocked} onClick={staticApproval || staticSelection || undefined}>
              {staticApproval ? label("批准并启动","Approve and start") : label("生成启动提案","Generate start proposal")}
            </button> : <small>{label("当前路线仅支持预览。","This route is preview only.")}</small>}
          </div>
        </div>}
      </div>
    </dialog>
  );
}
