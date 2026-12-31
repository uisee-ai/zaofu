import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { Columns2, Download, Maximize2, Minimize2, Pencil, MessageSquarePlus } from "lucide-react";
import { previewMainBotHtml } from "../../api/mainBotClient";
import { FileSource, PAGE_LINES, type Range } from "./FileSource";
import { HtmlPreviewFrame } from "./HtmlPreviewFrame";
import { CopySource, DeviceButtons, PreviewAction, PreviewSafety } from "./PreviewControls";
import { changes, documentTitle, type HtmlArtifacts, usePreviewText } from "./htmlArtifacts";

type View = "preview" | "source" | "changes";
type Ticket = { source: string; editing?: boolean };
type Quote = { label: string; value: string };

function download(source: string, filename: string) {
  const url = URL.createObjectURL(new Blob([source], { type: "application/octet-stream" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function validate(project: string, source: string) {
  const response = await previewMainBotHtml(project, source, "fixed");
  if (!response.ok || !response.csp || !response.html || response.sandbox !== "allow-scripts") {
    throw new Error("Preview blocked");
  }
  return response.html;
}

export default function HtmlArtifactPane({ projectId, artifacts, onQuote }: {
  projectId: string; artifacts: HtmlArtifacts; onQuote?: (quote: Quote) => void;
}) {
  const tr = usePreviewText();
  const { active, mode, save } = artifacts;
  const doc = active?.doc;
  const revisions = active?.revisions || [];
  const [index, setIndex] = useState(0);
  const source = revisions[index] || "";
  const filename = doc?.filename || "index.html";
  const title = documentTitle(source, filename);
  const [view, setView] = useState<View>(mode || "source");
  const [draft, setDraft] = useState<string | undefined>(doc ? undefined : "");
  const [ticket, request] = useState<Ticket | null>(() => mode === "preview" && source ? {source} : null);
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  const [phone, setPhone] = useState(false);
  const [big, expand] = useState(false);
  const [pair, setPair] = useState(false);
  const [baseline, setBaseline] = useState(0);
  const [page, setPage] = useState(0);
  const [range, setRange] = useState<Range>();
  const editing = draft !== undefined;
  const before = revisions[baseline];
  const rows = useMemo(() => view === "changes" ? changes(before, source) : undefined, [before, source, view]);
  const count = view === "preview" ? 0 : rows?.length ?? source.split("\n").length;
  const pages = Math.ceil(count / PAGE_LINES);
  const compare = revisions.length > 1;
  const split = pair && view === "preview";
  const comparing = split || view === "changes";
  const version = "v" + (index + 1);
  const original = tr("原始版本", "Original");
  const local = tr("本地副本", "Local copy");

  // Opening a wide preview reflows long answers. Keep the invoking card in view.
  useLayoutEffect(() => {
    const origin = document.activeElement?.closest(".mb-artifact-card");
    if (origin?.getClientRects().length) origin.scrollIntoView({ block: "center", inline: "nearest" });
  }, []);

  // A ticket represents an explicit action. A superseded request can never publish a frame or a copy.
  useEffect(() => {
    if (!ticket || !projectId) return;
    let live = true;
    void validate(projectId, ticket.source).then(result => {
      if (!live) return;
      if (ticket.editing) {
        save(ticket.source);
        setBaseline(index);
        setIndex(revisions.length);
        setDraft(undefined);
        setView("preview");
        setPair(false);
      }
      setHtml(result);
      request(null);
    }).catch(reason => {
      if (!live) return;
      const status = reason?.status;
      if (status === 413 || (status === 400 && new Blob([ticket.source]).size > 2 * 1024 * 1024))
        setError(tr("内容超过 2 MiB，请缩小后再预览。", "Content exceeds 2 MiB. Reduce its size to preview."));
      else if (status === 401 || status === 403)
        setError(tr("无法预览，请检查当前项目的访问权限。", "Check your project access to preview this content."));
      else setError(tr("无法安全预览此版本，请检查内容或重试。", "Could not safely preview this version. Check the content or retry."));
      request(null);
    });
    return () => { live = false; };
  }, [ticket, projectId]);

  function reset() {
    setRange(undefined);
    setPage(0);
    setError("");
  }
  function switchView(next: View) {
    reset();
    setView(next);
    if (next === "preview" && !html) request({source});
    else request(null);
  }
  function select(i: number) {
    reset();
    if (baseline === i) setBaseline(index);
    setIndex(i);
    setHtml("");
    request(view === "preview" ? {source: revisions[i]} : null);
  }
  function quote() {
    const selection = range && view === "source" ? range : null;
    const lines = selection ? " · L" + selection.from +
      (selection.from === selection.to ? "" : "–" + selection.to) : "";
    const label = title + " · " + version + lines;
    const base = comparing ? baseline : 0;
    const diff = !selection && base !== index ? rows ?? changes(revisions[base], source) : [];
    const excerpt = selection ? source.split("\n").slice(selection.from - 1, selection.to).join("\n") :
      diff.slice(0, 24).map(row => row.text).join("\n");
    const reference = filename + " · " + (index ? local : original) +
      (!selection && base !== index ? " · v" + (base + 1) + " → " + version : "");
    const partial = excerpt.length > 1200 || diff.length > 24;
    const value = [label, reference, excerpt.slice(0, 1200), partial ? "…" : ""]
      .filter(Boolean).join("\n").replace(/^/gm, "> ");
    expand(false);
    onQuote?.({label, value});
  }
  const versionOptions = revisions.map((_, i) =>
    <option key={i} value={i}>v{i + 1} · {i ? local : original}</option>);

  return <section className="mb-surface-pane mb-preview-pane" data-testid="mb-pane-preview" data-expanded={big}>
    <div className="mb-artifact-tools">
      {editing ? <>
        <strong>{doc ? tr("编辑副本", "Edit copy") : tr("粘贴 HTML", "Paste HTML")}</strong>
        <div className="mb-artifact-spacer"/>
        {doc && <button className="mb-btn-ghost mb-btn-sm" type="button"
          onClick={() => { setDraft(undefined); switchView("source"); }}>{tr("取消", "Cancel")}</button>}
        <button type="button" className="mb-btn-primary mb-btn-sm" disabled={!!ticket || !draft.trim() || draft === source}
          onClick={() => { reset(); setHtml(""); request({source: draft, editing: true}); }}>
          {doc ? tr("预览更改", "Preview changes") : tr("预览", "Preview")}</button>
      </> : <>
        <div className="mb-file-modes">
          {(["preview", "source", "changes"] as const).map((v, i) => (compare || i < 2) &&
            <button key={v} type="button" aria-pressed={view === v} disabled={view === v} onClick={() => switchView(v)}>
              {[tr("预览","Preview"), tr("源码","Source"), tr("变更","Changes")][i]}</button>)}
        </div>
        <div className="mb-artifact-spacer"/>
        {view === "preview" ? <>
          {compare && <PreviewAction label={tr("并排对比", "Compare previews")} icon={Columns2}
            pressed={pair} onClick={() => setPair(!pair)}/>}
          <DeviceButtons phone={phone} change={setPhone}/>
        </> : view === "source" && <PreviewAction label={tr("编辑副本", "Edit copy")} icon={Pencil}
          onClick={() => { reset(); setDraft(source); }}/>}
        <CopySource source={source} key={index}/>
        <PreviewAction label={tr("下载源码", "Download source")} icon={Download}
          onClick={() => download(source, index ? version + "-" + filename : filename)}/>
      </>}
      <PreviewSafety/>
      <PreviewAction label={big ? tr("还原面板", "Restore panel") : tr("放大面板", "Expand panel")}
        icon={big ? Minimize2 : Maximize2} onClick={() => expand(!big)}/>
    </div>
    {error && <div role="alert" className="mb-artifact-error">{error}
      {!editing && <button type="button" className="mb-btn-ghost mb-btn-sm"
        onClick={() => switchView("preview")}>{tr("重试", "Retry")}</button>}</div>}
    {editing ? <textarea className="mb-artifact-editor mono" aria-label={tr("HTML 源码", "HTML source")}
      data-testid="mb-html-preview-source" value={draft} spellCheck={false} autoFocus
      placeholder={tr("在此粘贴 HTML，然后点击预览", "Paste HTML here and choose Preview")}
      onChange={e => { setDraft(e.target.value); request(null); setError(""); }}/> :
      <>
        {(html || (view === "preview" && !error)) && <div className="mb-artifact-stage"
          hidden={view !== "preview"} data-phone={phone} data-pair={split}>
          {split && <Baseline key={baseline} source={before} project={projectId} label={"v" + (baseline + 1)}/>}
          <div>{split && <span>{version}</span>}
            {html && <HtmlPreviewFrame html={html} title={title + " · " + version}/>}</div>
        </div>}
        {view !== "preview" && <div className="mb-artifact-code" key={[view, index, baseline, page].join("-")}>
          {rows && !rows.length ? <p>{tr("两个版本相同", "These versions are identical")}</p> :
            <FileSource key={view + index} path={filename} source={source} page={page} rows={rows}
              range={range} onSelect={setRange}/>}
        </div>}
        {view !== "preview" && pages > 1 && <div className="mb-file-pages">
          <button type="button" className="mb-btn-ghost" disabled={!page} onClick={() => setPage(page - 1)}>
            {tr("上一页", "Previous")}</button>{page + 1} / {pages}
          <button type="button" className="mb-btn-ghost" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            {tr("下一页", "Next")}</button>
        </div>}
      </>}
    <footer className="mb-artifact-foot">
      {editing ? <span>{tr("仅在当前页面保留，不写入项目", "Temporary copy on this page only")}</span> : <>
        {!comparing && <bdi title={title}>{title}</bdi>}
        {comparing && <>
          <select aria-label={tr("对比基准", "Compare against")} value={baseline}
            onChange={e => { reset(); setBaseline(Number(e.target.value)); }}>
            {versionOptions.filter((_, i) => i !== index)}</select> →
        </>}
        {compare ? <select aria-label={tr("当前版本", "Current version")} value={index}
          onChange={e => select(Number(e.target.value))}>{versionOptions}</select> : <span>v1 · {original}</span>}
        <div className="mb-artifact-spacer"/>
        {onQuote && <button type="button" className="mb-btn-ghost mb-btn-sm" onClick={quote}
          title={tr("引用到主对话，发送前可编辑", "Quote in the main conversation for review")}>
          <MessageSquarePlus size={14}/>{range && view === "source" ? tr("引用选中行", "Quote selection") :
            tr("反馈", "Feedback")}</button>}
      </>}
    </footer>
  </section>;
}

function Baseline({ project, source, label }: { project: string; source: string; label: string }) {
  const tr = usePreviewText();
  const [html, setHtml] = useState<string | null>("");
  useEffect(() => {
    let live = true;
    void validate(project, source).then(result => { if (live) setHtml(result); })
      .catch(() => { if (live) setHtml(null); });
    return () => { live = false; };
  }, [project, source]);
  return <div><span>{label}</span>
    {html ? <HtmlPreviewFrame html={html} title={label}/> :
      html === null && <p role="alert">{tr("此版本无法预览", "Version unavailable")}</p>}</div>;
}
