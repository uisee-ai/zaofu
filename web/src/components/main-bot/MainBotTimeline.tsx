import { activityGroups, activityLabel, displayCommand } from "./responseStatus";
import { ResponseActivity } from "./ResponseActivity";
import { ReplyFiles, TurnDiffSummary } from "./TurnDiffSummary";
import { useUiPreferences } from "../../app/UiPreferences";
import type { PrdReply } from "./useChatPanels";
import { DeliveryCard } from "./DeliveryCard";
import { useDeliveries, type Delivery } from "./useThreadDelivery";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowDown,
  ArrowRightLeft,
  Brain,
  Check,
  ChevronDown,
  ChevronRight,
  CircleStop,
  Copy,
  CornerUpLeft,
  Eye,
  FileDiff,
  FilePlus2,
  FileSearch,
  GitFork, GitCompareArrows,
  History,
  Layers,
  Pencil,
  Scissors,
  Terminal,
  Users,
} from "lucide-react";
import {
  getMainBotTurnDiagnostics,
  type MainBotTurnDiagnostics,
} from "../../api/mainBotClient";
import { MarkdownText } from "../agent-session/MarkdownText";
import {
  relativeTimeShort,
  MAIN_BOT_PROVIDERS,
  type MainBotRenderedTurn,
  type MainBotTurnPart,
} from "./types";

