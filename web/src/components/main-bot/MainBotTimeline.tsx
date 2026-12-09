import { useCallback, useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  Brain,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  CornerUpLeft,
  Eye,
  FileDiff,
  FileSearch,
  GitBranch,
  GitFork,
  History,
  Layers,
  Pencil,
  RefreshCw,
  Scissors,
  Sparkles,
  Terminal,
  Users,
} from "lucide-react";
import {
  getMainBotTurnDiagnostics,
  type MainBotTurnDiagnostics,
} from "../../api/mainBotClient";
import {
  providerLabel,
  relativeTimeShort,
  type MainBotRenderedTurn,
  type MainBotTurnPart,
} from "./types";

interface MainBotTimelineProps {
  projectId: string;
  projectName: string;
  turns: MainBotRenderedTurn[];
  hasActiveRun: boolean;
  onReplyTurn: (turn: MainBotRenderedTurn) => void;
  onForkTurn: (turn: MainBotRenderedTurn) => void;
  onEditRewindTurn: (turn: MainBotRenderedTurn) => void;
  onOpenDiffSurface: () => void;
  onOpenCheckpointsSurface: () => void;
  onPreviewHtml: (html: string) => void;
  onStarterSelect: (prompt: string, autoSend?: boolean) => void;
  onRetryPrompt: (prompt: string) => void;
}

type SemanticPartCategory =
  | "shell"
  | "read"
  | "edit"
  | "thinking"
  | "subagent"
  | "workflow";

