export type PreviewProfile = "markdown" | "code" | "diff" | "log" | "json" | "yaml" | "trace" | "artifact" | "report" | "text";

export interface PreviewItem {
  kind: string;
  id: string;
  name: string;
  meta: string;
  profile: PreviewProfile;
  ref: Record<string, unknown>;
}

export function previewItemsFromRefs(refs?: Record<string, unknown>): PreviewItem[] {
  if (!refs) return [];
  const items: PreviewItem[] = [];
  for (const { kind, item } of refGroups(refs)) {
    const name = refString(item, "name") || refString(item, "filename") || refString(item, "path") || refString(item, "ref");
    const id = (
      refString(item, "attachment_id")
      || refString(item, "artifact_id")
      || refString(item, "event_id")
      || refString(item, "id")
      || name
    );
    const mime = refString(item, "mime") || refString(item, "type") || refString(item, "content_type") || refString(item, "kind");
    const profile = previewProfileForRef({ ...item, kind: mime || kind, path: name || refString(item, "path") });
    items.push({
      kind,
      id,
      name: name || id || kind,
      meta: [profile, mime, refSizeLabel(Number(item.size ?? item.bytes ?? 0)), kind === "attachment" && !refString(item, "uri") ? "正文不可用，请重新上传" : ""].filter(Boolean).join(" / "),
      profile,
      ref: item,
    });
  }
  for (const key of ["task_id", "trace_id", "event_id", "source_event_id", "request_event_id", "channel_last_event_id", "artifact_id", "path", "file", "report_id", "snapshot_ref", "provider_session_id"]) {
    const value = refs[key];
    if (typeof value !== "string" || !value.trim()) continue;
    const profile = previewProfileForRef({ [key]: value, path: value, kind: key });
    items.push({
      kind: key,
      id: value,
      name: value,
      meta: profile,
      profile,
      ref: { [key]: value },
    });
  }
  return dedupePreviewItems(items);
}

export function previewProfileForRef(ref: Record<string, unknown>): PreviewProfile {
  const path = refString(ref, "path") || refString(ref, "file") || refString(ref, "name") || refString(ref, "filename");
  const kind = `${refString(ref, "kind")} ${refString(ref, "mime")} ${refString(ref, "type")} ${path}`.toLowerCase();
  if (kind.includes("diff") || kind.endsWith(".patch") || kind.endsWith(".diff")) return "diff";
  if (kind.includes("markdown") || kind.endsWith(".md")) return "markdown";
  if (kind.includes("json") || kind.endsWith(".json")) return "json";
  if (kind.includes("yaml") || kind.includes("yml") || kind.endsWith(".yaml") || kind.endsWith(".yml")) return "yaml";
  if (kind.includes("log") || kind.endsWith(".log") || kind.includes("stdout") || kind.includes("stderr")) return "log";
  if (kind.includes("trace") || refString(ref, "trace_id")) return "trace";
  if (kind.includes("report") || refString(ref, "report_id")) return "report";
  if (/\.(py|ts|tsx|js|jsx|rs|go|java|rb|php|css|html|sh|toml|ini|cfg)$/i.test(path)) return "code";
  if (refString(ref, "artifact_id")) return "artifact";
  return "text";
}

export function taskUpdateFields(payload: Record<string, unknown>): Array<[string, unknown]> {
  const fields = ["task_id", "title", "status", "assigned_to", "owner", "blocked_reason", "priority",
    "blocked_by", "skills", "skills_required", "evidence"];
  const rows: Array<[string, unknown]> = fields.filter(key => key in payload).map(key => [key, payload[key]]);
  return rows.concat(Object.entries(recordValue(payload.contract) ?? {}));
}

export function taskCreationImpact(payload: Record<string, unknown>) {
  const constraints = recordValue(payload.contract)?.constraints;
  const prefix = "Workflow version: ";
  const version = Array.isArray(constraints)
    ? constraints.find(row => typeof row === "string" && row.startsWith(prefix))?.slice(prefix.length) : "";
  if (payload.execution_mode === "direct") {
    return { version, description: "Direct · eligible for automatic dispatch", confirm: "Allow automatic dispatch" };
  }
  if (payload.execution_mode === "workflow") {
    if (payload.prepare_workflow === true) {
      return { version, description: "Prepare a preview · approval required to start", confirm: "Create and prepare preview" };
    }
    if (!payload.workflow_plan && !payload.request_id) {
      return { version, description: "Track only · no automatic dispatch", confirm: "Register task only" };
    }
  }
  return { version, description: "", confirm: "Create task" };
}