interface MainBotTimelineProps {
  readOnly: boolean;
  projectId: string;
  turns: MainBotRenderedTurn[];
  reviewCards?: Map<string, React.ReactNode[]>;
  teamSummary?: React.ReactNode;
  onDeliveryDraft: (text: string, marker: string) => void;
  onPreparePrd?: (reply: PrdReply) => void;
  onOperations: () => void;
  hasActiveRun: boolean;
  onSwarm?: (goal:string)=>void;
  onReplyTurn: (turn: MainBotRenderedTurn) => void;
  onCompare: (turn: MainBotRenderedTurn) => void;
  onForkTurn: (turn: MainBotRenderedTurn) => void;
  onEditRewindTurn: (turn: MainBotRenderedTurn) => void;
  onPreviewHtml: (html: string) => void;
  onAddPromptToDraft: (prompt: string) => void;
  onReviewPermissions?: () => void;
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
  const { t } = useUiPreferences();
  const category = classifyPart(part);
  if (part.kind === "status") return <p className="mb-progress-note">{part.content}</p>;
  const label = activityLabel(part);
  const command = part.command && displayCommand(part.command).split("\n")[0].slice(0, 120);
  const body = [part.command, part.content || part.text].filter(Boolean).join("\n");
  const detail =
    command
    || part.file_path
    || (part.summary === part.tool_name ? "" : part.summary)
    || "";
  const status = String(part.status || part.state || "").toLowerCase();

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
        aria-expanded={body ? expanded : undefined}
        disabled={!body}
        onClick={() => setExpanded((v) => !v)}
      >
        <span className="mb-part-icon">
          <Icon size={13} strokeWidth={1.9} />
        </span>
        {!command && <span className="mb-part-label">{category === "thinking" ? t("Thought") : t(label)}</span>}
        {detail && <span className="mb-part-detail" title={detail}>{detail}</span>}
        {status && !["committed", "completed"].includes(status) && (
          <span className={`mb-part-status status-${status}`}>{status === "unknown" ? t("Result unconfirmed") : t(status)}</span>
        )}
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

const HTML_FENCE_RE = /```(html|htm|svg)\s*\n([\s\S]*?)```/gi;

function extractPreviewableHtmlBlocks(text: string): Array<{ lang: string; code: string }> {
  const blocks: Array<{ lang: string; code: string }> = [];
  HTML_FENCE_RE.lastIndex = 0;
  let match: RegExpExecArray | null = null;
  while ((match = HTML_FENCE_RE.exec(text)) !== null) {
    const lang = (match[1] || "html").toLowerCase();
    const code = (match[2] || "").replace(/\n$/, "");
    if (code.trim()) blocks.push({ lang, code });
  }
  return blocks;
}

function RichMessageBody({
  text,
  isStreaming = false,
  onPreviewHtml,
}: {
  text: string;
  isStreaming?: boolean;
  onPreviewHtml: (html: string) => void;
}) {
  const htmlBlocks = useMemo(() => extractPreviewableHtmlBlocks(text), [text]);

  return (
    <div className="mb-markdown-host">
      <MarkdownText
        className="mb-markdown"
        content={text}
        isStreaming={isStreaming}
      />
      {htmlBlocks.length > 0 && (
        <div className="mb-html-preview-strip">
          {htmlBlocks.map((block, idx) => (
            <button
              key={idx}
              type="button"
              className="mb-btn-ghost mb-btn-xs"
              data-testid="mb-preview-html-btn"
              onClick={() => onPreviewHtml(block.code)}
            >
              <Eye size={12} />
              <span>
                {htmlBlocks.length > 1
                  ? `Preview ${block.lang.toUpperCase()} #${idx + 1}`
                  : `Preview ${block.lang === "svg" ? "SVG" : "HTML"}`}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function handoffProvider(backend: string) {
  return MAIN_BOT_PROVIDERS.find(provider => provider.id === backend)?.label ?? backend;
}

function GenerationDiagnosticsCard({
  projectId,
  turnId,
  fallbackError,
  onAddToDraft, onReviewPermissions,
}: {
  projectId: string;
  turnId: string;
  fallbackError?: string;
  onAddToDraft?: () => void;
  onReviewPermissions?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const { t } = useUiPreferences();
  const [diag, setDiag] = useState<MainBotTurnDiagnostics | null>(null);
  const [loadErr, setLoadErr] = useState("");

  const visible = open || Boolean(onReviewPermissions);
  useEffect(() => {
    if (!visible || !turnId || diag) return;
    let current = true;
    setLoading(true);
    setLoadErr("");
    getMainBotTurnDiagnostics(projectId, turnId)
      .then((res) => { if (current) setDiag(res); })
      .catch(() => { if (current) setLoadErr("Unable to load diagnostics"); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [projectId, turnId, visible, open, diag]);

  const blockedAsk = diag?.turn_id === turnId && diag.state === "failed"
    && diag.backend === "codex-headless" && diag.permission_profile === "project_writer"
    && diag.web_authorization === "accepted" && diag.error_kind === "tool_sandbox"
    && diag.inference === "not_started" && diag.tool_execution === "blocked";
  const tokenLabel = diag?.token_scope === "last_request" ? t("Last request tokens")
    : diag?.token_scope === "turn" ? t("Turn tokens") : t("Tokens");
  const usage = diag && <>{diag.tokens_in ?? "—"} {t("in /")} {diag.tokens_out ?? "—"} {t("out")}</>;
  return (
    <div className="mb-diag-card" data-testid={`mb-diagnostics-${turnId}`}>
      <div className="mb-diag-head">
        <button
          type="button"
          className="mb-diag-toggle"
          aria-expanded={open}
          data-testid={`mb-diagnostics-toggle-${turnId}`}
          onClick={() => setOpen(!open)}
        >
          <AlertCircle size={14} />
          <span>{blockedAsk && !open ? t("Codex could not start the Ask sandbox. No model request was sent.")
            : fallbackError ? t(fallbackError) : t("Inspect diagnostics")}</span>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
        </button>
        {onAddToDraft && (
          <button type="button" className="mb-btn-ghost mb-btn-xs" onClick={onAddToDraft}>
            <CornerUpLeft size={13} /> {t("Add to draft")}
          </button>
        )}
      </div>
      {blockedAsk && onReviewPermissions && (
        <div className="mb-sandbox-help">
          <div>
            <span>{t("Check the sandbox on the host before sending again.")}</span>
            <code>zf doctor provider --backend codex</code>
          </div>
          <button type="button" className="mb-btn-ghost mb-btn-xs" onClick={onReviewPermissions}>
            {t("Review permissions")}
          </button>
        </div>
      )}
      {open && (
        <div className="mb-diag-body" data-testid={`mb-diagnostics-body-${turnId}`}>
          {loading ? (
            <p className="mb-muted">{t("Loading turn diagnostics…")}</p>
          ) : loadErr ? (
            <p className="mb-muted">{loadErr}</p>
          ) : diag ? (
            <>
              <div className="mb-diag-grid">
                <div><span className="mb-diag-k">{t("Web authorization")}</span><span>{diag.web_authorization || "—"}</span></div>
                <div><span className="mb-diag-k">{t("Provider credentials")}</span><span>{diag.provider_credentials || "—"}</span></div>
                <div><span className="mb-diag-k">{t("Model inference")}</span><span>{diag.inference || "—"}</span></div>
                <div><span className="mb-diag-k">{t("Tool execution")}</span><span>{diag.tool_execution || "—"}</span></div>
                <div><span className="mb-diag-k">{t("Error kind")}</span><span className="mono">{diag.error_kind || "runtime"}</span></div>
                <div><span className="mb-diag-k">{t("Backend")}</span><span className="mono">{diag.backend}</span></div>
                <div><span className="mb-diag-k">{t("Model")}</span><span className="mono">{diag.model || "default"}</span></div>
                <div><span className="mb-diag-k">{t("Exit code")}</span><span className="mono">{diag.exit_code ?? "—"}</span></div>
                <div><span className="mb-diag-k">{t("Latency")}</span><span className="mono">{diag.latency_ms != null ? `${diag.latency_ms}ms` : "—"}</span></div>
                <div><span className="mb-diag-k">{tokenLabel}</span><span className="mono">{usage}</span></div>
              </div>
              {diag.remediation && <p>{t(diag.remediation)}</p>}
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

export function MainBotTimeline({
  readOnly,
  projectId,
  turns,
  reviewCards, teamSummary,
  onDeliveryDraft,
  onPreparePrd,
  onOperations,
  hasActiveRun,
  onSwarm, onReplyTurn,
  onForkTurn, onCompare,
  onEditRewindTurn,
  onPreviewHtml,
  onAddPromptToDraft, onReviewPermissions,
}: MainBotTimelineProps) {
  const { t, language } = useUiPreferences();
  const scrollRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const isPinnedBottomRef = useRef(true);
  const lastScrollTopRef = useRef(0);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const nearBottom = distanceFromBottom <= 72;
    const scrolledUp = el.scrollTop < lastScrollTopRef.current - 4;
    lastScrollTopRef.current = el.scrollTop;
    if (nearBottom) {
      isPinnedBottomRef.current = true;
      setShowJumpToLatest(false);
    } else if (scrolledUp) {
      isPinnedBottomRef.current = false;
      setShowJumpToLatest(true);
    }
  }, []);

  const scrollToBottom = useCallback((smooth = true) => {
    const el = scrollRef.current;
    if (!el) return;
    isPinnedBottomRef.current = true;
    setShowJumpToLatest(false);
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }, []);

  const delivery = useDeliveries();
  const rows = useMemo(() => {
    const list: Array<{ turn: MainBotRenderedTurn; idx: number } | { delivery: Delivery }> =
      turns.map((turn, idx) => ({turn, idx}));
    for (const item of delivery?.items || []) {
      const time = Date.parse(item.ts);
      const pos = turns.findIndex(turn => Date.parse(turn.ts) > time);
      list.splice(pos === -1 ? turns.length : pos, 0, {delivery:item});
    }
    return list;
  }, [turns, delivery?.items]);
  // A revision can outlive the visible slice of messages. Never attach it by timestamp.
  const reviewAnchors = new Map(turns.flatMap(turn =>
    turn.role === "assistant" && turn.turnId && !turn.dividerKind ? [[turn.turnId, turn.id] as const] : []));
  const unbound = reviewCards && [...reviewCards].flatMap(([id, cards]) => reviewAnchors.has(id) ? [] : cards);
  const firstTurnId = turns[0]?.id || delivery?.items[0]?.id || "";
  const lastTurn = turns[turns.length - 1];
  const lastRun = [...turns].reverse().find(turn => turn.role === "assistant" && turn.turnId);
  const scrollSignal = `${turns.length}:${lastTurn?.id || ""}:${lastTurn?.content.length || 0}:${lastTurn?.parts.length || 0}`;

  // Reset sticky pin when switching threads
  useEffect(() => {
    isPinnedBottomRef.current = true;
    setShowJumpToLatest(false);
  }, [firstTurnId]);

  useEffect(() => {
    if ((!rows.length && !reviewCards && !teamSummary) || !isPinnedBottomRef.current) return;
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    lastScrollTopRef.current = el.scrollTop;
  }, [scrollSignal, rows.length, !!teamSummary, !!reviewCards, delivery?.items[0]?.event_id]);

  // Keep pinned to bottom when lazy RichMarkdownText / Shiki hydrates and expands content height
  useEffect(() => {
    const inner = innerRef.current;
    if (!inner || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      const el = scrollRef.current;
      if (!el || !isPinnedBottomRef.current) return;
      el.scrollTop = el.scrollHeight;
      lastScrollTopRef.current = el.scrollTop;
    });
    ro.observe(inner);
    return () => ro.disconnect();
  }, [rows.length, !!teamSummary, !!reviewCards]);

  const scrollToTurn = useCallback((turnDomId: string) => {
    const el = scrollRef.current?.querySelector<HTMLElement>(`[data-turn-anchor="${turnDomId}"]`);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  const copyText = (id: string, text: string) => {
    void navigator.clipboard?.writeText(text);
    setCopiedId(id);
    window.setTimeout(() => setCopiedId(null), 1400);
  };

  return (
    <div className="mb-timeline-wrap">
      <div
        className="mb-timeline-scroll"
        ref={scrollRef}
        onScroll={handleScroll}
        data-testid="mb-timeline"
      >
        <div className="mb-timeline-inner" ref={innerRef}>
          {rows.map(row => {
            if ("delivery" in row) return <DeliveryCard
              key={JSON.stringify([projectId, row.delivery.thread_id, row.delivery.id, row.delivery.commit, row.delivery.preview?.digest])}
              item={row.delivery} projectId={projectId} onDraft={onDeliveryDraft} onOperations={onOperations}/>;
            const {turn, idx} = row;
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
                      <><Scissors size={12} /> {t("Context compacted")}</>
                    ) : turn.dividerKind === "rewind" ? (
                      <><History size={12} /> {t("Rewound to checkpoint")}</>
                    ) : (
                      <><Layers size={12} /> {t("New session")}</>
                    )}
                  </span>
                  <span className="mb-divider-line" />
                  {turn.content && (
                    <details className="mb-divider-summary">
                      <summary>
                        {turn.dividerKind === "compact"
                          ? t("View compacted summary")
                          : t("View details")}
                      </summary>
                      <div className="mb-divider-summary-body">{turn.content}</div>
                    </details>
                  )}
                </div>
              );
            }

            const isUser = turn.role === "user";
            const inlineStop = turn.stoppedByUser && (turn === lastRun || !turn.parts.length);
            const isFailed = ["failed", "interrupted", "abandoned"].includes(turn.state);
            const isStreaming = turn.state === "streaming" || turn.state === "running";
            // A mention only offers the editor. The operator must submit the draft separately.
            const replyId = turn.turnId;
            const canPrepare = onPreparePrd && !readOnly && idx === turns.length - 1 && turn.role === "assistant"
              && turn.state === "completed" && turn.content.trim() && replyId && !reviewCards?.has(replyId)
              && /\bprd\b|需求文档|需求规格/i.test(turn.content + "\n" + (turns[idx - 1]?.role === "user" ? turns[idx - 1].content : ""));
            const prevUserTurn = !readOnly && isFailed && !isUser
              ? [...turns.slice(0, idx)].reverse().find((t) => t.role === "user")
              : null;

            const parts = turn.parts.length > 0 && (
              <div className="mb-parts-stack" data-testid={`mb-turn-parts-${turn.turnId || turn.id}`}>
                {activityGroups(turn.parts).map((group, index) => {
                  const rows = group.map((part, i) => <SemanticPartCard key={part.part_id || i} part={part} />);
                  const failures = group.filter(p => p.status === "failed").length;
                  return group.length === 1 ? rows : <details key={group[0].part_id || index}
                    className="mb-command-group" open={failures > 0 || undefined}>
                    <summary>{t("{count} commands").replace("{count}", String(group.length))}
                      {failures > 0 && " · " + t("{count} failed").replace("{count}", String(failures))}</summary>
                    {rows}
                  </details>;
                })}
              </div>
            );

            return (
              <article
                key={turn.id}
                data-turn-anchor={turn.id}
                data-testid={`mb-turn-${turn.role}`}
                className={`mb-turn role-${turn.role} state-${turn.state}`}
              >
                {isUser && turn.handoff && (
                  <div className="mb-divider-marker" data-testid="mb-divider-handoff">
                    <span className="mb-divider-pill">
                      <ArrowRightLeft size={12} aria-hidden="true" />
                      {t("Context handoff")} · {turn.handoff.sources.map(handoffProvider).join(", ")}
                      {" → "}{handoffProvider(turn.handoff.target)}
                    </span>
                  </div>
                )}
                {isUser ? (
                  <div className="mb-user-bubble-wrap">
                    <div className="mb-user-bubble">
                      <div className="mb-user-text">{turn.content}</div>
                    </div>
                    <div className="mb-turn-meta-bar is-user">
                      <span className="mb-muted">{t(relativeTimeShort(turn.ts))}</span>
                      <div className="mb-turn-hover-actions">
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Copy message")}
                          onClick={() => copyText(turn.id, turn.content)}
                        >
                          {copiedId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                        {!readOnly && <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Reply quoting this turn")}
                          onClick={() => onReplyTurn(turn)}
                        >
                          <CornerUpLeft size={12} />
                        </button>}
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Fork thread from here")}
                          onClick={() => onForkTurn(turn)}
                        >
                          <GitFork size={12} />
                        </button>
                        {!readOnly && <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Edit from here")}
                          onClick={() => onEditRewindTurn(turn)}
                        >
                          <Pencil size={12} />
                        </button>}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="mb-assistant-block">
                    {inlineStop ? parts : (
                      <ResponseActivity key={isStreaming ? "live" : turn.state} turn={turn}>
                        {parts}
                      </ResponseActivity>
                    )}

                    {turn.content && (
                      <ReplyFiles turnId={turn.turnId}>
                        <RichMessageBody text={turn.content} isStreaming={isStreaming} onPreviewHtml={onPreviewHtml} />
                      </ReplyFiles>
                    )}

                    {inlineStop && (
                      <div className="mb-response-interrupted" role="status">
                        <CircleStop size={14} aria-hidden />{t("Run interrupted")}
                        <span>· {t("Stopped by user")}</span>
                      </div>
                    )}
                    {turn.turnId && reviewAnchors.get(turn.turnId) === turn.id && reviewCards?.get(turn.turnId)}
                    {canPrepare && <button type="button" className="mb-btn-ghost mb-prd-from-reply"
                      data-testid="mb-prd-from-reply" onClick={() => onPreparePrd({turnId: replyId, markdown: turn.content})}>
                      <FilePlus2 size={15} aria-hidden />
                      {language === "zh-CN" ? "用此回复起草 PRD" : "Draft PRD from reply"}
                    </button>}
                    <TurnDiffSummary turnId={turn.turnId} />

                    {isFailed && turn.turnId && (
                      <GenerationDiagnosticsCard
                        projectId={projectId}
                        turnId={turn.turnId}
                        key={JSON.stringify([projectId, turn.turnId])}
                        fallbackError={turn.errorMessage}
                        onReviewPermissions={!readOnly && idx === turns.length - 1 && turn.backend === "codex-headless"
                          && turn.state === "failed" ? onReviewPermissions : undefined}
                        onAddToDraft={
                          prevUserTurn
                            ? () => onAddPromptToDraft(prevUserTurn.content)
                            : undefined
                        }
                      />
                    )}

                    {!readOnly && turn.state === "completed" && onSwarm && /^[@/]swarm\s+/i.test(turn.content.trim()) &&
                      <button type="button" className="mb-swarm-proposal" data-testid="main-swarm-proposal"
                        onClick={()=>onSwarm(turn.content)}>
                        <Users size={14}/>{language === "zh-CN" ? "在 Swarm 中确认分工" : "Review with Swarm"}
                      </button>}
                    {turn.content && <div className="mb-turn-meta-bar">
                      <div className="mb-turn-hover-actions">
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Copy reply")}
                          onClick={() => copyText(turn.id, turn.content)}
                        >
                          {copiedId === turn.id ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                        {!readOnly && onSwarm && turn.state === "completed" &&
                          <button type="button" className="mb-icon-btn" data-testid="main-swarm-forward"
                            title={language==="zh-CN"?"将这条回复交给 Swarm":"Send this reply to Swarm"}
                            onClick={()=>onSwarm(turn.content)}><Users size={12}/></button>}
                        {!readOnly && <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Quote reply")}
                          onClick={() => onReplyTurn(turn)}
                        >
                          <CornerUpLeft size={12} />
                        </button>}
                        <button
                          type="button"
                          className="mb-icon-btn"
                          title={t("Fork from this turn")}
                          onClick={() => onForkTurn(turn)}
                        >
                          <GitFork size={12} />
                        </button>
                        {turn.state === "completed" && turn.messageId && <button type="button"
                          className="mb-icon-btn" data-testid="compare-reply" onClick={() => onCompare(turn)}
                          title={language === "zh-CN" ? "并行尝试" : "Try in parallel"}>
                          <GitCompareArrows size={13} />
                        </button>}
                      </div>
                    </div>}
                  </div>
                )}
              </article>
            );
          })}
          {!!unbound?.length && <section className="mb-thread-reviews" data-testid="mb-thread-reviews">
            <small className="mb-muted">{t("Reviews in this chat")}</small>
            {unbound}
          </section>}
          {teamSummary}
          {hasActiveRun && (
            <div className="mb-timeline-tail-space" aria-hidden="true" />
          )}
        </div>
      </div>

      {showJumpToLatest && (
        <button
          type="button"
          className="mb-jump-latest-btn"
          data-testid="mb-jump-latest-btn"
          onClick={() => scrollToBottom(true)}
        >
          <ArrowDown size={13} />
          <span>{t("Jump to latest")}</span>
        </button>
      )}

      {/* Right-Edge Timeline Minimap Rail */}
      <nav
        className="mb-minimap"
        aria-label={t("Conversation timeline minimap")}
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
