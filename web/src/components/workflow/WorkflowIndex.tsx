import { ProjectDecisionLinks } from "../main-bot/ProjectDecisionLinks";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUpDown, ChevronRight, GitBranch, CircleCheck, CircleAlert, CircleDashed, CirclePause, CircleX, LoaderCircle, MessageSquarePlus, RefreshCw, Search, X } from "lucide-react";
import { onPageChange } from "../../app/pageChanges";
import { getBoardSnapshot, getWorkflowArchive, getWorkflowTitles } from "../../api/client";
import type { Snapshot } from "../../api/types";
import { WorkItemTabs } from "../integrations/WorkItemTabs";
import { usePlanText } from "./WorkflowExecutionPlan";
import { defaultQuery, duration, statusInfo, workflowRows } from "./workflowIndexModel";
import type { WorkflowRequest } from "./workflowProposalModel";
import "./workflowIndex.css";

interface Props {
  requests: WorkflowRequest[];
  snapshot: Snapshot | null;
  project: string;
  loading: boolean;
  error: string;
  query: typeof defaultQuery;
  update: (query: typeof defaultQuery) => void;
  open: (id: string, run: string) => void;
  refresh: () => void;
  onOpenPage: (page: "issues" | "features" | "workflows" | "chat") => void;
  onSelectTask: (id: string) => void;
}

const statusIcons = {
  running: LoaderCircle, completed: CircleCheck, attention: CircleAlert, failed: CircleX, paused: CirclePause,
};

