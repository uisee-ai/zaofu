import { useRef, useState } from "react";
import { AlertTriangle, Check, GitBranch, Maximize2, ShieldAlert, X } from "lucide-react";
import { createPortal } from "react-dom";
import type { WebChatInteraction } from "../../api/types";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotInteractionController } from "./useMainBotInteractions";
import { useTeamText } from "./useAgentTeam";
import { ProjectWriteApproval, projectWriteInput } from "./ProjectWriteApproval";
import ProjectEditApproval from "./ProjectEditApproval";
import "./ToolApprovalCard.css";

const asRecord = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const text = (value: unknown) => typeof value === "string" ? value : "";

function patchFiles(input: unknown) {
  const { changes, kind, rawInput } = asRecord(input);
  if (Array.isArray(changes)) {
    const files = changes.map(change => {
      const { path, diff, kind } = asRecord(change);
      const action = asRecord(kind);
      return { path: text(path), diff: text(diff), type: text(action.type), to: text(action.move_path) || text(action.movePath) };
    });
    // Never give a partial summary when the provider supplied an unfamiliar patch shape.
    return files.every(file => file.path && file.diff && ["add", "delete", "update"].includes(file.type)) ? files : [];
  }
  const raw = asRecord(rawInput);
  return kind === "edit" && text(raw.Path) && text(raw.Content)
    ? [{ path: text(raw.Path), diff: text(raw.Content), type: "edit", to: "" }] : [];
}

interface ToolApprovalProps {
  interaction: WebChatInteraction;
  busy: boolean;
  error?: string;
  answer: MainBotInteractionController["onAnswerToolApproval"];
}

export default function ToolApprovalCard({ projectId, ...props }: ToolApprovalProps & { projectId?: string }) {
  const { t } = useUiPreferences();
  const { interaction, busy, error, answer } = props;
  const req = asRecord(interaction.request);
  const file = projectWriteInput(req);
  // Unknown project_edit payloads stay in the review card, where only decline is available.
  if (text(req.tool).trim() !== "project_edit" && !(file && projectId)) return <GenericToolApproval {...props} />;
  const review = {
    workspace: text(req.workspace).trim() || projectId || "", backend: text(req.backend).trim(), busy, error: error || "",
    onDecision: (decision: "allow_once" | "decline", words?: string) => answer(interaction, decision, words),
  };
  return (
    <div className="mb-approval-card" role="region" aria-label={t("Approval required")}
      data-recovery-id={interaction.interaction_id} data-recovery-revision={interaction.revision}
      data-recovery-digest={interaction.request_digest || ""} data-testid={`mb-approval-card-${interaction.interaction_id}`}>
      {file && projectId ? <ProjectWriteApproval input={file} projectId={projectId} {...review} /> :
        <ProjectEditApproval request={projectId && text(interaction.request_digest).trim() ? req : {}} {...review} />}
    </div>
  );
}

