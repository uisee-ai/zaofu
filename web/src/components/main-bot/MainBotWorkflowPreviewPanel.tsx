import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Code2,
  GitBranch,
  Layers,
  Play,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { getWorkflowRequestDetail, postAction } from "../../api/client";
import {
  previewMainBotWorkflow,
  type MainBotWorkflowPreviewResponse,
} from "../../api/mainBotClient";
import type { RecentEvent } from "../../api/types";
import { startWorkflow } from "../workflow/workflowStartModel";
import type { MainBotWorkflowPreviewTarget } from "./types";

const WorkflowGraphWorkbench = lazy(() => import("../workflow/WorkflowGraphWorkbench"));

interface MainBotWorkflowPreviewPanelProps {
  projectId: string;
  conversationId: string;
  threadId: string;
  target: MainBotWorkflowPreviewTarget | null;
  events: RecentEvent[];
  onTargetChange: (next: MainBotWorkflowPreviewTarget) => void;
  onWorkflowSubmitted: (info: { requestId?: string; runId?: string; routeId?: string }) => Promise<void>;
  onOpenPage?: (page: string) => void;
}

export function MainBotWorkflowPreviewPanel({
  projectId,
  conversationId,
  threadId,
  target,
  events,
  onTargetChange,
  onWorkflowSubmitted,
  onOpenPage,
}: MainBotWorkflowPreviewPanelProps) {
  const [preview, setPreview] = useState<MainBotWorkflowPreviewResponse | null>(null);
  const [subTab, setSubTab] = useState<"graph" | "yaml" | "diff">("graph");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState("");
  const [submittedRequestId, setSubmittedRequestId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadPreview = useCallback(async () => {
    if (!projectId || !target) return;
    setLoading(true);
    setError("");
    try {
      const res = await previewMainBotWorkflow(projectId, {
        request_id: target.requestId || undefined,
        route_id: target.routeId || undefined,
        task_id: target.taskId || undefined,
        objective: target.objective || undefined,
        parameters: target.parameters || undefined,
        config_digest: target.configDigest || undefined,
      });
      setPreview(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load workflow preview");
    } finally {
      setLoading(false);
    }
  }, [projectId, target]);

  useEffect(() => {
    void loadPreview();
  }, [loadPreview]);

  const handlePrepareRequest = async () => {
    if (!preview || !target) return;
    setBusy("prepare");
    setError("");
    setNotice("");
    try {
      const params = target.parameters || {};
      const res = await postAction(
        "workflow-request",
        {
          project_id: projectId,
          conversation_id: conversationId,
          thread_id: threadId,
          task_id: target.taskId || preview.task_id || undefined,
          kind: preview.route.kind || preview.kind || "prd",
          objective: target.objective || target.title || "Deliver approved PRD",
          allow_missing_env: true,
          ...params,
        },
        projectId,
      );
      if (res.ok === false) {
        throw new Error(res.reason || res.status || "Failed to prepare workflow request");
      }
      const resRec = res as unknown as Record<string, unknown>;
      const reqId = String(resRec.request_id || "");
      if (reqId) {
        setNotice(`Prepared preview graph (${reqId}) — inspect before starting`);
        onTargetChange({ ...target, requestId: reqId });
      } else {
        setNotice("Workflow request prepared");
        await loadPreview();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to prepare workflow graph");
    } finally {
      setBusy("");
    }
  };

  const handleSubmitPrepared = async () => {
    if (!preview || !preview.request_id) return;
    setBusy("submit");
    setError("");
    try {
      const detail = await getWorkflowRequestDetail(preview.request_id, projectId);
      const res = await startWorkflow(detail, (action, payload) =>
        postAction(action, payload, projectId),
      );
      if (res.ok === false) {
        throw new Error(res.reason || res.status || "Failed to submit workflow");
      }
      setSubmittedRequestId(preview.request_id);
      setNotice(`Workflow submitted (${preview.request_id})`);
      await onWorkflowSubmitted({
        requestId: preview.request_id,
        routeId: preview.route.route_id || target?.routeId,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit workflow");
    } finally {
      setBusy("");
    }
  };

  if (!target) {
    return (
      <div className="mb-surface-panel mb-wf-preview-panel" data-testid="mb-workflow-preview-panel">
        <div className="mb-empty-surface">
          <GitBranch size={20} />
          <p>No workflow route selected for preview.</p>
          <small className="mb-muted">
            Match a workflow route in Main Bot (or approve a PRD) and click <strong>Preview Workflow</strong> to
            inspect stages, roles, gates, and YAML before launching.
          </small>
        </div>
      </div>
    );
  }

  const route = preview?.route || {};
  const nodes = preview?.static_graph?.nodes || [];
  const edges = preview?.static_graph?.edges || [];

  return (
    <div className="mb-surface-panel mb-wf-preview-panel" data-testid="mb-workflow-preview-panel">
      <div className="mb-surface-toolbar">
        <span className="mb-surface-title">
          <GitBranch size={14} /> Workflow Preview
          {route.route_id && <span className="mono mb-pill-route">{route.route_id}</span>}
        </span>
        <div className="mb-surface-toolbar-actions">
          {preview?.request_id && onOpenPage && (
            <button
              type="button"
              className="mb-btn-ghost mb-btn-sm"
              onClick={() => onOpenPage("workflows")}
            >
              Full View <ArrowUpRight size={12} />
            </button>
          )}
          <button
            type="button"
            className="mb-icon-btn"
            title="Refresh preview"
            aria-label="Refresh workflow preview"
            disabled={loading}
            onClick={() => void loadPreview()}
          >
            <RefreshCw size={13} />
          </button>
        </div>
      </div>

      {preview && (
        <div className="mb-wf-meta-grid">
          <div>
            <span className="mb-muted">Mode</span>
            <strong className="mono">
              {preview.preview_mode === "request_graph" ? `Request · ${preview.request_id}` : "Static Route Topology"}
            </strong>
          </div>
          <div>
            <span className="mb-muted">Preflight</span>
            <strong className={preview.preflight === "ready" ? "mb-tone-ok" : "mb-tone-warn"}>
              <ShieldCheck size={12} /> {preview.preflight || "ready"}
            </strong>
          </div>
          {route.topology && (
            <div>
              <span className="mb-muted">Topology</span>
              <strong className="mono">{route.topology}</strong>
            </div>
          )}
          {preview.task_id && (
            <div>
              <span className="mb-muted">Task</span>
              <strong className="mono">{preview.task_id}</strong>
            </div>
          )}
        </div>
      )}

      {notice && (
        <div className="mb-receipt-banner" role="status">
          <CheckCircle2 size={13} className="mb-receipt-icon" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="mb-interaction-error" role="alert">
          <AlertTriangle size={13} /> {error}
        </div>
      )}
      {preview?.preflight_errors?.map((pe, idx) => (
        <div key={idx} className="mb-interaction-error" role="alert">
          <AlertTriangle size={13} /> {pe}
        </div>
      ))}

      {preview?.preview_mode === "request_graph" && preview.request_id ? (
        <>
          <div className="mb-prd-view-pills" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "graph"}
              className={`mb-prd-pill ${subTab === "graph" ? "active" : ""}`}
              onClick={() => setSubTab("graph")}
            >
              <Layers size={12} /> DAG Graph
            </button>
            {preview.effective_config_yaml && (
              <button
                type="button"
                role="tab"
                aria-selected={subTab === "yaml"}
                className={`mb-prd-pill ${subTab === "yaml" ? "active" : ""}`}
                onClick={() => setSubTab("yaml")}
              >
                <Code2 size={12} /> Effective YAML
              </button>
            )}
            {preview.config_diff && (
              <button
                type="button"
                role="tab"
                aria-selected={subTab === "diff"}
                className={`mb-prd-pill ${subTab === "diff" ? "active" : ""}`}
                onClick={() => setSubTab("diff")}
              >
                Diff
              </button>
            )}
          </div>

          {subTab === "graph" && (
            <div className="mb-wf-graph-host" data-testid="mb-wf-request-graph">
              <Suspense fallback={<div className="mb-muted">Loading workflow graph…</div>}>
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
            <pre className="mb-prd-source mono">{preview.effective_config_yaml}</pre>
          )}
          {subTab === "diff" && (
            <pre className="mb-prd-source mono">{preview.config_diff}</pre>
          )}

          <div className="mb-prd-footer">
            {submittedRequestId === preview.request_id ? (
              <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid="mb-wf-open-workflows-btn"
                onClick={() => onOpenPage?.("workflows")}
              >
                View Workflows <ArrowUpRight size={12} />
              </button>
            ) : (
              <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid="mb-wf-submit-prepared-btn"
                disabled={busy === "submit"}
                onClick={() => void handleSubmitPrepared()}
              >
                <Play size={12} />{" "}
                {busy === "submit"
                  ? "Applying & Launching…"
                  : preview.change_mode === "config_change"
                    ? "Apply Fast-Path Config & Start"
                    : "Approve & Start Workflow"}
              </button>
            )}
          </div>
        </>
      ) : (
        <>
          {nodes.length > 0 && (
            <div className="mb-wf-static-graph" data-testid="mb-wf-static-graph">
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
          )}

          {(route.roles?.length || route.verify_roles?.length || route.writer_roles?.length) ? (
            <dl className="mb-proposal-dl">
              {route.roles && route.roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>Roles</dt>
                  <dd className="mono">{route.roles.join(", ")}</dd>
                </div>
              )}
              {route.writer_roles && route.writer_roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>Writers</dt>
                  <dd className="mono">{route.writer_roles.join(", ")}</dd>
                </div>
              )}
              {route.verify_roles && route.verify_roles.length > 0 && (
                <div className="mb-proposal-row">
                  <dt>Verifiers</dt>
                  <dd className="mono">{route.verify_roles.join(", ")}</dd>
                </div>
              )}
              {route.output_profile && (
                <div className="mb-proposal-row">
                  <dt>Output</dt>
                  <dd className="mono">{route.output_profile}</dd>
                </div>
              )}
            </dl>
          ) : null}

          {preview?.can_prepare_request && (
            <div className="mb-prd-footer">
              <button
                type="button"
                className="mb-btn-primary mb-btn-sm"
                data-testid="mb-wf-prepare-graph-btn"
                disabled={busy === "prepare"}
                onClick={() => void handlePrepareRequest()}
              >
                <Layers size={13} />
                {busy === "prepare" ? "Preparing Graph…" : "Prepare Full Graph (Dry Preview)"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