export default function WorkflowIndex({ requests, snapshot, project, loading, error, query, update, open,
  refresh, onOpenPage, onSelectTask }: Props) {
  const t = usePlanText();
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { if (list.current) list.current.scrollTop = query.scroll; }, [query.scroll]);
  const searchField = useRef<HTMLInputElement>(null);
  const [archive, setArchive] = useState<Awaited<ReturnType<typeof getWorkflowArchive>> | null>(null);
  const [limit, setLimit] = useState(80);
  const [partial, setPartial] = useState(false);
  const [titles, setTitles] = useState<WorkflowRequest[]>([]);
  useEffect(() => {
    if (!loading || !project) return;
    const controller = new AbortController();
    void getWorkflowTitles(project, controller.signal).then(page => {
      if (!controller.signal.aborted && page.derived_state === "pending" && Array.isArray(page.items)) {
        setTitles(page.items);
      }
    }).catch(() => { /* The full request owns retries and errors. */ });
    return () => controller.abort();
  }, [loading, project]);
  const board = snapshot?.project?.project_id === project && snapshot.archive_tasks ? snapshot : null;
  const hasRequests = requests.length > 0;
  // Opening a direct Request link must not require a board snapshot.
  useEffect(() => {
    if (!project || loading) return;
    const controller = new AbortController();
    const { signal } = controller;
    let reading = false;
    const load = async () => {
      reading = true;
      try {
        const data = await getWorkflowArchive(project, signal).then(data => {
          if (data?.project?.project_id !== project || !Array.isArray(data.archive_tasks)) {
            throw new Error("Missing workflow archive");
          }
          return data;
        }).catch(error => {
          if (signal.aborted) throw error;
          return getBoardSnapshot(project);
        });
        if (!signal.aborted) { setArchive(data); setPartial(false); }
      } catch { if (!signal.aborted) setPartial(true); }
      finally { reading = false; }
    };
    // Skip the archive scan when a user goes straight from a visible request
    // to its canvas. An archive-only index still needs the scan immediately.
    const timer = !board && hasRequests ? setTimeout(() => { if (!reading) void load(); }, 600) : undefined;
    if (!board && !hasRequests) void load();
    const unsubscribe = onPageChange(project, "workflow", load, () => reading);
    return () => { clearTimeout(timer); unsubscribe(); controller.abort(); };
  }, [project, board, loading, hasRequests]);
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (event.key !== "/" || event.metaKey || event.altKey || event.ctrlKey || event.defaultPrevented
        || (event.target instanceof HTMLElement && event.target.closest("input,textarea,select,[contenteditable=true],[role=dialog]"))) return;
      event.preventDefault();
      searchField.current?.focus();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  // Title previews and archived tasks cannot establish a workflow outcome.
  const unverified = (loading || Boolean(error)) && !requests.length;
  const preview = unverified && loading;
  const rows = workflowRows(preview ? titles : requests, unverified ? null : archive ?? board, project, t)
    .map(row => ({ ...row, ...statusInfo(preview ? "checking" : row.status, t) }));
  const filters = [
    ["all", t("全部", "All")], ["attention", t("待处理", "Needs attention")], ["running", t("运行中", "Running")],
    ["paused", t("已暂停", "Paused")], ["completed", t("已完成", "Completed")], ["other", t("其他", "Other")],
  ];
  const order = query.order as "recent" | "agents" | "elapsed" | "tokens";
  const needle = query.search.toLowerCase().trim();
  const searched = needle ? rows.filter(row =>
    [row.request, row.run, row.title, row.source, row.task, row.stage].some(s => s.toLowerCase().includes(needle))) : rows;
  const matching = searched.filter(row => query.filter === "all" || query.filter === row.group)
    .sort((a, b) => (b[order] ?? -1) - (a[order] ?? -1));
  const set = (patch: Partial<typeof query>) => update({ ...query, ...patch, scroll: 0 });
  const search = t("搜索目标、任务或 ID", "Search goal, task or ID");
  const elapsed = t("历时", "Elapsed");
  const agents = t("Agent 数", "Agents");
  const tokensHint = t("仅统计已归属本次运行的用量回执", "Only usage receipts attributed to this run");
  return <div className="projection-scroll ix ix-work wfi" data-testid="workflow-index">
    <header className="wi-head ix-row">
      <WorkItemTabs active="workflows" counts={loading || error ? {} : { workflows: rows.length }} onOpenPage={onOpenPage} />
      <div className="ix-row ix-end">
        <button aria-label={t("刷新工作流", "Refresh workflows")} onClick={refresh}><RefreshCw size={15} /></button>
        <button className="ix-primary" onClick={() => onOpenPage("chat")} aria-label={t("在对话中新建", "New in chat")}>
          <MessageSquarePlus size={16} /><span>{t("在对话中新建", "New in chat")}</span>
        </button>
      </div>
    </header>
    <ProjectDecisionLinks key={project} project={project} workflow />
    <div className="wfi-tools">
      <div className="wi-quick">{filters.map(([key, label]) => {
        const count = key === "all" ? searched.length : searched.filter(row => row.group === key).length;
        if (key === "other" && !count && query.filter !== key) return null;
        return <button key={key} aria-pressed={key === query.filter} onClick={() => set({ filter: key })}>
          {label} <span>{unverified ? "—" : count}</span></button>;
      })}</div>
      <label className="ix-search"><Search size={15} />
        <input ref={searchField} type="search" aria-keyshortcuts="/" aria-label={search} placeholder={t("搜索工作流", "Search workflows")} value={query.search}
          onChange={e => set({ search: e.target.value })} />
        {!query.search && <kbd aria-hidden="true">/</kbd>}
      </label>
      <label className="wfi-order"><ArrowUpDown size={14} />
        <select aria-label={t("排序", "Sort by")} value={order} onChange={e => set({ order: e.target.value })}>
          <option value="recent">{t("最近更新", "Recently updated")}</option>
          <option value="tokens">{t("Token 最多", "Most tokens")}</option>
          <option value="elapsed">{t("历时最长", "Longest elapsed")}</option>
          <option value="agents">{t("Agent 最多", "Most agents")}</option>
        </select>
      </label>
    </div>
    {!board && partial && <small>{t("归档任务暂不可用。", "Archived tasks are temporarily unavailable.")}</small>}
    {error && <p role="alert">{error} <button onClick={refresh}>{t("重试", "Retry")}</button></p>}
    <div ref={list} className="wfi-list" data-populated={matching.length > 0}>
      {!matching.length && !error && loading && <div className="wfi-loading" role="status">
        <LoaderCircle size={17} aria-hidden="true" />
        {titles.length ? t("正在核对当前运行状态…", "Checking current run status…") : t("加载工作流中…", "Loading workflows…")}
      </div>}
      {!!matching.length && <div className="wfi-grid wfi-columns">
        <span>{t("工作流与来源", "Workflow & source")}</span><span>{t("状态", "Status")}</span>
        <span>{t("最近阶段", "Latest stage")}</span><span>{agents}</span><span>{elapsed}</span><span title={tokensHint}>Tokens</span>
      </div>}
      {matching.slice(0, limit).map(row => {
        const StatusIcon = statusIcons[row.tone as keyof typeof statusIcons] ?? CircleDashed;
        const link = new URLSearchParams({ project, page: "workflows", request: row.request });
        if (row.run) link.set("expected_run", row.run);
        const meta = [row.source, row.task, row.request || row.run].filter(Boolean).join("  ·  ");
        const title = <span className="wfi-title">
          <strong title={row.title}>{row.title}</strong><small title={meta}>{meta}</small>
        </span>;
        return <div key={row.fallback ? "task:" + row.task : row.request} className="wfi-grid wfi-row" data-tone={row.tone}>
          {row.request ? <a href={"?" + link} className="wfi-link" onClick={event => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
            event.preventDefault();
            update({ ...query, scroll: list.current?.scrollTop ?? 0 });
            open(row.request, row.run);
          }}>{title}</a> : <button className="wfi-link" onClick={() => onSelectTask(row.task)}>{title}</button>}
          <span className="wfi-state"><StatusIcon size={14} aria-hidden="true"/>{row.label}</span>
          <span className="wfi-stage" data-empty={!row.stage} title={[row.stage, ...row.stages.filter(stage => stage !== row.stage)].filter(Boolean).join(" · ")}>
            {row.stage || "—"}
          </span>
          <span className="wfi-value" data-label={agents}>{row.agents ?? "—"}</span>
          <span className="wfi-value" data-label={elapsed}>{duration(row.elapsed)}</span>
          <span className="wfi-value" data-label="Tokens" title={tokensHint}>{row.tokens?.toLocaleString() ?? "—"}</span>
          {row.fallback && row.request ? <button className="wfi-task" onClick={() => onSelectTask(row.task)}>{t("打开任务","Open task")}</button>
            : <ChevronRight size={15} aria-hidden="true" />}
        </div>;
      })}
      {matching.length > limit && <button type="button" onClick={() => setLimit(limit + 80)}>
        {t("加载更多", "Load more")} · {matching.length - limit}
      </button>}
      {!matching.length && !error && !loading && <div className="wfi-empty">
        <GitBranch size={20} aria-hidden="true" />
        <div>
          <h3>{rows.length ? t("没有匹配的工作流", "No matching workflows") : t("暂无工作流", "No workflows")}</h3>
          {!!rows.length ? <button onClick={() => update(defaultQuery)}><X size={14} />{t("清除筛选", "Clear filters")}</button>
            : <p>{t("在对话中描述目标，生成的工作流将显示在这里。", "Describe a goal in chat. Its workflow will appear here.")}</p>}
        </div>
      </div>}
    </div>
  </div>;
}
