import { useId, useState } from "react";
import { ChevronRight, FileDiff, FileSearch, GitFork, Terminal, Users } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { MainBotRenderedTurn, MainBotTurnPart } from "./types";
import { activityGroups, activityLabel, commandProgram, displayCommand, projectResult, recoveredCalls } from "./responseStatus";

type SemanticPartCategory =
  | "shell"
  | "read"
  | "edit"
  | "subagent"
  | "workflow";

function classifyPart(part: MainBotTurnPart): SemanticPartCategory {
  const kind = String(part.kind || "").toLowerCase();
  const tool = String(part.tool_name || part.title || "").toLowerCase();
  if (kind.includes("subagent") || tool.includes("advisor") || tool.includes("committee") || tool.includes("agent")) {
    return "subagent";
  }
  if (kind.includes("workflow") || tool.includes("workflow") || tool.includes("kanban") || tool.includes("task")) {
    return "workflow";
  }
  if (
    tool.includes("bash")
    || tool.includes("shell")
    || tool.includes("exec")
    || tool.includes("terminal")
    || Boolean(part.command)
  ) {
    return "shell";
  }
  if (
    tool.includes("edit")
    || tool.includes("write")
    || tool.includes("patch")
    || tool.includes("diff")
    || kind.includes("diff")
  ) {
    return "edit";
  }
  return "read";
}

const icons = { shell: Terminal, edit: FileDiff, read: FileSearch, subagent: Users, workflow: GitFork };

function stepKey(part: MainBotTurnPart, index: number) {
  if (part.kind === "status") return "note:" + (part.payload?.commentary_id || part.part_id || index);
  return "action:" + (part.payload?.tool_call_id || part.part_id || index);
}

function StepTime({ value }: { value?: string }) {
  const { language } = useUiPreferences();
  if (!value || !Number.isFinite(Date.parse(value))) return null;
  const date = new Date(value);
  return <time dateTime={value} title={date.toLocaleString(language)} aria-hidden>
    {date.toLocaleTimeString(language, { hour: "2-digit", minute: "2-digit", hour12: false })}
  </time>;
}

function ProjectDetail({ part }: {part: MainBotTurnPart}) {
  const { t } = useUiPreferences();
  const { reason, exit_code: code, requested_count: requested, read_count: read } = projectResult(part);
  if (part.tool_name === "read_skill" && Number.isInteger(requested) && Number.isInteger(read)) {
    return <small>{t("Read {ok} of {total} documents").replace("{ok}", String(read)).replace("{total}", String(requested))}</small>;
  }
  if (part.tool_name === "project_shell" && Number.isInteger(code)) {
    return <small>{t("Command exited with code {code}").replace("{code}", String(code))}</small>;
  }
  if (part.status !== "failed" || !["read_skill", "project_shell"].includes(part.tool_name || "")) return null;
  const explanations = new Map([
    ["skill_unavailable", "Check the selected skill, reference path and read limits."],
    ["timeout", "Command timed out. No changes were applied."],
    ["rejected", "The sandbox rejected the operation."],
    ["authorization", "Check the project authorization for this session."],
    ["snapshot", "Check project size, links and nested repositories."],
    ["admission", "The sandbox could not start or run this command."],
    ["writeback", "Check for conflicting edits or protected files."],
    ["read_only", "Read-only mode discarded the changes."],
    ["boundary", "Search within this project only."],
  ]);
  return <small>{t(explanations.get(String(reason)) || "No detailed error was recorded for this attempt.")}</small>;
}

function ActionDetail({ part, multiple, running, recovered }: {
  part: MainBotTurnPart; multiple: boolean; running: boolean; recovered: boolean;
}) {
  const { t } = useUiPreferences();
  const target = part.command || part.file_path;
  const label = part.command ? displayCommand(part.command).split("\n")[0] : part.file_path || t(activityLabel(part));
  const body = [multiple && target === label && label.length < 48 ? "" : target, part.content || part.text]
    .filter(Boolean).join("\n");
  const status = running ? t("Running") : recovered ? t("Failed, then succeeded on retry")
    : part.status === "failed" ? t("Failed")
    : part.status === "cancelled" ? t("cancelled") : part.status === "unknown" ? t("Result unconfirmed") : "";
  return <div className="mb-action-detail">
    {(multiple || status) && <div className="mb-action-meta">
      {multiple && <span className="mb-part-detail" title={label}>{label}</span>}
      {status && <span className={recovered ? "mb-retried" : part.status === "failed" ? "mb-action-failed" : ""}>{status}</span>}
      {multiple && <StepTime value={part.created_at} />}
    </div>}
    <ProjectDetail part={part} />
    {body && <pre className="mb-part-body mono">{body}</pre>}
  </div>;
}