function classifyPart(part: MainBotTurnPart): SemanticPartCategory {
  const kind = String(part.kind || "").toLowerCase();
  const tool = String(part.tool_name || part.title || "").toLowerCase();
  if (kind.includes("reason") || kind.includes("think")) return "thinking";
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

function SemanticPartCard({ part }: { part: MainBotTurnPart }) {
  const [expanded, setExpanded] = useState(false);
  const category = classifyPart(part);
  const label =
    part.title
    || part.tool_name
    || (category === "thinking"
      ? "Reasoning"
      : category === "shell"
        ? "Shell"
        : category === "edit"
          ? "Edit"
          : category === "subagent"
            ? "Subagent"
            : category === "workflow"
              ? "Workflow"
              : "Inspect");
  const body = part.content || part.text || "";
  const detail =
    part.command
    || part.file_path
    || part.summary
    || (category === "thinking" && body ? body.slice(0, 72) : "");
  const status = String(part.status || part.state || "completed").toLowerCase();

  const Icon =
    category === "shell"
      ? Terminal
      : category === "edit"
        ? FileDiff
        : category === "thinking"
          ? Brain
          : category === "subagent"
            ? Users
            : category === "workflow"
              ? GitFork
              : FileSearch;

  return (
    <div
      className={`mb-part-card cat-${category} status-${status}`}
      data-testid={`mb-part-card-${category}`}
    >
      <button
        type="button"
        className="mb-part-summary"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
      >
        <span className="mb-part-icon">
          <Icon size={13} strokeWidth={1.9} />
        </span>
        <span className="mb-part-label">{label}</span>
        {detail && <span className="mb-part-detail mono">{detail}</span>}
        <span className={`mb-part-status status-${status}`}>{status}</span>
        {body ? (
          expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />
        ) : null}
      </button>
      {expanded && body && (
        <pre className={`mb-part-body ${category === "thinking" ? "is-thinking" : "mono"}`}>
          {body}
        </pre>
      )}
    </div>
  );
}

function RichMessageBody({
  text,
  onPreviewHtml,
}: {
  text: string;
  onPreviewHtml: (html: string) => void;
}) {
  const [copiedIdx, setCopiedIdx] = useState<number | null>(null);
  // Split fenced code blocks ```lang\n...\n``` cleanly
  const segments = text.split(/(```[\w-]*\n[\s\S]*?```)/g);

  return (
    <div className="mb-markdown">
      {segments.map((seg, idx) => {
        const fence = seg.match(/^```([\w-]*)\n([\s\S]*?)```$/);
        if (fence) {
          const lang = (fence[1] || "text").toLowerCase();
          const code = fence[2].replace(/\n$/, "");
          const isHtml = lang === "html" || lang === "htm" || lang === "svg";
          return (
            <div key={idx} className="mb-code-card">
              <div className="mb-code-card-head">
                <span className="mono">{lang}</span>
                <div className="mb-row-actions">
                  {isHtml && (
                    <button
                      type="button"
                      className="mb-btn-ghost mb-btn-xs"
                      data-testid="mb-preview-html-btn"
                      onClick={() => onPreviewHtml(code)}
                    >
                      <Eye size={12} /> Preview HTML
                    </button>
                  )}
                  <button
                    type="button"
                    className="mb-btn-ghost mb-btn-xs"
                    onClick={() => {
                      void navigator.clipboard?.writeText(code);
                      setCopiedIdx(idx);
                      window.setTimeout(() => setCopiedIdx(null), 1500);
                    }}
                  >
                    {copiedIdx === idx ? <Check size={12} /> : <Copy size={12} />}
                    <span>{copiedIdx === idx ? "Copied" : "Copy"}</span>
                  </button>
                </div>
              </div>
              <pre className="mb-code-card-pre mono">{code}</pre>
            </div>
          );
        }
        if (!seg.trim()) return null;
        return (
          <div key={idx} className="mb-prose-block">
            {seg.split("\n").map((line, lineIdx) => {
              if (!line.trim()) return <div key={lineIdx} className="mb-prose-gap" />;
              if (line.startsWith("### ")) {
                return <h4 key={lineIdx} className="mb-md-h3">{line.slice(4)}</h4>;
              }
              if (line.startsWith("## ")) {
                return <h3 key={lineIdx} className="mb-md-h2">{line.slice(3)}</h3>;
              }
              if (line.startsWith("# ")) {
                return <h2 key={lineIdx} className="mb-md-h1">{line.slice(2)}</h2>;
              }
              if (line.startsWith("> ")) {
                return <blockquote key={lineIdx} className="mb-md-quote">{line.slice(2)}</blockquote>;
              }
              // Inline `code`, **bold**, and *italic* rendering
              const inlineParts = line.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g);
              const isBullet = /^\s*[-*]\s+/.test(line);
              const cleanParts = isBullet ? line.replace(/^\s*[-*]\s+/, "").split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g) : inlineParts;
              const renderedInline = cleanParts.map((chunk, ci) => {
                if (chunk.startsWith("`") && chunk.endsWith("`")) {
                  return (
                    <code key={ci} className="mb-inline-code mono">
                      {chunk.slice(1, -1)}
                    </code>
                  );
                }
                if (chunk.startsWith("**") && chunk.endsWith("**")) {
                  return <strong key={ci}>{chunk.slice(2, -2)}</strong>;
                }
                if (chunk.startsWith("*") && chunk.endsWith("*") && chunk.length > 2) {
                  return <em key={ci}>{chunk.slice(1, -1)}</em>;
                }
                return <span key={ci}>{chunk}</span>;
              });
              if (isBullet) {
                return (
                  <p key={lineIdx} className="mb-md-p mb-md-li">
                    <span className="mb-md-bullet" aria-hidden="true">•</span>
                    <span>{renderedInline}</span>
                  </p>
                );
              }
              return (
                <p key={lineIdx} className="mb-md-p">
                  {renderedInline}
                </p>
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

function GenerationDiagnosticsCard({
  projectId,
  turnId,
  fallbackError,
  onRetry,
}: {
  projectId: string;
  turnId: string;
  fallbackError?: string;
  onRetry?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [diag, setDiag] = useState<MainBotTurnDiagnostics | null>(null);
  const [loadErr, setLoadErr] = useState("");

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && !diag && !loading && turnId) {
      setLoading(true);
      void getMainBotTurnDiagnostics(projectId, turnId)
        .then((res) => setDiag(res))
        .catch((err) => setLoadErr(err instanceof Error ? err.message : "Unable to load diagnostics"))
        .finally(() => setLoading(false));
    }
  };

  return (
    <div className="mb-diag-card" data-testid={`mb-diagnostics-${turnId}`}>
      <div className="mb-diag-head">
        <button
          type="button"
          className="mb-diag-toggle"
          aria-expanded={open}
          data-testid={`mb-diagnostics-toggle-${turnId}`}
          onClick={toggle}
        >
          <AlertCircle size={14} />
          <span>Generation interrupted · {fallbackError || "Inspect diagnostics"}</span>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        </button>
        {onRetry && (
          <button type="button" className="mb-btn-ghost mb-btn-xs" onClick={onRetry}>
            <RefreshCw size={12} /> Retry
          </button>
        )}
      </div>
      {open && (
        <div className="mb-diag-body" data-testid={`mb-diagnostics-body-${turnId}`}>
          {loading ? (
            <p className="mb-muted">Loading turn diagnostics…</p>
          ) : loadErr ? (
            <p className="mb-muted">{loadErr}</p>
          ) : diag ? (
            <>
              <div className="mb-diag-grid">
                <div><span className="mb-diag-k">Error kind</span><span className="mono">{diag.error_kind || "runtime"}</span></div>
                <div><span className="mb-diag-k">Backend</span><span className="mono">{diag.backend}</span></div>
                <div><span className="mb-diag-k">Model</span><span className="mono">{diag.model || "default"}</span></div>
                <div><span className="mb-diag-k">Exit code</span><span className="mono">{diag.exit_code ?? "—"}</span></div>
                <div><span className="mb-diag-k">Latency</span><span className="mono">{diag.latency_ms != null ? `${diag.latency_ms}ms` : "—"}</span></div>
                <div><span className="mb-diag-k">Tokens</span><span className="mono">{diag.tokens_in} in / {diag.tokens_out} out</span></div>
              </div>
              {diag.stderr_tail && (
                <pre className="mb-diag-stderr mono">{diag.stderr_tail}</pre>
              )}
            </>
          ) : null}
        </div>
      )}
    </div>
  );
}

const STARTER_CARDS = [
  {
    tier: "L1 · Direct",
    title: "Explore & explain codebase",
    description: "Map architecture boundaries, entrypoints, and recent changes directly in this workspace.",
    prompt: "Summarize the current project layout, active modules, and any uncommitted changes.",
  },
  {
    tier: "L1 · Review",
    title: "Audit current git diff",
    description: "Review modified files for regressions, edge cases, and missing tests before committing.",
    prompt: "Review my current workspace git diff and highlight any bugs, edge cases, or missing tests.",
  },
  {
    tier: "L2 · Committee",
    title: "Debate architecture ($zf-committee)",
    description: "Consult multiple perspectives ($zf-advisor / $zf-committee) before locking a design.",
    prompt: "$zf-committee Evaluate the trade-offs of our next architectural step and recommend the minimal safe design.",
  },
  {
    tier: "L3 · Delivery",
    title: "Launch structured task delivery",
    description: "Promote a requirement into a scoped ZaoFu task with verification criteria and kernel gates.",
    prompt: "Help me scope a new feature into a ZaoFu task contract with clear acceptance checks.",
  },
] as const;

export function MainBotTimeline({
  projectId,
  projectName,
  turns,
  hasActiveRun,
  onReplyTurn,
  onForkTurn,
  onEditRewindTurn,
  onOpenDiffSurface,
  onOpenCheckpointsSurface,
  onPreviewHtml,
  onStarterSelect,
  onRetryPrompt,
}: MainBotTimelineProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const scrollToTurn = useCallback((turnDomId: string) => {
    const el = scrollRef.current?.querySelector<HTMLElement>(`[data-turn-anchor="${turnDomId}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  const copyText = (id: string, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopiedId(id);
    window.setTimeout(() => setCopiedId(null), 1400);
  };

  if (!turns.length) {
    return (
      <div className="mb-timeline-wrap">
        <div className="mb-welcome-canvas" data-testid="mb-welcome-canvas">
          <div className="mb-welcome-hero">
            <span className="mb-welcome-eyebrow">
              <Sparkles size={13} /> ZaoFu Main Bot · {projectName || "Workspace"}
            </span>
            <h2 className="mb-welcome-title">What are we shipping today?</h2>
            <p className="mb-welcome-sub">
              Ask directly, attach <code className="mb-inline-code mono">@files</code> or images, run <code className="mb-inline-code mono">/plan</code> or <code className="mb-inline-code mono">$zf-committee</code>, or promote work to multi-agent delivery.
            </p>
          </div>
          <div className="mb-starter-grid">
            {STARTER_CARDS.map((card) => (
              <button
                key={card.title}
                type="button"
                className="mb-starter-card"
                data-testid="mb-starter-card"
                onClick={() => onStarterSelect(card.prompt, false)}
              >
                <span className="mb-starter-tier">{card.tier}</span>
                <strong className="mb-starter-title">{card.title}</strong>
                <span className="mb-starter-desc">{card.description}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="mb-timeline-wrap">
      <div className="mb-timeline-scroll" ref={scrollRef} data-testid="mb-timeline">
        <div className="mb-timeline-inner">
          {turns.map((turn, idx) => {
            if (turn.dividerKind) {
              return (
                <div
                  key={turn.id}
                  data-turn-anchor={turn.id}
                  className={`mb-divider-marker kind-${turn.dividerKind}`}
                  data-testid={`mb-divider-${turn.dividerKind}`}
                >
                  <span className="mb-divider-line" />
                  <span className="mb-divider-pill">
                    {turn.dividerKind === "compact" ? (
                      <><Scissors size={12} /> Context compacted</>
                    ) : turn.dividerKind === "rewind" ? (
                      <><History size={12} /> Rewound to checkpoint</>
                    ) : (
                      <><Layers size={12} /> New session</>
                    )}
                  </span>
                  <span className="mb-divider-line" />
                  {turn.content && (
                    <details className="mb-divider-summary">
                      <summary>View compacted summary</summary>
                      <div className="mb-divider-summary-body">{turn.content}</div>
                    </details>
                  )}
                </div>
              );
            }

            const isUser = turn.role === "user";
            const isFailed = turn.state === "failed" || turn.state === "interrupted";
            const isStreaming = turn.state === "streaming" || turn.state === "running" || turn.state === "submitted";
            const prevUserTurn = !isUser
              ? [...turns.slice(0, idx)].reverse().find((t) => t.role === "user")
              : null;

            return (
              <article
                key={turn.id}
                data-turn-anchor={turn.id}
                data-testid={`mb-turn-${turn.role}`}
                className={`mb-turn role-${turn.role} state-${turn.state}`}
              >
                {isUser ? (
                  <div className="mb-user-bubble-wrap">
                    <div className="mb-user-bubble">
                      <div className="mb-user-text">{turn.content}</div>
                    </div>
                    <div className="mb-turn-meta-bar is-user">
                      <span className="mb-muted">{relativeTimeShort(turn.ts)}</span>
                      <div className="mb-turn-hover-actions">
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Copy message"
                          onClick={() => copyText(turn.id, turn.content)}
                        >
                          {copiedId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Reply quoting this turn"
                          onClick={() => onReplyTurn(turn)}
                        >
                          <CornerUpLeft size={12} />
                        </button>
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Fork thread from here"
                          onClick={() => onForkTurn(turn)}
                        >
                          <GitFork size={12} />
                        </button>
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Edit & Rewind"
                          onClick={() => onEditRewindTurn(turn)}
                        >
                          <Pencil size={12} />
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="mb-assistant-block">
                    <div className="mb-assistant-head">
                      <span className="mb-assistant-avatar" aria-hidden="true">
                        <Bot size={14} strokeWidth={2} />
                      </span>
                      <span className="mb-assistant-name">Main Bot</span>
                      {turn.backend && (
                        <span className="mb-provider-chip">
                          {providerLabel(turn.backend)}
                          {turn.model ? ` · ${turn.model}` : ""}
                        </span>
                      )}
                      {isStreaming && (
                        <span className="mb-live-pulse">Generating…</span>
                      )}
                      <span className="mb-muted">{relativeTimeShort(turn.ts)}</span>
                    </div>

                    {turn.parts.length > 0 && (
                      <div
                        className="mb-parts-stack"
                        data-testid={`mb-turn-parts-${turn.turnId || turn.id}`}
                      >
                        {turn.parts.map((part, pIdx) => (
                          <SemanticPartCard
                            key={part.part_id || `${turn.id}-p-${pIdx}`}
                            part={part}
                          />
                        ))}
                      </div>
                    )}

                    {turn.content ? (
                      <RichMessageBody text={turn.content} onPreviewHtml={onPreviewHtml} />
                    ) : isStreaming ? (
                      <div className="mb-streaming-dots" aria-label="Streaming response">
                        <span /><span /><span />
                      </div>
                    ) : null}

                    {(turn.touchedFiles?.length || turn.checkpointId) && (
                      <div className="mb-turn-rollup">
                        {turn.touchedFiles?.length ? (
                          <button
                            type="button"
                            className="mb-rollup-pill"
                            onClick={onOpenDiffSurface}
                          >
                            <GitBranch size={12} />
                            <span>
                              {turn.touchedFiles.length} {turn.touchedFiles.length === 1 ? "file" : "files"} touched · Inspect Diff
                            </span>
                          </button>
                        ) : null}
                        {turn.checkpointId && (
                          <button
                            type="button"
                            className="mb-rollup-pill"
                            onClick={onOpenCheckpointsSurface}
                          >
                            <History size={12} />
                            <span>Checkpoint saved</span>
                          </button>
                        )}
                      </div>
                    )}

                    {isFailed && turn.turnId && (
                      <GenerationDiagnosticsCard
                        projectId={projectId}
                        turnId={turn.turnId}
                        fallbackError={turn.errorMessage}
                        onRetry={
                          prevUserTurn
                            ? () => onRetryPrompt(prevUserTurn.content)
                            : undefined
                        }
                      />
                    )}

                    <div className="mb-turn-meta-bar">
                      <div className="mb-turn-hover-actions">
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Copy reply"
                          onClick={() => copyText(turn.id, turn.content)}
                        >
                          {copiedId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Quote reply"
                          onClick={() => onReplyTurn(turn)}
                        >
                          <CornerUpLeft size={12} />
                        </button>
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title="Fork from this turn"
                          onClick={() => onForkTurn(turn)}
                        >
                          <GitFork size={12} />
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </article>
            );
          })}
          {hasActiveRun && (
            <div className="mb-timeline-tail-space" aria-hidden="true" />
          )}
        </div>
      </div>

      {/* Right-Edge Timeline Minimap Rail */}
      <nav
        className="mb-minimap"
        aria-label="Conversation timeline minimap"
        data-testid="mb-minimap"
      >
        {turns.map((turn) => {
          const isErr = turn.state === "failed" || turn.state === "interrupted";
          const preview = (turn.content || turn.dividerKind || "Turn").slice(0, 64);
          return (
            <button
              key={turn.id}
              type="button"
              className={`mb-minimap-tick role-${turn.role} ${isErr ? "is-err" : ""} ${turn.dividerKind ? "is-divider" : ""}`}
              title={`${turn.role === "user" ? "You" : "Bot"}: ${preview}`}
              aria-label={`Jump to ${turn.role} message`}
              onClick={() => scrollToTurn(turn.id)}
            />
          );
        })}
      </nav>
    </div>
  );
}
