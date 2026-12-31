import { CopySource, DeviceButtons, PreviewSafety } from "./PreviewControls";
import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, Download, Eye, FileCode2, FileText, FolderSearch, Globe, History, Image, Maximize2, Minimize2,
  Pin, PinOff, Plus, Quote, RefreshCw, X } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { MarkdownText } from "../agent-session/MarkdownText";
import { previewFileRef, ReferencePreviewContext } from "../agent-session/referencePreview";
import { FileSource, PAGE_LINES, type Range } from "./FileSource";
import { FileMedia, mediaBytes } from "./FileMedia";
import { fileKind, fileLink, fileQuote, type FileMode, type FileTab } from "./fileWorkspace";
import { HtmlPreviewFrame } from "./HtmlPreviewFrame";
import { TurnDiffContext } from "./TurnDiffSummary";
import { useFilePreview } from "./useFilePreview";
import "./FileWorkspacePane.css";

type Context = NonNullable<React.ContextType<typeof TurnDiffContext>>;
type Props = {
  files: { path: string }[]; query: string; loading: boolean;
  onQuery: (value: string) => void; onAttach: (path: string) => void; onClose: () => void;
};

function FileIcon({path}: {path: string}) {
  const kind = fileKind(path);
  const Icon = kind === "html" ? Globe : kind === "image" ? Image : kind === "code" ? FileCode2 : FileText;
  return <Icon size={14} className={"mb-kind-" + kind} aria-hidden />;
}

