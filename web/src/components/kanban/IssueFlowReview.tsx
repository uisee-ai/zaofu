import { useEffect, useState } from "react";
import { ArrowRight, GitBranch } from "lucide-react";
import { getWorkflowRequests, postAction } from "../../api/client";

const states: Record<string, string> = {
  synthesis_queued: "已排队，等待编排", synthesis_running: "正在生成方案",
  preparation_failed: "方案生成失败", preparation_blocked: "需要处理阻塞",
  clarifying: "需要补充信息", proposed: "方案待审阅", running: "工作流执行中",
  submitted: "已提交，等待运行", completed: "工作流已结束",
};

export function IssueFlowReview({ taskId, projectId, enabled }: {
  taskId: string; projectId: string; enabled: boolean;
}) {
  const [request, setRequest] = useState({ id: "", status: "" });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const retry = ["preparation_failed", "preparation_blocked"].includes(request.status);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer = 0;
    async function refresh() {
      try {
        const { items } = await getWorkflowRequests(projectId, signal);
        const row = items.find(item => item.task_id === taskId && item.kind === "issue");
        if (!row?.request_id || signal.aborted) return;
        const status = String(row.status);
        setRequest({ id: String(row.request_id), status });
        if (["synthesis_running", "synthesis_queued"].includes(status)) {
          timer = window.setTimeout(refresh, 4000);
        }
      } catch {
        if (!signal.aborted) setError("暂时无法读取评审进度，请刷新任务。");
      }
    }
    if (!pending) void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [projectId, taskId, pending]);

  async function prepare() {
    if (!enabled || pending) return;
    setPending(true);
    setError("");
    try {
      const response = await postAction("workflow-request", {
        task_id: taskId, prepare_issue_flow: true, ...(retry && { retry_failed: true }),
      }, projectId);
      if (response.request_id) setRequest({ id: response.request_id, status: response.status });
      if (!response.ok) setError(["issue_delivery_route_required", "issue_light_route_required"].includes(response.reason)
        ? "项目缺少可用的 IssueFlow。请在 zf.yaml 中配置 light 拓扑或阻塞式任务管道，再准备方案。"
        : response.reason === "issue_patch_requires_pinned_light_writer"
        ? "交接含未提交的修改，需要轻量 IssueFlow 绑定唯一写入者。请在 zf.yaml 中选择 light 拓扑。"
        : response.reason === "issue_patch_worktree_required"
        ? "交接包含未提交的修改。请在 zf.yaml 的 runtime.workdirs 中设置 enabled: true 和 mode: worktree，再准备方案。原工作树不会被覆盖。"
        : response.reason === "wrc_requires_blocking_task_pipeline"
        ? "当前调度配置要求阻塞式任务管道。请先核对项目的工作流配置，再准备轻量方案。"
        : response.reason || "无法准备方案，请核对任务和交接记录。");
    } catch {
      setError("未收到回执。请先核对工作流进度，再决定是否重试。");
    } finally {
      setPending(false);
    }
  }

  return <div className="reader-issue-review">
    <div className="reader-followup-row">
      <div><strong><GitBranch size={15} /> IssueFlow</strong>
        <p role="status">{request.id ? states[request.status] || "已关联工作流" : "准备方案后需审阅并确认执行。"}</p></div>
      {request.id && <a href={"?page=workflows&" + new URLSearchParams({ project: projectId, request: request.id })}>
        查看方案 <ArrowRight size={14} /></a>}
      {(!request.id || retry) && <button type="button" disabled={!enabled || pending} onClick={() => void prepare()}>
        {pending ? "正在提交…" : retry ? "重新准备" : "准备工作流方案"}</button>}
    </div>
    {!request.id && <small>需配置轻量 IssueFlow 或阻塞式任务管道。含未提交修改的交接需使用轻量模式和独立工作树。</small>}
    {!enabled && !request.id && <small>解锁操作权限后可准备方案。</small>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