export function actionImpactRows(action: string, payload: Record<string, unknown>): Array<{ label: string; value: string }> {
  const rows: Array<{ label: string; value: string }> = [];
  const push = (label: string, value: unknown) => {
    const text = value === null || value === undefined || value === "" ? "" : String(value);
    if (text) rows.push({ label, value: text });
  };
  push("action", action);
  if (action === "create-task") {
    push("title", payload.title);
    push("assignee", payload.assigned_to || payload.assignee_id);
    push("verification", recordValue(payload.contract)?.verification);
    const impact = taskCreationImpact(payload);
    push("Execution mode", impact.description);
    push("Workflow version", impact.version);
    if (payload.prepare_workflow === true) {
      push("next", "Prepare Workflow, answer questions, then review YAML before starting");
    }
  } else if (
    action === "channel-create-from-template"
    || action === "channel-create-and-start"
  ) {
    push("name", payload.name || payload.channel_id);
    push("template", payload.template_id);
    if (action === "channel-create-and-start") {
      push("requirement", payload.message || payload.objective || payload.text);
    }
  } else if (action === "channel-profile-register") {
    const profile = payload.profile as Record<string, unknown> | undefined;
    push("项目角色", payload.profile_id);
    push("名称", profile?.display_name);
    push("职责", profile?.persona);
    push("Provider", profile?.provider);
    push("权限", profile?.permission_ceiling || "read_only");
    push("角色说明", payload.role_markdown);
    push("技能", Array.isArray(profile?.skill_refs) ? profile.skill_refs.join(", ") : "无");
    push("参评频道", payload.channel_id);
    push("讨论线程", payload.origin_thread_id);
    push("参评任务", payload.objective);
    push("最终复审", payload.channel_id ? payload.required_reviewer ? "参与" : "专项意见" : "仅注册");
  } else if (action === "channel-discussion-start") {
    push("channel", payload.channel_id);
    push("objective", payload.objective);
  } else if (action === "research-start") {
    push("topic", payload.topic);
    push("task", payload.task_id);
  } else if (action === "research-adopt") {
    push("task", payload.task_id);
    push("artifact", payload.artifact_ref || payload.artifact_digest);
    push("digest", payload.artifact_digest);
  } else if (action === "update-task") {
    for (const [key, value] of taskUpdateFields(payload)) {
      push(key === "task_id" ? "task" : key, typeof value === "object" ? JSON.stringify(value) : value);
    }
  } else if (action === "workflow-invoke") {
    push("workflow", payload.workflow_id || payload.pattern_id || payload.stage_id);
    push("task", payload.task_id);
    push("channel", payload.channel_id);
  } else if (
    action === "workflow-start"
    || action === "task-workflow-start"
  ) {
    push("workflow", payload.route_id);
    push("task", payload.task_id);
    push("objective", payload.objective);
  } else if (action === "idea-to-product") {
    push("objective", payload.objective);
    push("next", "Prepare Workflow, answer questions, then review YAML before starting");
  } else if (action === "workflow-config-propose") {
    push("objective", payload.objective || payload.message);
    push("next", "Records an intent only; no YAML, validation, task or Workflow Preview is created");
  } else {
    for (const key of Object.keys(payload).slice(0, 6)) push(key, payload[key]);
  }
  return rows;
}

function refGroups(refs: Record<string, unknown>): Array<{ kind: string; item: Record<string, unknown> }> {
  const groups: Array<{ kind: string; item: Record<string, unknown> }> = [];
  for (const [key, kind] of [
    ["attachments", "attachment"],
    ["artifacts", "artifact"],
    ["artifact_refs", "artifact"],
    ["preview_refs", "preview"],
    ["report_refs", "report"],
    ["event_refs", "event"],
    ["workflow_refs", "workflow"],
    ["replan_refs", "replan"],
    ["task_refs", "task"],
    ["trace_refs", "trace"],
    ["diff_refs", "diff"],
    ["test_refs", "test"],
    ["log_refs", "log"],
    ["evidence_refs", "evidence"],
    ["source_refs", "source"],
  ] as const) {
    for (const item of asPreviewRefArray(refs[key], kind)) groups.push({ kind, item });
  }
  return groups;
}

function dedupePreviewItems(items: PreviewItem[]): PreviewItem[] {
  const seen = new Set<string>();
  const out: PreviewItem[] = [];
  for (const item of items) {
    const key = `${item.kind}:${item.id}:${item.name}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out;
}

function asRecordArray(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object" && !Array.isArray(item)));
}

function asPreviewRefArray(value: unknown, kind: string): Record<string, unknown>[] {
  if (!Array.isArray(value)) return [];
  const refs: Record<string, unknown>[] = [];
  for (const item of value) {
    if (item && typeof item === "object" && !Array.isArray(item)) {
      refs.push(item as Record<string, unknown>);
      continue;
    }
    if (typeof item !== "string" || !item.trim()) continue;
    refs.push(stringRef(kind, item));
  }
  return refs;
}

function stringRef(kind: string, value: string): Record<string, unknown> {
  if (kind === "task") return { task_id: value, name: value, kind };
  if (kind === "trace") return { trace_id: value, name: value, kind };
  if (kind === "event" || kind === "workflow" || kind === "replan") return { event_id: value, name: value, kind };
  if (kind === "report") return { report_id: value, name: value, kind };
  return { path: value, name: value, kind };
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function refString(item: Record<string, unknown>, key: string): string {
  const value = item[key];
  if (value === null || value === undefined) return "";
  return String(value);
}

function refSizeLabel(value: number): string {
  if (!Number.isFinite(value) || value <= 0) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

/** A Channel-local document target, never a URL or an application route. */
export function localDocumentLink(href: string): PreviewItem | null {
  const anchor = href.match(/#L[1-9]\d{0,7}$/)?.[0];
  if (anchor) href = href.slice(0, -anchor.length);
  if (!href || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#)/i.test(href) || /[?#]/.test(href)) return null;
  if (!/\.(?:md|markdown|txt|json|yaml|yml|csv|log|py|ts|tsx|[cm]?js|jsx|css|html?|go|rs|java|c|cpp|h|sh|toml|sql|rb|vue|png|jpe?g|gif|webp|svg|pdf)$/i.test(href)) return null;
  return { kind: "artifact", id: href, name: href.split("/").at(-1) || href,
    meta: "", profile: /\.(md|markdown)$/i.test(href) ? "markdown" : "text", ref: { path: href, anchor } };
}
