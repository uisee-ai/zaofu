import { useMemo, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Code2, Copy } from "lucide-react";
import { useUiPreferences } from "../../app/UiPreferences";
import { DocumentMarkdown } from "../agent-session/DocumentMarkdown";
import { documentReferences } from "../agent-session/documentReferences";
import { prdMarkdownPages } from "../channel/prdMarkdownPages";
import {
  prdMarkdownView,
  prdReadingSections,
  type PrdAudienceView,
  type PrdViewIndex,
} from "../channel/prdMarkdownViews";

export interface PrdDocumentReaderProps {
  title: string;
  markdown: string;
  readViews?: Partial<Record<PrdAudienceView, PrdViewIndex>>;
  diffFromPrevious?: string;
}

const AUDIENCE_VIEWS: ReadonlyArray<{ id: PrdAudienceView; label: string }> = [
  { id: "product", label: "Product" },
  { id: "architecture", label: "Architecture" },
  { id: "developer", label: "Developer" },
];

/** Shared read-only PRD renderer with audience views, pagination, source, and diff toggle. */
export function PrdDocumentReader({
  title,
  markdown,
  readViews,
  diffFromPrevious = "",
}: PrdDocumentReaderProps) {
  const { t } = useUiPreferences();
  const [audienceView, setAudienceView] = useState<PrdAudienceView>("product");
  const [mode, setMode] = useState<"rendered" | "source" | "diff">("rendered");
  const [pageIndex, setPageIndex] = useState(0);
  const [copied, setCopied] = useState(false);

  const viewMarkdown = useMemo(
    () => (mode === "source" ? markdown : prdMarkdownView(markdown, audienceView, readViews)),
    [markdown, readViews, audienceView, mode],
  );
  const definitions = useMemo(
    () => documentReferences(prdMarkdownPages(markdown).filter((p) => !p.plain).map((p) => p.content)),
    [markdown],
  );
  const pages = useMemo(() => prdMarkdownPages(viewMarkdown), [viewMarkdown]);
  const safePage = Math.min(pageIndex, Math.max(pages.length - 1, 0));
  const currentPage = pages[safePage] ?? { content: "", plain: false };
  const sections = useMemo(() => prdReadingSections(currentPage.content), [currentPage.content]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(markdown);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      /* ignore clipboard error */
    }
  };

  return (
    <div className="mb-prd-reader" data-testid="prd-document-reader">
      <div className="mb-prd-toolbar">
        <div className="mb-prd-view-pills" role="tablist" aria-label={t("PRD reading view")}>
          {AUDIENCE_VIEWS.map((v) => (
            <button
              key={v.id}
              type="button"
              role="tab"
              aria-selected={mode === "rendered" && audienceView === v.id}
              className={`mb-prd-pill ${mode === "rendered" && audienceView === v.id ? "active" : ""}`}
              onClick={() => {
                setMode("rendered");
                setAudienceView(v.id);
                setPageIndex(0);
              }}
            >
              {t(v.label)}
            </button>
          ))}
          <button
            type="button"
            role="tab"
            aria-selected={mode === "source"}
            className={`mb-prd-pill ${mode === "source" ? "active" : ""}`}
            onClick={() => setMode("source")}
          >
            <Code2 size={12} /> {t("Source")}
          </button>
          {diffFromPrevious && (
            <button
              type="button"
              role="tab"
              aria-selected={mode === "diff"}
              className={`mb-prd-pill ${mode === "diff" ? "active" : ""}`}
              data-testid="mb-prd-diff-tab"
              onClick={() => setMode("diff")}
            >
              Diff
            </button>
          )}
        </div>
        <button
          type="button"
          className="mb-icon-btn"
          title={`${t("Copy")} ${title}`}
          aria-label={t("Copy PRD markdown")}
          onClick={() => void handleCopy()}
        >
          {copied ? <Check size={13} /> : <Copy size={13} />}
        </button>
      </div>

      {mode === "diff" && diffFromPrevious ? (
        <pre className="mb-prd-source mono" data-testid="mb-prd-diff-view">
          {diffFromPrevious}
        </pre>
      ) : mode === "source" ? (
        <pre className="mb-prd-source mono">{markdown}</pre>
      ) : (
        <div className="mb-prd-body" data-testid="mb-prd-rendered-body">
          {sections.map((sec, idx) =>
            sec.auditTitle ? (
              <details key={idx} className="mb-prd-audit">
                <summary>{sec.auditTitle}</summary>
                <DocumentMarkdown content={sec.content} definitions={definitions} />
              </details>
            ) : currentPage.plain ? (
              <pre key={idx} className="mb-prd-source mono">{sec.content}</pre>
            ) : (
              <DocumentMarkdown key={idx} content={sec.content} definitions={definitions} />
            ),
          )}
        </div>
      )}

      {mode === "rendered" && pages.length > 1 && (
        <div className="mb-prd-pager">
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            disabled={safePage === 0}
            onClick={() => setPageIndex((p) => Math.max(0, p - 1))}
          >
            <ChevronLeft size={13} /> Prev
          </button>
          <span className="mb-muted">
            Page {safePage + 1} / {pages.length}
          </span>
          <button
            type="button"
            className="mb-btn-ghost mb-btn-sm"
            disabled={safePage >= pages.length - 1}
            onClick={() => setPageIndex((p) => Math.min(pages.length - 1, p + 1))}
          >
            Next <ChevronRight size={13} />
          </button>
        </div>
      )}
    </div>
  );
}
