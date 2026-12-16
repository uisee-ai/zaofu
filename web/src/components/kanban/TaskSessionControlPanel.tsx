import { useCallback, useEffect, useState } from "react";
import {
  adoptTaskNativeSession,
  getTaskWorktreeFollowup,
  listProjectNativeSessions,
  listProjectSessionCatalog,
  listTakeoverLeases,
  reintegrateTaskWorktree,
  releaseRoleTakeover,
  requestRoleTakeover,
  resumeTaskSession,
  type TaskWorktreeFollowup,
} from "../../api/client";
import type {
  NativeSessionCandidate,
  SessionCatalogEntry,
  TakeoverLease,
  TargetedResumeResult,
  TaskStageSessionBinding,
} from "../../api/types";
import { createTerminalSession } from "../terminal/api";
import type { TerminalProvider } from "../terminal/types";
import {
  formatResumeCommand,
  partitionProjectSessions,
  summarizeTargetedResume,
} from "./handoffColumnsModel";

interface Props {
  projectId?: string;
  taskId: string;
  workflowRunId?: string;
  stage?: string;
  roleInstance?: string;
}

export function TaskSessionControlPanel({
  projectId,
  taskId,
  workflowRunId,
  stage,
  roleInstance,
}: Props) {
  const effectiveProject = projectId || "default";
  const initialResumeStage = stage && !["done", "cancelled", "static_gate", "integration", "unknown"].includes(stage.toLowerCase()) ? stage.toLowerCase() : "";
  const [lease, setLease] = useState<TakeoverLease | null>(null);
  const [leaseBusy, setLeaseBusy] = useState(false);
  const [leaseNotice, setLeaseNotice] = useState("");
  const [sessionsOpen, setSessionsOpen] = useState(false);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [sessions, setSessions] = useState<NativeSessionCandidate[]>([]);
  const [bindings, setBindings] = useState<TaskStageSessionBinding[]>([]);
  const [homeScope, setHomeScope] = useState("");
  const [adoptBusyId, setAdoptBusyId] = useState("");
  const [adoptNotice, setAdoptNotice] = useState("");
  const [resumeMode, setResumeMode] = useState<"auto" | "native" | "handoff">("auto");
  const [resumeStage, setResumeStage] = useState<string>(initialResumeStage);
  const [resumeBusy, setResumeBusy] = useState(false);
  const [terminalResumeBusy, setTerminalResumeBusy] = useState(false);
  const [resumeResult, setResumeResult] = useState<TargetedResumeResult | null>(null);
  const [resumeNotice, setResumeNotice] = useState("");
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogEntries, setCatalogEntries] = useState<SessionCatalogEntry[]>([]);
  const [followup, setFollowup] = useState<TaskWorktreeFollowup | null>(null);
  const [reintegrateBusy, setReintegrateBusy] = useState(false);
  const [reintegrateNotice, setReintegrateNotice] = useState("");

  const refreshLease = useCallback(async (signal?: AbortSignal) => {
    if (!roleInstance) return;
    try {
      const resp = await listTakeoverLeases(effectiveProject, { roleInstance, signal });
      const found = resp.leases.find((item) => item.role_instance === roleInstance) ?? null;
      setLease(found);
    } catch {
      /* lease projection is optional when no session is registered yet */
    }
  }, [effectiveProject, roleInstance]);

  const refreshSessions = useCallback(async (signal?: AbortSignal) => {
    setSessionsLoading(true);
    try {
      const resp = await listProjectNativeSessions(effectiveProject, { taskId, signal });
      setSessions(resp.sessions ?? []);
      setBindings(resp.bindings ?? []);
      setHomeScope(resp.provider_home_scope || "");
    } catch (err) {
      if (!signal?.aborted) setAdoptNotice(`会话扫描失败：${String(err)}`);
    } finally {
      if (!signal?.aborted) setSessionsLoading(false);
    }
  }, [effectiveProject, taskId]);

  useEffect(() => {
    const controller = new AbortController();
    void refreshLease(controller.signal);
    void getTaskWorktreeFollowup(effectiveProject, taskId, { signal: controller.signal })
      .then((resp) => { if (!controller.signal.aborted) setFollowup(resp); })
      .catch(() => { /* optional worktree inspection */ });
    return () => controller.abort();
  }, [refreshLease, effectiveProject, taskId]);

  const refreshCatalog = useCallback(async (signal?: AbortSignal) => {
    setCatalogLoading(true);
    try {
      const resp = await listProjectSessionCatalog(effectiveProject, { taskId, signal });
      setCatalogEntries(resp.sessions ?? []);
    } catch {
      /* catalog projection is optional */
    } finally {
      if (!signal?.aborted) setCatalogLoading(false);
    }
  }, [effectiveProject, taskId]);

  useEffect(() => {
    if (!sessionsOpen) return;
    const controller = new AbortController();
    void refreshSessions(controller.signal);
    return () => controller.abort();
  }, [sessionsOpen, refreshSessions]);

  useEffect(() => {
    if (!catalogOpen) return;
    const controller = new AbortController();
    void refreshCatalog(controller.signal);
    return () => controller.abort();
  }, [catalogOpen, refreshCatalog]);

  async function onTakeover() {
    if (!roleInstance) return;
    setLeaseBusy(true);
    setLeaseNotice("");
    try {
      const resp = await requestRoleTakeover(effectiveProject, roleInstance, {
        owner: "human_terminal",
        task_id: taskId,
        reason: `kanban takeover for ${taskId}`,
      });
      if (!resp.ok) {
        setLeaseNotice(resp.error || resp.reason || "接管失败（请确认 Web 动作令牌或当前租约状态）");
        if (resp.lease) setLease(resp.lease);
      } else if (resp.lease) {
        setLease(resp.lease);
        setLeaseNotice("已冻结 Kernel 自动派发，当前由人工终端独占写权限。");
      }
    } catch (err) {
      setLeaseNotice(`接管请求失败：${String(err)}`);
    } finally {
      setLeaseBusy(false);
    }
  }

  async function onRelease() {
    if (!roleInstance || !lease) return;
    setLeaseBusy(true);
    setLeaseNotice("");
    try {
      const resp = await releaseRoleTakeover(effectiveProject, roleInstance, {
        expected_generation: lease.lease_generation,
        task_id: taskId,
      });
      if (!resp.ok) {
        setLeaseNotice(resp.error || resp.reason || "归还控制权失败（租约代次不匹配或无权限）");
        if (resp.lease) setLease(resp.lease);
      } else if (resp.lease) {
        setLease(resp.lease);
        setLeaseNotice("已归还 Kernel 自动调度权限。");
      }
    } catch (err) {
      setLeaseNotice(`归还请求失败：${String(err)}`);
    } finally {
      setLeaseBusy(false);
    }
  }

  async function onAdopt(candidate: NativeSessionCandidate) {
    setAdoptBusyId(candidate.provider_session_id);
    setAdoptNotice("");
    try {
      const resp = await adoptTaskNativeSession(effectiveProject, taskId, {
        provider: candidate.provider,
        provider_session_id: candidate.provider_session_id,
        cwd: candidate.cwd,
        stage: resumeStage || "impl",
        workflow_run_id: workflowRunId || "manual",
      });
      if (!resp.ok) {
        setAdoptNotice(resp.error || resp.reason || "纳管失败（需有效令牌且会话无活跃写锁）");
      } else {
        setAdoptNotice(`已纳管会话 ${candidate.provider_session_id.slice(0, 12)}（记账起点：${resp.binding?.billing_started_at || "当前"}）`);
        await refreshSessions();
      }
    } catch (err) {
      setAdoptNotice(`纳管请求失败：${String(err)}`);
    } finally {
      setAdoptBusyId("");
    }
  }

  async function onTargetedResume() {
    setResumeBusy(true);
    setResumeNotice("");
    try {
      const resp = await resumeTaskSession(effectiveProject, taskId, {
        stage: resumeStage || undefined,
        workflow_run_id: workflowRunId || undefined,
        role_instance: roleInstance || undefined,
        mode: resumeMode,
      });
      setResumeResult(resp);
      if (!resp.ok) {
        setResumeNotice(resp.error || resp.reason || "恢复失败（请检查令牌、活跃接管锁或原生历史）");
      } else {
        setResumeNotice("");
        if (sessionsOpen) await refreshSessions();
      }
    } catch (err) {
      setResumeNotice(`定向恢复请求失败：${String(err)}`);
    } finally {
      setResumeBusy(false);
    }
  }

  async function onResumeInWebTerminal() {
    setTerminalResumeBusy(true);
    setResumeNotice("");
    try {
      const canReusePlan =
        Boolean(resumeResult?.ok)
        && resumeResult?.resolved_mode === "native"
        && (!resumeStage || resumeResult?.stage === resumeStage);
      const plan = canReusePlan && resumeResult
        ? resumeResult
        : await resumeTaskSession(effectiveProject, taskId, {
            stage: resumeStage || undefined,
            workflow_run_id: workflowRunId || undefined,
            role_instance: roleInstance || undefined,
            mode: "native",
          });
      setResumeResult(plan);
      if (!plan.ok || plan.resolved_mode !== "native") {
        setResumeNotice(plan.error || plan.reason || "无法在 Web Terminal 原生续接（未找到可复用的原生会话）");
        return;
      }
      const provider = (plan.provider || "codex") as TerminalProvider;
      const resolvedStage = plan.stage || resumeStage || "impl";
      const safeSlot = `resume-${taskId}-${resolvedStage}`.replace(/[^A-Za-z0-9_.-]+/g, "-").slice(0, 60);
      const resp = await createTerminalSession(
        effectiveProject,
        provider,
        safeSlot,
        `${taskId} 原会话 (${resolvedStage})`,
        {
          linked_task_id: taskId,
          linked_binding_key: plan.binding_key || undefined,
          link_mode: "resume",
          stage: resolvedStage,
          resume_native: true,
        },
      );
      if (!resp.session) {
        setResumeNotice(resp.reason || "Web Terminal 原会话启动失败");
      } else {
        setResumeNotice(`已在 Web Terminal 启动原会话 ${resp.session.session_id}（请切换至 Terminal 标签页操作）`);
        if (catalogOpen) await refreshCatalog();
      }
    } catch (err) {
      setResumeNotice(`Web Terminal 续接失败：${String(err)}`);
    } finally {
      setTerminalResumeBusy(false);
    }
  }

  async function onReintegrateFollowup() {
    setReintegrateBusy(true);
    setReintegrateNotice("");
    try {
      const resp = await reintegrateTaskWorktree(effectiveProject, taskId);
      if (!resp.ok) {
        setReintegrateNotice(resp.error || resp.reason || "重验或重新合入失败");
      } else {
        setReintegrateNotice(`已验证并重新合入 ${resp.target_branch}（${(resp.integrated_commit || "").slice(0, 8)}）`);
        const refreshed = await getTaskWorktreeFollowup(effectiveProject, taskId);
        setFollowup(refreshed);
      }
    } catch (err) {
      setReintegrateNotice(`重新合入失败：${String(err)}`);
    } finally {
      setReintegrateBusy(false);
    }
  }

  const writeOwner = lease?.write_owner || "kernel";
  const isTakenOver = writeOwner !== "kernel";
  const resumeCmd = formatResumeCommand(lease?.resume_argv);
  const targetedSummary = summarizeTargetedResume(resumeResult);
  const { taskBindings, adoptableManual } = partitionProjectSessions(sessions, bindings, taskId);

  return <section className="session-control-panel" data-testid="task-session-control-panel">
    <h2>会话控制与接管</h2>

    {roleInstance && <div className="session-lease-box" data-testid="session-takeover-box">
      <div className="session-lease-head">
        <span className="mono">{roleInstance}</span>
        <span className={`badge ${isTakenOver ? "badge-warn" : "badge-ok"}`}>
          {isTakenOver ? `人工接管 · g${lease?.lease_generation ?? 0}` : "Kernel 托管"}
        </span>
      </div>
      {lease?.provider_session_id && (
        <p className="session-meta-line mono" title={lease.provider_session_id}>
          {lease.provider || "provider"}: {lease.provider_session_id.slice(0, 16)}
        </p>
      )}
      {isTakenOver && resumeCmd && (
        <div className="session-resume-cmd">
          <code className="mono">{resumeCmd}</code>
          <button
            type="button"
            className="icon-button"
            onClick={() => { void navigator.clipboard?.writeText(resumeCmd); }}
          >
            复制续接命令
          </button>
        </div>
      )}
      <div className="button-row">
        {!isTakenOver ? (
          <button
            type="button"
            className="icon-button"
            disabled={leaseBusy}
            onClick={onTakeover}
            data-testid="btn-request-takeover"
          >
            {leaseBusy ? "处理中…" : "接管会话（暂停自动派发）"}
          </button>
        ) : (
          <button
            type="button"
            className="icon-button"
            disabled={leaseBusy}
            onClick={onRelease}
            data-testid="btn-release-takeover"
          >
            {leaseBusy ? "处理中…" : "归还 Kernel 控制权"}
          </button>
        )}
      </div>
      {leaseNotice && <p role="status" className="session-notice">{leaseNotice}</p>}
    </div>}

    <div className="session-lease-box" data-testid="session-targeted-resume-box">
      <div className="session-resume-fields">
        <strong>重启后定向恢复</strong>
        <label>
          阶段
          <select
            aria-label="定向恢复阶段"
            value={resumeStage}
            onChange={(event) => {
              setResumeStage(event.target.value);
              setResumeResult(null);
            }}
          >
            <option value="">自动（优先实现）</option>
            <option value="impl">实现（impl）</option>
            <option value="verify">验证（verify）</option>
          </select>
        </label>
        <label>
          模式
          <select
            aria-label="定向恢复模式"
            value={resumeMode}
            onChange={(event) => setResumeMode(event.target.value as "auto" | "native" | "handoff")}
          >
            <option value="auto">自动（优先原生）</option>
            <option value="native">仅原生续接</option>
            <option value="handoff">用交接单新开</option>
          </select>
        </label>
        {resumeMode === "auto" && (
          <p className="session-meta-line muted">原生会话不可用时，用交接单新开。</p>
        )}
      </div>
      <div className="button-row">
        <button
          type="button"
          className="icon-button"
          disabled={resumeBusy}
          onClick={() => { void onTargetedResume(); }}
          data-testid="btn-targeted-resume"
        >
          {resumeBusy ? "生成恢复计划…" : "重启后恢复本任务会话"}
        </button>
        <button
          type="button"
          className="icon-button"
          disabled={terminalResumeBusy}
          onClick={() => { void onResumeInWebTerminal(); }}
          data-testid="btn-resume-web-terminal"
        >
          {terminalResumeBusy ? "正在打开原会话终端…" : "在 Web Terminal 续接原会话"}
        </button>
      </div>
      {resumeResult?.ok && (
        <div className="session-resume-cmd" data-testid="targeted-resume-result">
          <div className="session-lease-head">
            <span className={`badge badge-${targetedSummary.tone}`}>{targetedSummary.modeBadge}</span>
            <span className="mono">{resumeResult.provider}</span>
          </div>
          {targetedSummary.fallbackLabel && <p className="session-notice">{targetedSummary.fallbackLabel}</p>}
          {resumeResult.cwd && <small className="mono session-cwd">cwd: {resumeResult.cwd}</small>}
          {targetedSummary.permissionSummary && (
            <small className="muted">权限基线：{targetedSummary.permissionSummary}</small>
          )}
          {targetedSummary.command && <>
            <code className="mono">{targetedSummary.command}</code>
            <button
              type="button"
              className="icon-button"
              onClick={() => { void navigator.clipboard?.writeText(targetedSummary.command); }}
            >
              复制恢复命令
            </button>
          </>}
        </div>
      )}
      {resumeNotice && <p role="status" className="session-notice">{resumeNotice}</p>}
    </div>

    {followup?.has_changes && (
      <div className="session-lease-box" data-testid="task-worktree-followup-box">
        <div className="session-lease-head">
          <strong>原任务 Worktree 未合入改动</strong>
          <span className="badge badge-warn">
            {followup.dirty_files.length} 脏文件 · {followup.ahead_commits.length} 新提交 → {followup.target_branch}
          </span>
        </div>
        <div className="button-row">
          <button
            type="button"
            className="icon-button"
            disabled={reintegrateBusy}
            onClick={() => { void onReintegrateFollowup(); }}
            data-testid="btn-reintegrate-worktree"
          >
            {reintegrateBusy ? "正在验证并合入…" : `重验并重新合入 ${followup.target_branch}`}
          </button>
        </div>
        {reintegrateNotice && <p role="status" className="session-notice">{reintegrateNotice}</p>}
      </div>
    )}

    <details
      className="session-adopt-disclosure"
      open={sessionsOpen}
      onToggle={(event) => setSessionsOpen(event.currentTarget.open)}
      data-testid="session-adopt-disclosure"
    >
      <summary>纳管项目手工会话</summary>
      <div className="session-adopt-body">
        {homeScope && <p className="muted session-meta-line">Provider Home 模式：{homeScope}</p>}
        {sessionsLoading && <p role="status">正在扫描当前项目授权会话…</p>}
        {!sessionsLoading && taskBindings.length > 0 && <div className="session-group">
          <h3>已绑定到本任务</h3>
          <ul className="session-list">
            {taskBindings.map((item) => (
              <li key={item.binding_key} className="session-item">
                <span className="badge badge-info">{item.binding_source || "bound"}</span>
                <span className="mono">{item.provider}:{String(item.provider_session_id || "").slice(0, 14)}</span>
                {item.billing_started_at && <small className="muted">计费起点 {item.billing_started_at}</small>}
              </li>
            ))}
          </ul>
        </div>}

        {!sessionsLoading && <div className="session-group">
          <div className="session-lease-head">
            <h3>可纳管手工会话（{adoptableManual.length}）</h3>
            <button type="button" className="icon-button" onClick={() => { void refreshSessions(); }}>刷新</button>
          </div>
          {adoptableManual.length === 0 ? (
            <p className="muted session-meta-line">当前项目目录与登记工作树下暂无未绑定的手工 CLI 会话。</p>
          ) : (
            <ul className="session-list">
              {adoptableManual.map((candidate) => (
                <li key={`${candidate.provider}:${candidate.provider_session_id}`} className="session-item">
                  <div className="session-lease-head">
                    <span className="badge badge-muted">{candidate.provider}</span>
                    <span className="mono">{candidate.provider_session_id.slice(0, 14)}</span>
                  </div>
                  <small className="mono session-cwd" title={candidate.cwd}>{candidate.cwd}</small>
                  <button
                    type="button"
                    className="icon-button"
                    disabled={adoptBusyId === candidate.provider_session_id}
                    onClick={() => { void onAdopt(candidate); }}
                    data-testid={`btn-adopt-${candidate.provider_session_id}`}
                  >
                    {adoptBusyId === candidate.provider_session_id ? "绑定中…" : "绑定到本任务"}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>}
        {adoptNotice && <p role="status" className="session-notice">{adoptNotice}</p>}
      </div>
    </details>

    <details
      className="session-adopt-disclosure"
      open={catalogOpen}
      onToggle={(event) => setCatalogOpen(event.currentTarget.open)}
      data-testid="session-catalog-disclosure"
    >
      <summary>本任务全关联会话目录（Workflow / Agent / Terminal）</summary>
      <div className="session-adopt-body">
        <div className="session-lease-head">
          <span className="muted">共 {catalogEntries.length} 条记录</span>
          <button type="button" className="icon-button" onClick={() => { void refreshCatalog(); }}>刷新</button>
        </div>
        {catalogLoading && <p role="status">正在汇总三域会话目录…</p>}
        {!catalogLoading && catalogEntries.length === 0 && (
          <p className="muted session-meta-line">暂未记录与本任务关联的 Workflow、Agent 或 Web Terminal 会话。</p>
        )}
        {!catalogLoading && catalogEntries.length > 0 && (
          <ul className="session-list">
            {catalogEntries.map((item) => (
              <li key={item.zf_session_key} className="session-item">
                <div className="session-lease-head">
                  <span className="badge badge-info">{item.entry_kind}</span>
                  <span className={`badge ${item.status === "active" ? "badge-ok" : item.status === "taken_over" ? "badge-warn" : "badge-muted"}`}>
                    {item.status}{item.link_mode ? ` · ${item.link_mode}` : ""}
                  </span>
                </div>
                <span className="mono">{item.zf_session_key}</span>
                {item.provider_session_id && (
                  <small className="mono muted" title={item.provider_session_id}>
                    {item.provider || "provider"}: {item.provider_session_id.slice(0, 18)}
                  </small>
                )}
                {item.resume_command && (
                  <button
                    type="button"
                    className="icon-button"
                    onClick={() => { void navigator.clipboard?.writeText(item.resume_command || ""); }}
                  >
                    复制定点恢复命令
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  </section>;
}