export function FileWorkspacePane({ files, query, loading, onQuery, onAttach, onClose }: Props) {
  const context = useContext(TurnDiffContext)!;
  const { t } = useUiPreferences();
  const ws = context.files;
  const active = ws.tabs.find(f => f.id === ws.active);
  const [explore, setExplore] = useState(false);
  const [big, setBig] = useState(false);
  const current = useRef<HTMLButtonElement>(null);
  const pending = useRef<number>();
  useEffect(() => () => window.clearTimeout(pending.current), [active?.id]);
  function openFromList(path: string, clicks: number) {
    window.clearTimeout(pending.current);
    const open = () => { setExplore(true); ws.open({ path }, clicks >= 2); };
    // Let a second click reach the same row before the full-height list shrinks.
    if (clicks === 1 && !active) pending.current = window.setTimeout(open, 300);
    else open();
  }
  const expanded = !!active && big;
  useLayoutEffect(() => {
    current.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (!active) { setBig(false); setExplore(false); }
  }, [active?.id]);
  useEffect(() => {
    function escape(e: KeyboardEvent) {
      if (e.key === "Escape" && expanded && !document.querySelector("dialog[open]")) {
        e.preventDefault();
        setBig(false);
      }
    }
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [expanded]);
  return <section className="mb-surface-pane mb-workspace-files" data-testid="mb-pane-files" data-expanded={expanded}>
    {active && <div className="mb-files-bar">
      <button type="button" className="mb-icon-btn" aria-label={t("Browse files")} title={t("Browse files")}
        aria-pressed={explore} onClick={() => setExplore(!explore)}><FolderSearch size={16}/></button>
      <div className="mb-file-tabs">
        {ws.tabs.map(tab => <div key={tab.id} className="mb-file-tab" data-active={tab.id === active.id}>
          <button type="button" ref={tab.id === active.id ? current : undefined} aria-pressed={tab.id === active.id}
            className={tab.pinned ? "kept" : "temporary"} title={tab.path + (tab.comparison ? " · " + tab.comparison : "")}
            onClick={() => ws.select(tab.id)} onDoubleClick={() => ws.update(tab.id, { pinned: true })}>
            <FileIcon path={tab.path}/><bdi>{tab.path.split("/").pop()}</bdi>{tab.pinned && <Pin size={11}/>}
          </button>
          <button type="button" className="mb-icon-btn" aria-label={t("Close") + " " + tab.path}
            onClick={() => ws.close(tab.id)}><X size={13}/></button>
        </div>)}
      </div>
      <button type="button" className="mb-icon-btn" title={t(expanded ? "Back to chat" : "Expand preview")}
        aria-label={t(expanded ? "Back to chat" : "Expand preview")} onClick={() => setBig(!expanded)}>
        {expanded ? <Minimize2 size={15}/> : <Maximize2 size={15}/>}
      </button>
    </div>}
    {(!active || explore) && <div className="mb-files-listing" data-split={!!active}>
      <input type="search" className="mb-inline-input" placeholder={t("Filter workspace files…")}
        aria-label={t("Filter workspace files…")} value={query} onChange={e => onQuery(e.target.value)}/>
      <div className="mb-file-list">
        {files.length ? files.map(({path}) => <div key={path} className="mb-file-row">
          <button type="button" className="mb-file-open-btn" title={path}
            onClick={e => openFromList(path, e.detail)}>
            <FileIcon path={path}/><bdi className="mono">{path}</bdi>
          </button>
          {fileKind(path) !== "code" && <button type="button" className="mb-btn-ghost mb-btn-sm"
            data-testid="mb-project-preview" onClick={() => { setExplore(false); ws.open({ path, mode: "preview" }); }}>
            <Eye size={14}/>{t("Preview")}
          </button>}
          <button type="button" className="mb-icon-btn" aria-label={t("Attach file") + " " + path}
            title={t("Attach @file to Composer")} onClick={() => onAttach(path)}><Plus size={13}/></button>
        </div>) : <p className="mb-empty-note">{loading ? t("Scanning project files…") : t("No files match filter.")}</p>}
      </div>
    </div>}
    {active && <Reader key={JSON.stringify([active.id, active.revision])} tab={active} context={context}
      onQuote={() => { setExplore(false); setBig(false); }} onClose={onClose} onAttach={onAttach} />}
  </section>;
}

function Reader({ tab, context, onQuote, onAttach, onClose }: {
  tab: FileTab; context: Context; onQuote: () => void;
} & Pick<Props, "onClose" | "onAttach">) {
  const { t } = useUiPreferences();
  const { files: ws, projectId, thread, checkoutId, root } = context;
  const { data, html, error } = useFilePreview(projectId, thread, checkoutId || "", tab);
  const { path, mode, id } = tab;
  const kind = fileKind(path);
  const media = kind === "image" || kind === "pdf";
  const mediaValue = media ? data?.presentation?.media : undefined;
  const entry = data?.presentation?.entry;
  const currentOnly = tab.currentOnly || data?.currentOnly;
  const hasHistory = data?.after || data?.hasMediaHistory;
  const [phone, setPhone] = useState(false);
  const [badLink, setBadLink] = useState(false);
  const body = useRef<HTMLDivElement>(null);
  const [range, setRange] = useState<Range>();
  const [selection, setSelection] = useState("");
  const [page, setPage] = useState(0);
  const showingDiff = mode === "diff";
  const reading = mode === "preview";
  const source = mode === "before" ? data?.before?.content : mode === "after" ? data?.after?.content : data?.source;
  const rows = showingDiff ? data?.rows : undefined;
  const lines = rows?.length ?? (source?.split("\n").length || 0);
  const pageCount = Math.ceil(lines / PAGE_LINES);
  const version = mode === "before" ? data?.before?.blob : mode === "after" ? data?.after?.blob :
    showingDiff && range?.side === "old" ? data?.base : data?.version;
  const positionKey = JSON.stringify([id, tab.versionChoice, mode]);
  const positions = ws.positions;
  const [missingLine, setMissingLine] = useState(false);

  useLayoutEffect(() => {
    const viewport = body.current;
    if (!viewport || !data) return;
    const saved = positions.get(positionKey);
    const reveal = mode === "source" && tab.line && tab.revision !== saved?.revision ? tab.line : undefined;
    const line = reveal || saved?.line;
    const next = reveal ? Math.floor((reveal - 1) / PAGE_LINES) : (saved?.page ?? 0);
    setPage(Math.max(0, Math.min(next, pageCount - 1)));
    setMissingLine(!!reveal && reveal > lines);
    setRange(line && line <= lines && !showingDiff ? { from: line, to: line } : undefined);
    setSelection("");
    const frame = requestAnimationFrame(() => {
      const row = reveal && viewport.querySelector<HTMLElement>('[data-line="' + reveal + '"]');
      if (row) row.scrollIntoView({ block: "center", inline: "nearest" });
      else viewport.scrollTo(saved?.left || 0, saved?.top || 0);
    });
    return () => {
      cancelAnimationFrame(frame);
      positions.set(positionKey, { top: viewport.scrollTop, left: viewport.scrollLeft, revision: tab.revision,
        page: Number(viewport.dataset.page), line: Number(viewport.dataset.current) || undefined });
      if (positions.size > 160) positions.delete(positions.keys().next().value!);
    };
  }, [positionKey, data, positions, lines, pageCount, showingDiff, mode, tab.line, tab.revision]);

  useEffect(() => {
    function selectedText() {
      const sel = window.getSelection();
      const viewport = body.current;
      if (!viewport || !sel || sel.isCollapsed || !viewport.contains(sel.anchorNode) || !viewport.contains(sel.focusNode)) {
        return;
      }
      if (reading) {
        setSelection(sel.toString().trim());
      } else if (!showingDiff) {
        const selected = sel.getRangeAt(0);
        const row = (node: Node) => Number((node instanceof Element ? node : node.parentElement)
          ?.closest<HTMLElement>("[data-line]")?.dataset.line);
        const from = row(selected.startContainer), to = row(selected.endContainer);
        if (from && to) {
          setRange({ from, to });
          setSelection(sel.toString());
        }
      }
    }
    document.addEventListener("selectionchange", selectedText);
    return () => document.removeEventListener("selectionchange", selectedText);
  }, [reading, showingDiff]);

  function change(next: FileMode) {
    setBadLink(false);
    ws.update(id, { mode: next });
  }
  function choose(versionChoice: "latest" | "history") {
    ws.open({ ...tab, line: undefined, versionChoice, currentOnly: currentOnly || (!tab.versionChoice && !hasHistory),
      tree: tab.tree || data?.version,
      mode: kind === "code" ? "source" : "preview" }, tab.pinned);
  }
  function download() {
    if ((source === undefined && !mediaValue) || showingDiff) return;
    const payload = mediaValue ? mediaBytes(mediaValue) : source || "";
    const url = URL.createObjectURL(new Blob([payload], { type: "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = path.split("/").pop() || "download";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const excerpt = selection || (range && (rows
    ? rows.find(row => row.lineNumber === range.from && row.side === range.side)?.text
    : source?.split("\n").slice(range.from - 1, range.to).join("\n")));
  const tooLong = !!excerpt && excerpt.length > 8000;
  function quote() {
    if (!excerpt || tooLong) return;
    const ref = (range?.side || mode) + " · " + (version || t("Current worktree"));
    ws.quote(fileQuote(path, excerpt, ref, range?.from, range?.to));
    onQuote();
    setSelection("");
    setRange(undefined);
    window.getSelection()?.removeAllRanges();
  }
  const blocked = !!error && !showingDiff && mode !== "before" && mode !== "after";
  const prompt = data?.choose && (reading || (mode === "source" && source === undefined));
  const latest = tab.versionChoice === "latest";
  const savedSource = mode === "source" && data?.choose && source !== undefined;
  const versionLabel = latest ? t("Current worktree") : tab.versionChoice || savedSource
    ? t("Historical version") : t("Workspace changed. Compare the saved versions.");
  const versions = <div className="mb-version-actions">
    {!latest && <button type="button" className={prompt ? "mb-btn-primary" : "mb-btn-ghost mb-btn-sm"}
      onClick={() => choose("latest")}><Eye size={14}/>{t("Preview latest version")}</button>}
    {currentOnly || (!tab.versionChoice && !hasHistory) ? <span>{t("Historical version unavailable.")}</span>
      : (latest || prompt || mode === "diff" || mode === "before" || mode === "after") &&
        <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={() => choose("history")}>
          <History size={14}/>{t("View historical version")}</button>}
  </div>;
  return <div className="mb-file-reader" data-testid="mb-file-reader" aria-label={t("File preview")}>
    <div className="mb-reader-tools">
      <div className="mb-file-modes">
        {kind !== "code" && <button type="button" aria-pressed={reading} onClick={() => change("preview")}>
          {kind === "markdown" ? t("Reading view") : t("Preview")}</button>}
        {!media && <button type="button" aria-pressed={mode === "source"} onClick={() => change("source")}>{t("Source")}</button>}
        {data?.rows && <button type="button" aria-pressed={showingDiff} onClick={() => change("diff")}>{t("Diff")}</button>}
        {data?.before && <button type="button" aria-pressed={mode === "before"} onClick={() => change("before")}>{t("Before")}</button>}
        {data?.after && <button type="button" aria-pressed={mode === "after"} onClick={() => change("after")}>{t("After")}</button>}
      </div>
      <div className="mb-reader-actions">
        {html && reading && !prompt && <DeviceButtons phone={phone} change={setPhone}/>}
        {kind === "html" && !prompt && !showingDiff && source !== undefined && !data?.truncated &&
          <CopySource source={source}/>}
        {html && reading && !prompt && <PreviewSafety/>}
        <button type="button" className="mb-icon-btn" aria-label={t(tab.pinned ? "Unpin tab" : "Pin tab")}
          title={t(tab.pinned ? "Unpin tab" : "Pin tab")} onClick={() => ws.update(id, { pinned: !tab.pinned })}>
          {tab.pinned ? <PinOff size={14}/> : <Pin size={14}/>}</button>
        <button type="button" className="mb-icon-btn" aria-label={t("Refresh")} title={t("Refresh")}
          onClick={() => ws.open({ ...tab, line: undefined }, tab.pinned)}><RefreshCw size={14}/></button>
        {!prompt && !showingDiff && (source !== undefined || mediaValue) && !data?.truncated &&
          <button type="button" className="mb-icon-btn" aria-label={t("Download file")} title={t("Download file")}
            onClick={download}><Download size={14}/></button>}
      </div>
    </div>
    {data && !prompt && (data.choose || tab.versionChoice || data.stale || (reading && entry)) &&
      <div className="mb-version-strip">
        {reading && entry ? <bdi title={entry}>{t("Standalone build")} · {entry}</bdi>
          : <span>{versionLabel}</span>}
        {(data.choose || tab.versionChoice) && versions}
      </div>}
    {data?.truncated && <div className="mb-notice-strip">{t("Only part of this file is shown.")}</div>}
    {badLink && <div role="alert">{t("File unavailable in this workspace.")}</div>}
    {missingLine && <div role="status">{t("Line outside the available file.")}</div>}
    <div className="mb-reader-content" data-page={page} data-current={range?.from} ref={body}>
      {html && <div hidden={!reading} className="mb-file-html" data-phone={phone}><HtmlPreviewFrame title={path} html={html}/></div>}
      {!data ? <p role="status">{t("Preparing preview…")}</p>
        : prompt ? <div className="mb-version-choice">
          <History size={24} aria-hidden/>
          <strong role={hasHistory || currentOnly ? "status" : "alert"}>{currentOnly ? t("Current build only")
            : hasHistory ? t("Choose a version") : t("File changed since this reply.")}</strong>
          {currentOnly ? <p>{t("This output was not saved with the reply. You can preview the current file.")}</p>
            : hasHistory && <p>{t("The workspace changed. Open the current file or revisit the saved copy.")}</p>}
          {versions}
        </div>
        : reading && mediaValue && !blocked ? <FileMedia path={path} value={mediaValue}/>
        : (blocked || (showingDiff && !rows) || (!showingDiff && source === undefined))
          ? <p role="alert">{t(error || "File unavailable in this workspace.")}</p>
          : reading && kind === "html" ? !html && <p role="status">{t("Preparing preview…")}</p>
          : reading ? <ReferencePreviewContext.Provider value={(item, keep) => {
            const link = fileLink(previewFileRef(item) + (item.ref.anchor || ""), root, path);
            setBadLink(!link);
            if (link) ws.open({ ...link, comparison: latest ? undefined : tab.comparison }, keep);
          }}>
            <MarkdownText content={source || ""} className="mb-file-markdown mb-markdown"/>
          </ReferencePreviewContext.Provider>
          : <>
            {showingDiff && data.partial && <p role="status">{t("Only part of this diff is shown.")}</p>}
            {showingDiff && !rows?.length ? <p>{t("No changes in this comparison.")}</p> :
              <FileSource key={mode} path={path} source={source || ""} rows={rows} range={range} page={page}
                onSelect={r => { setSelection(""); setRange(r); }}/>}
          </>}
    </div>
    {!reading && pageCount > 1 && <div className="mb-file-pages">
      {[-1, 1].map(step => <button type="button" key={step} className="mb-btn-ghost mb-btn-sm"
        disabled={page + step < 0 || page + step >= pageCount}
        onClick={() => { setPage(page + step); setRange(undefined); setSelection(""); body.current?.scrollTo(0, 0); }}>
        {step < 0 ? t("Previous page") : t("Next page")}</button>)}
      <span>{page + 1} / {pageCount}</span>
    </div>}
    <footer className="mb-reader-footer">
      <button type="button" className="mb-icon-btn" aria-label={t("Back to chat")} title={t("Back to chat")}
        onClick={onClose}><ArrowLeft size={14}/></button>
      <bdi className="mono" title={path}>{path}</bdi>
      <small title={version}>{version?.slice(0, 8) || (data && !blocked ? t("Current worktree") : "")}{range ? " · L" + range.from +
        (range.from === range.to ? "" : "–" + range.to) : ""}</small>
      {tooLong ? <span role="status">{t("Select up to 8,000 characters.")}</span> : excerpt ?
        <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={quote}><Quote size={13}/>{t("Quote selection")}</button>
        : !tab.comparison && source !== undefined && <button type="button" className="mb-btn-ghost mb-btn-sm"
          onClick={() => { onAttach(path); onQuote(); }}><Plus size={13}/>{t("Attach file")}</button>}
    </footer>
  </div>;
}