function GenericToolApproval({ interaction, busy, error, answer }: ToolApprovalProps) {
  const { t } = useUiPreferences();
  const l = useTeamText();
  const [mode, setMode] = useState<"review" | "decline" | "session">("review");
  const reader = useRef<HTMLDialogElement>(null);
  const [reading, setReading] = useState(false);
  const [reason, setReason] = useState("");
  const req = asRecord(interaction.request);
  const provider = req.origin === "provider_tool";
  const tool = text(req.tool) || interaction.kind;
  const directory = provider && tool === "read_directory" && text(req.directory_command)
    ? text(asRecord(req.input).directory) : "";
  const files = provider ? patchFiles(req.input) : [];
  const parents = provider && asRecord(req.input).create_directories;
  const directories = Array.isArray(parents) ? parents.map(text).filter(Boolean) : [];
  const target = [text(req.workspace), text(req.team_branch)].filter(Boolean).join(" / ");
  const actor = text(req.team_member) || text(req.backend);
  const raw = provider ? JSON.stringify(req.input, null, 2) : text(req.command) || text(req.summary) || text(req.question);
  const verb = (file: typeof files[number]) => file.to ? l("移动", "Move")
    : file.type === "add" ? l("新增", "Add") : file.type === "delete" ? l("删除", "Delete") : l("修改", "Edit");
  const title = files.length === 1
    ? verb(files[0]) + " " + files[0].path.split(/[\\/]/).pop()
    : files.length ? l("变更 " + files.length + " 个文件", "Change " + files.length + " files") : tool;
  const preview = files.length > 0 && (
      <div className="tool-files">
        {directories.length > 0 && <div className="tool-path">
          <b>{l("将创建目录", "Create directories")}</b><bdi>{directories.join(" · ")}</bdi>
        </div>}
        {files.map((file, index) => <div key={index}>
          <div className="tool-path"><b>{verb(file)}</b><bdi>{file.path}{file.to && " → " + file.to}</bdi></div>
          <pre className="mono">{file.diff.replace(/\n$/, "").split("\n").map((line, i) => {
            const change = file.type === "add" ? "+" : file.type === "delete" ? "-" :
              file.type === "update" && /^[+-]/.test(line) ? line[0] : "";
            return <span key={i} data-change={change}>{file.type === "add" || file.type === "delete" ? change + " " : ""}{line}{"\n"}</span>;
          })}</pre>
        </div>)}
      </div>
  );
  const sessionAllowed = !provider || req.session_allowed === true;
  return <section className="mb-approval-card tool-review" aria-label={t("Approval required")}
    data-recovery-id={interaction.interaction_id} data-recovery-revision={interaction.revision}
    data-recovery-digest={interaction.request_digest || ""} data-testid={"mb-approval-card-" + interaction.interaction_id}>
    <header>
      <span className="mb-approval-badge"><ShieldAlert size={14}/>{t("Approval required")}</span>
      <span>{[actor, "v" + interaction.revision].filter(Boolean).join(" · ")}</span>
    </header>
    <strong className="tool-title">{directory ? l("允许只读访问其他目录？", "Allow read-only access outside this project?") : title}</strong>
    {target && <div className="tool-target"><GitBranch size={14}/><bdi>{target}</bdi></div>}
    {text(req.team_brief) && <details><summary>{l("查看派工原文", "Original assignment")}</summary>
      <p>{text(req.team_brief)}</p></details>}
    {directory ? <div data-testid="mb-directory-approval">
      <bdi className="mono">{directory}</bdi>
      <p>{l("仅一次会运行下方命令。本会话授权可重复读取该目录，不能写入。", "Allow once runs the command below. A session grant permits further reads of this directory, never writes.")}</p>
      <pre className="mb-approval-cmd mono">{text(req.directory_command)}</pre>
    </div> : files.length > 0 ? <>
      <div className="tool-file-bar">
        <span>{l("文件变更", "Changes")} · {files.length}</span>
        <button type="button" data-testid="tool-expand" onClick={() => {
          setReading(true);
          reader.current?.showModal();
        }}><Maximize2 size={13}/>{l("展开审阅", "Expand diff")}</button>
      </div>
      <div data-testid="tool-files">{preview}</div>
      {createPortal(<dialog className="tool-reader" ref={reader} aria-label={title} onClose={() => setReading(false)}>
        <header><div><strong>{title}</strong><small>{actor} · {target} · v{interaction.revision}</small></div>
          <button type="button" onClick={() => reader.current?.close()}>{l("返回审批", "Back to review")}<X size={15}/></button>
        </header>
        {reading && <div className="tool-read-body">
          {text(req.team_brief) && <p>{text(req.team_brief)}</p>}
          {preview}
        </div>}
      </dialog>, document.body)}
      <details><summary>{l("原始请求", "Original request")} · {text(req.backend)} · {tool}</summary>
        <pre className="mb-approval-cmd mono">{raw}</pre></details>
    </> : <>
      <small>{[text(req.backend), text(req.workspace), tool].filter(Boolean).join(" · ")}</small>
      {raw && <pre className="mb-approval-cmd mono">{raw}</pre>}
    </>}
    {error && <div className="mb-interaction-error" role="alert"><AlertTriangle size={13}/>{error}</div>}
    {mode === "decline" && <label>{l("本次操作将被拒绝。可以告诉 Agent 下一步怎么做。", "This action will be declined. Optionally tell the agent what to do next.")}
      <textarea autoFocus rows={2} className="mb-inline-input" data-testid="mb-decline-words-input" disabled={busy}
        placeholder={t("Decline with instructions (optional)…")} value={reason} onChange={e => setReason(e.target.value)}/>
    </label>}
    {mode === "session" && sessionAllowed && <p role="status">{directory
      ? l("可在权限菜单中随时撤销后续访问。", "Revoke future reads in Permissions at any time.") : provider
      ? l("本次会话中，完全相同的参数可再次执行，无需重复审批。", "Identical inputs may run again without approval during this session.")
      : l("此授权在本次会话持续生效。", "This permission lasts for the session.")}</p>}
    <footer className="mb-approval-actions">
      {mode === "review" ? <>
        {sessionAllowed && <button type="button" className="tool-other" disabled={busy} data-testid="mb-session-options"
          onClick={() => setMode("session")}>{l("会话授权…", "Session permissions…")}</button>}
        <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={busy} data-testid="mb-decline-open"
          onClick={() => setMode("decline")}><X size={14}/>{t("Decline")}</button>
        <button type="button" className="mb-btn-primary mb-btn-sm" data-testid="mb-approve-once-btn"
          disabled={busy} onClick={() => void answer(interaction, "allow_once")}><Check size={14}/>{t("Allow once")}</button>
      </> : <>
        <button type="button" className="mb-btn-ghost mb-btn-sm" disabled={busy} onClick={() => setMode("review")}>{l("取消", "Cancel")}</button>
        {mode === "decline" ? <button type="button" className="mb-btn-danger-ghost mb-btn-sm" data-testid="mb-decline-btn"
          disabled={busy} onClick={() => void answer(interaction, "decline", reason)}>{l("确认拒绝", "Confirm decline")}</button>
          : sessionAllowed && <button type="button" className="mb-btn-primary mb-btn-sm" data-testid="mb-approve-session-btn"
            disabled={busy} onClick={() => void answer(interaction, "allow_session")}>{directory ? l("本会话允许读取", "Allow reads this session") : provider ? t("Same inputs this session") : t("Allow session")}</button>}
      </>}
    </footer>
  </section>;
}