function ActionGroup({ group, running, recovered, settled }: {
  group: MainBotTurnPart[]; running: MainBotTurnPart[]; recovered: Set<MainBotTurnPart>; settled: boolean;
}) {
  const { t } = useUiPreferences();
  const [expanded, setExpanded] = useState(false);
  const details = useId();
  const first = group[0];
  const current = group.find(p => running.includes(p));
  const resolved = group.filter(p => recovered.has(p)).length;
  const failures = group.filter(p => p.status === "failed").length - resolved;
  const projectTool = first.tool_name === "read_skill" || first.tool_name === "project_shell";
  const category = classifyPart(first);
  const Icon = icons[category];
  const multiple = group.length > 1;
  const canExpand = multiple || (projectTool && (failures > 0 || !!first.payload?.tool_feedback)) || !!(first.command || first.file_path || first.content || first.text || first.status === "unknown");
  const count = String(group.length);
  let label = t(activityLabel(first));
  if (first.command) {
    const program = commandProgram(current?.command || first.command) || t("command");
    if (current) label = multiple ? t("Running {program} · {count} commands") : t("Running {program}");
    else if (group.every(p => p.status === "completed" || p.status === "failed")) {
      label = multiple ? t("Ran {count} commands") : t("Ran {program}");
    } else label = multiple ? t("{count} commands") : program;
    label = label.replace("{program}", program).replace("{count}", count);
  } else if (multiple) label += " × " + count;
  const detail = !multiple && !first.command && (first.file_path?.split("/").at(-1)
    || (first.summary !== first.tool_name ? first.summary : ""));
  return (
    <div className={`mb-part-card cat-${category}${current ? " is-running" : ""}`} data-testid={`mb-part-card-${category}`}>
      <button type="button" className="mb-part-summary" disabled={!canExpand}
        aria-expanded={canExpand ? expanded : undefined} aria-controls={canExpand ? details : undefined}
        onClick={() => setExpanded(open => !open)}>
        <span className="mb-part-icon"><Icon size={16} strokeWidth={1.8} aria-hidden /></span>
        <span className="mb-part-label" title={label}>{label}</span>
        {detail && <span className="mb-part-detail" title={first.file_path || detail}>{detail}</span>}
        {current && !first.command && <span className="mb-action-state">{t("Running")}</span>}
        {resolved > 0 && <span className="mb-retried">{t("{count} succeeded on retry").replace("{count}", String(resolved))}</span>}
        {failures > 0 && <span className="mb-action-failed">{projectTool && settled
          ? t("Failed attempts: {count}").replace("{count}", String(failures)) : multiple
          ? t("{count} failed").replace("{count}", String(failures)) : t("Failed")}</span>}
        {!multiple && first.status === "cancelled" && <span>{t("cancelled")}</span>}
        <StepTime value={(current || group.at(-1))?.created_at} />
        {canExpand && <ChevronRight size={14} aria-hidden />}
      </button>
      {canExpand && <div id={details} className="mb-action-details" hidden={!expanded}>
        {expanded && group.map((part, index) => <ActionDetail key={stepKey(part, index)} part={part}
          multiple={multiple} running={running.includes(part)} recovered={recovered.has(part)} />)}
      </div>}
    </div>
  );
}

export function ResponseSteps({ turn, running = [] }: { turn: MainBotRenderedTurn; running?: MainBotTurnPart[] }) {
  if (!turn.parts.length) return null;
  const recovered = recoveredCalls(turn.parts);
  return <div className="mb-parts-stack" data-testid={`mb-turn-parts-${turn.turnId || turn.id}`}>
    {activityGroups(turn.parts).map((group, index) => {
      const first = group[0];
      const key = stepKey(first, index);
      if (first.kind !== "status") return <ActionGroup key={key} group={group} running={running} recovered={recovered} settled={turn.state === "completed"} />;
      // Public progress is inert prose, including any paths or URLs in the note.
      return <p key={key} className="mb-progress-note">
        {first.content?.split(/`([^`\n]+)`/g).map((text, i) => i % 2 ? <code key={i}>{text}</code> : text)}
      </p>;
    })}
  </div>;
}
