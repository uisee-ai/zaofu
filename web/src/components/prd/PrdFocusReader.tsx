import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowLeft, Check, Copy, Quote } from "lucide-react";
import type { MainBotPrdPreviewDoc } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";
import { resolvedLanguage } from "../../lib/uiPreferences";
import { DocumentMarkdown } from "../agent-session/DocumentMarkdown";
import { documentReferences } from "../agent-session/documentReferences";
import { prdMarkdownPages } from "../channel/prdMarkdownPages";
import { prdMarkdownView, prdReadingSections, type PrdAudienceView, type PrdViewIndex } from "../channel/prdMarkdownViews";
import { prdAudienceSections, prdChanges, prdSections, type PrdQuote, type PrdSection } from "./prdReadingModel";
import { buildPrdBrief, cleanHeading } from "./prdBrief";
import { PrdBrief } from "./PrdBriefView";
import "./PrdFocusReader.css";

type View = "brief" | PrdAudienceView | "source" | "full" | "diff";

export function PrdReadingDialog({ onBack, children }: { onBack: () => void; children: ReactNode }) {
  const { t, preferences } = useUiPreferences();
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  return <dialog ref={dialog} className="prd-focus" data-testid="mb-prd-panel" aria-label={t("PRD preview")}
    onCancel={event => { event.preventDefault(); onBack(); }}>
    <div className="prd-focus-top">
      <button type="button" onClick={onBack} data-testid="prd-back">
        <ArrowLeft size={16} /> {resolvedLanguage(preferences) === "zh-CN" ? "返回" : "Back"}
      </button>
    </div>
    {children}
  </dialog>;
}

// Only the reading position survives re-opening. Never cache a PRD or a quoted passage here.
function recall(key: string) {
  try { return Math.max(0, Number(sessionStorage.getItem(key)) || 0); } catch { return 0; }
}
function remember(key: string, value: number) {
  try { sessionStorage.setItem(key, String(value)); } catch { /* storage may be disabled */ }
}

function SectionBody({ section, definitions }: { section: PrdSection; definitions: string }) {
  return section.plain ? <pre>{section.content}</pre> :
    prdReadingSections(section.content).map(({ content, auditTitle }, i) =>
      auditTitle ? <details key={i}><summary>{auditTitle}</summary>
        <DocumentMarkdown content={content} definitions={definitions} />
      </details> : <DocumentMarkdown key={i} content={content} definitions={definitions} />);
}

const sectionNumber = (id: number) => id ? String(id).padStart(2, "0") : "·";

interface Props {
  doc: MainBotPrdPreviewDoc;
  conversationId: string;
  initialView?: "full" | "diff";
  changeSummary?: string;
  busy: boolean;
  onQuote: (quote: PrdQuote) => void;
}

