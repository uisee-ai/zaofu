import type { WorkflowRequestDetail } from "../../api/types";

export function reviewBinding(detail: WorkflowRequestDetail): Record<string, unknown> {
  const request = detail.result || {};
  return { request_id: request.request_id, revision: request.revision, proposal_digest: request.proposal_digest || detail.proposal?.proposal_digest };
}
export function reviewablePreview(detail: WorkflowRequestDetail): boolean {
  const request = detail.result || {};
  const proposal = detail.proposal;
  // Automatic preparation can stop after persisting a blocked preview.
  // Only offer repair for the original, version-bound scope diagnostic.
  const scopeStop = request.status === "preparation_failed" && !!proposal?.proposal_digest
    && !!request.request_id && request.request_id === proposal.request_id
    && request.revision != null && request.revision === proposal.request_revision
    && (!request.proposal_digest || request.proposal_digest === proposal.proposal_digest)
    && Array.isArray(proposal.blockers) && proposal.blockers.some(b => b?.kind === "light_verification_scope");
  return !detail.lifecycle?.submitted && !detail.links?.run_id && !request.run_id
    && (request.status === "proposed" || ((request.status === "ready" || scopeStop) && proposal?.approval_status === "blocked"));
}
export function previewUnavailableReason(detail: WorkflowRequestDetail, actionReady: boolean): string {
  if (!actionReady) return "当前页面没有 Agent 调用权限，请启用写入访问后再发送。";
  if (discussablePreview(detail) && !reviewablePreview(detail)) return "当前 Workflow 已启动，YAML 已冻结；可以提问讨论，修改需创建新的 Workflow 预览。";
  if (!reviewablePreview(detail)) return "当前没有可编辑的 YAML，请先完成澄清并生成新的 Workflow 预览。";
  return "";
}
export function discussablePreview(detail: WorkflowRequestDetail): boolean {
  const snapshot = detail.artifacts?.effective_config;
  const yaml = snapshot && typeof snapshot === "object" && "yaml" in snapshot ? snapshot.yaml : null;
  return reviewablePreview(detail) || Boolean(
    (detail.lifecycle?.submitted || detail.links?.run_id || detail.result?.run_id)
    && typeof yaml === "string" && yaml.trim(),
  );
}
export function reviewText(value: unknown): string {
  return typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value, null, 2);
}
export function previewQuote(selection: Selection | null, root: HTMLElement | null): { field: string; text: string; start: number; end: number } | null {
  if (!selection || selection.isCollapsed || !root || selection.rangeCount !== 1) return null;
  const range = selection.getRangeAt(0);
  const element = (node: Node) => node.nodeType === 1 ? node as Element : node.parentElement;
  const start = element(range.startContainer)?.closest<HTMLElement>("[data-review-field]");
  const end = element(range.endContainer)?.closest<HTMLElement>("[data-review-field]");
  const text = selection.toString();
  if (!start || start !== end || !root.contains(start) || !text.trim()) return null;
  const prefix = range.cloneRange();
  prefix.selectNodeContents(start); prefix.setEnd(range.startContainer, range.startOffset);
  const offset = Array.from(prefix.toString()).length;
  return { field: start.dataset.reviewField || "", text, start: offset, end: offset + Array.from(text).length };
}
export function reviewFieldLabel(field: string): string {
  if (field.includes(".workflow.plan_approval")) return "计划生成后等待审批";
  if (field === "execution_plan") return "执行计划";
  const parts = field.split(".");
  if (["deliveryPolicy", "delivery_policy"].includes(parts[2])) return "执行配置 · 产出方式";
  if (["roleDefaults", "role_defaults"].includes(parts[2])) return "执行配置 · 模型（model）";
  if (["roleSkillBundles", "role_skill_bundles"].includes(parts[2])) return `执行配置 · ${parts[3]} skills`;
  if (parts[0] === "requirement") {
    const label = ({ objective: "目标", acceptance: "验收条件", constraints: "约束", open_questions: "待澄清问题" } as Record<string, string>)[parts[1]] || "需求";
    return parts.length > 2 ? `${label} ${Number(parts[2]) + 1}` : label;
  }
  return ({ lanes: "执行配置 · 并行任务数", strictness: "执行配置 · 验证严格度", backend: "执行配置 · 执行 Provider", verifyBackend: "执行配置 · 验证 Provider", topology: "执行配置 · 流程结构" } as Record<string, string>)[parts[2]] || "执行配置";
}