export function PrdFocusReader({ doc, conversationId, initialView, changeSummary, busy, onQuote }: Props) {
  const { t, preferences } = useUiPreferences();
  const zh = resolvedLanguage(preferences) === "zh-CN";
  const key = "zf.prd:" + JSON.stringify([doc.project_id, conversationId, doc.thread_id, doc.revision, doc.artifact_digest]);
  const full = useMemo(() => prdSections(doc.markdown, doc.title), [doc]);
  const brief = useMemo(() => buildPrdBrief(full), [full]);
  const changes = useMemo(() => prdChanges(
    doc.diff_status === "unavailable" ? "" : doc.diff_from_previous || "", full,
  ), [doc, full]);
  const [view, setView] = useState<View>(() => !initialView && brief ? "brief" :
    changes.size && initialView !== "full" ? "diff" : "full");
  const [large, setLarge] = useState(() => !!recall("zf.prd.large"));
  const [copied, setCopied] = useState(false);
  const [selection, setSelection] = useState<PrdQuote>();
  const [active, setActive] = useState(0);
  const paper = useRef<HTMLDivElement>(null);
  const definitions = useMemo(() => documentReferences(
    prdMarkdownPages(doc.markdown).filter(p => !p.plain).map(p => p.content),
  ), [doc.markdown]);
  const sections = useMemo(() => {
    if (view === "diff") return full.filter(s => changes.has(s.id));
    if (view === "brief" || view === "source" || view === "full") return full;
    const index = doc.read_views as Partial<Record<PrdAudienceView, PrdViewIndex>> | undefined;
    return prdAudienceSections(full, prdMarkdownView(doc.markdown, view, index), doc.title);
  }, [full, changes, view, doc]);
  const changed = (s: PrdSection) => changes.has(s.id) && s.content === full[s.id - full[0].id]?.content;
  const contents = sections.filter(s => s.id || view === "diff" || changed(s));
  const pageCount = view === "brief" || view === "diff" ? 1 : sections[sections.length - 1].page + 1;
  const [location, setLocation] = useState<{ page: number; target?: number }>(() => ({
    page: recall(key + view),
  }));
  const page = Math.min(location.page, pageCount - 1);
  const positionKey = key + view + page;
  const visible = view === "diff" ? sections : sections.filter(s => s.page === page);
  const previous = doc.previous_revision || doc.revision - 1;
  const unavailable = doc.diff_status === "unavailable" || (!changes.size && doc.revision > 1 &&
    doc.diff_status !== "initial" && doc.diff_status !== "unchanged");

  function navigate(next: View, section?: PrdSection, toPage?: number) {
    if (paper.current) remember(positionKey, paper.current.scrollTop);
    setSelection(undefined);
    setView(next);
    setLocation({ page: toPage ?? section?.page ?? recall(key + next), target: section?.id });
  }
  function activeSection() {
    const el = paper.current!;
    const top = el.getBoundingClientRect().top;
    const items = Array.from(el.querySelectorAll<HTMLElement>("[data-prd-section]"));
    const end = el.scrollTop > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 2;
    const item = end ? items.at(-1) : items.reverse().find(node => node.getBoundingClientRect().top <= top + 48);
    setActive(Number(item?.dataset.prdSection) || contents[0]?.id || 0);
  }

  useLayoutEffect(() => {
    const el = paper.current!;
    remember(key + view, page);
    if (location.target != null) {
      el.querySelector(`[data-prd-section="${location.target}"]`)?.scrollIntoView({ block: "start" });
    } else {
      el.scrollTop = recall(positionKey);
    }
    activeSection();
    // Child nodes can be replaced before layout cleanup. Save on scroll and before navigation.
  }, [location, positionKey]);

  // Range offsets are relative to the selected section's visible text, not raw Markdown.
  useEffect(() => {
    const capture = () => {
      const sel = window.getSelection();
      const range = sel?.rangeCount === 1 && !sel.isCollapsed ? sel.getRangeAt(0) : null;
      const node = range?.startContainer;
      const block = (node instanceof Element ? node : node?.parentElement)?.closest<HTMLElement>("[data-prd-body]");
      if (!range || !block || !paper.current?.contains(block) || !block.contains(range.endContainer)) {
        setSelection(undefined);
        return;
      }
      const text = range.toString();
      const prefix = document.createRange();
      prefix.selectNodeContents(block);
      prefix.setEnd(range.startContainer, range.startOffset);
      const start = prefix.toString().length;
      setSelection(text.trim() ? { section: block.dataset.prdBody!, digest: doc.artifact_digest,
        view, start, end: start + text.length, text } : undefined);
    };
    document.addEventListener("selectionchange", capture);
    return () => document.removeEventListener("selectionchange", capture);
  }, [doc, view]);

  const labels: Record<View, string> = {
    brief: zh ? "审阅概览" : "Review brief",
    full: zh ? "全文" : "Full text", diff: zh ? "只看变更" : "Changes",
    product: t("Product"), architecture: t("Architecture"), developer: t("Developer"), source: t("Source"),
  };
  const jump = (id: number) => navigate(view === "brief" ? "full" : view, contents.find(s => s.id === id));
  const tocLabel = view === "brief" ? (zh ? "原文章节" : "Source chapters") : zh ? "章节目录" : "Contents";

  return <div className="prd-focus-reader" data-testid="prd-document-reader" data-large={large} data-view={view}>
    <div className="prd-focus-tools">
      <div className="prd-focus-views" role="group" aria-label={t("PRD reading view")}>
        {(Object.keys(labels) as View[]).map(id => (id === "brief" && !brief) || (id === "diff" && !changes.size) ? null :
          <button key={id} type="button" aria-pressed={view === id} data-testid={id === "diff" ? "mb-prd-diff-tab" : undefined}
            onClick={() => navigate(id)}>{labels[id]}</button>)}
      </div>
      <button type="button" title={zh ? "放大字号" : "Larger text"} aria-pressed={large} data-testid="prd-font"
        onClick={() => { remember("zf.prd.large", Number(!large)); setLarge(!large); }}>A{large ? "−" : "+"}</button>
      <button type="button" aria-label={t("Copy PRD markdown")} title={t("Copy PRD markdown")}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(doc.markdown);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1600);
          } catch { /* clipboard permission denied */ }
        }}>{copied ? <Check size={15} /> : <Copy size={15} />}</button>
    </div>
    <div className="prd-focus-grid">
      <nav aria-label={tocLabel} className="prd-focus-index">
        <strong>{tocLabel}</strong>
        {contents.map(s => <button key={s.id} type="button" aria-current={view !== "brief" && s.id === active ? "location" : undefined}
          onClick={() => jump(s.id)} data-testid={`prd-nav-${s.id}`}>
          <span>{sectionNumber(s.id)}</span>{cleanHeading(s.title)}
          {changed(s) && <i aria-label={zh ? "已修改" : "Changed"} />}
        </button>)}
      </nav>
      <select className="prd-focus-select" aria-label={tocLabel} value={view === "brief" ? "" : active} onChange={e => jump(Number(e.target.value))}>
        {view === "brief" && <option disabled value="">{zh ? "跳转至原文章节" : "Jump to source section"}</option>}
        {contents.map(s => <option key={s.id} value={s.id}>{sectionNumber(s.id)}　{cleanHeading(s.title)}</option>)}
      </select>
      <div ref={paper} tabIndex={0} className="prd-focus-paper" onScroll={e => { remember(positionKey, e.currentTarget.scrollTop); activeSection(); }}
        data-testid={view === "diff" ? "mb-prd-diff-view" : "mb-prd-rendered-body"}>
        <article>
          {unavailable && <p className="prd-focus-warning" role="status">
            {zh ? "无法读取上一版，当前展示本版内容。" : "The previous version is unavailable for comparison."}
          </p>}
          {doc.diff_status === "unchanged" && <p>{zh ? "与上一版内容相同" : "No changes from the previous version"}</p>}
          {view === "diff" && <div className="prd-focus-intro">
            <small>v{previous} → v{doc.revision}</small><h1>{doc.title}</h1>
            <p>{zh ? `共修改 ${changes.size} 节` : `Changed sections · ${changes.size}`}{changeSummary && " · " + changeSummary}</p>
          </div>}
          {view === "brief" && brief && <PrdBrief model={brief} doc={doc} zh={zh} changes={changes.size}
            definitions={definitions} onSource={s => navigate("full", s)} onDiff={() => navigate("diff")} />}
          {view !== "brief" && visible.map(s => {
            const title = [s.id ? sectionNumber(s.id) : "", s.title].filter(Boolean).join(" ");
            return <section key={s.id} data-prd-section={s.id}>
              {view === "diff" ? <>
                <h2>{sectionNumber(s.id)}　{cleanHeading(s.title)}</h2>
                {changes.get(s.id)?.map((change, i) => <div key={i} className="prd-delta">
                  {change.removed.length > 0 && <del data-label={zh ? "修改前" : "Before"}>
                    {s.plain ? change.removed.join("\n") : <DocumentMarkdown content={change.removed.join("\n")} definitions={definitions} />}
                  </del>}
                  {change.added.length > 0 && <ins data-label={zh ? "修改后" : "After"}>
                    {s.plain ? change.added.join("\n") : <DocumentMarkdown content={change.added.join("\n")} definitions={definitions} />}
                  </ins>}
                </div>)}
                <button type="button" className="prd-context" onClick={() => navigate("full", s)}>
                  {zh ? "查看上下文" : "View context"}
                </button>
              </> : <>
                <div data-prd-body={title}>
                  {view === "source" ? <pre>{s.content}</pre> : <SectionBody section={s} definitions={definitions} />}
                </div>
                <button type="button" className="prd-quote" disabled={busy} data-testid={`prd-quote-${s.id}`}
                  onClick={() => onQuote({ section: title, text: s.content, view: view + "/markdown",
                    digest: doc.artifact_digest, start: 0, end: s.content.length })}>
                  <Quote size={13} />{zh ? "引用本节" : "Quote section"}
                </button>
              </>}
            </section>;
          })}
          {pageCount > 1 && <div className="mb-prd-pager">
            <button disabled={page === 0} type="button" onClick={() => navigate(view, undefined, page - 1)}>{zh ? "上一页" : "Prev"}</button>
            <span>{page + 1} / {pageCount}</span>
            <button disabled={page + 1 === pageCount} type="button" onClick={() => navigate(view, undefined, page + 1)}>{zh ? "下一页" : "Next"}</button>
          </div>}
        </article>
      </div>
      {selection && <button type="button" className="prd-selection" disabled={busy}
        onMouseDown={event => event.preventDefault()} onClick={() => onQuote(selection)} data-testid="prd-quote-selection">
        <Quote size={14} /> {zh ? "引用选文" : "Quote selection"}
      </button>}
    </div>
  </div>;
}
