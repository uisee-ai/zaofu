import { useUiPreferences } from "../../app/UiPreferences";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { DocumentMarkdown } from "../agent-session/DocumentMarkdown";
import { previewQuote } from "./workflowReviewModel";
import { planReviewBlocks, selectedPlanBlocks, type PlanQuote } from "./planReviewDocument";
import { planMarkdownPages } from "../delivery-trace/planMarkdownPages";

export default function PlanReviewDocument({ body, disabled, onSelect, agentControls, documentControls }: {
  body: string; disabled: boolean;
  onSelect: (quote: PlanQuote | null, rect?: DOMRect) => void;
  agentControls: ReactNode;
  documentControls?: ReactNode;
}) {
  const { t: uiText } = useUiPreferences();
  const [raw, setRaw] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const select = useRef(onSelect); select.current = onSelect;
  const blocks = useMemo(() => {
    const { blocks, definitions } = planReviewBlocks(body);
    return blocks.map(block => ({ ...block, pages: planMarkdownPages(block.source + definitions) }));
  }, [body]);
  useEffect(() => {
    let frame = 0;
    const capture = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (disabled) { select.current(null); return; }
        const selection = window.getSelection();
        const quote = raw ? previewQuote(selection, root.current) : selectedPlanBlocks(selection, root.current, body);
        select.current(quote, quote ? selection!.getRangeAt(0).getBoundingClientRect() : undefined);
      });
    };
    const dismiss = () => { cancelAnimationFrame(frame); select.current(null); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") dismiss(); };
    document.addEventListener("selectionchange", capture);
    document.addEventListener("scroll", dismiss, true);
    document.addEventListener("keydown", escape);
    window.addEventListener("resize", dismiss);
    dismiss();
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener("selectionchange", capture);
      document.removeEventListener("scroll", dismiss, true);
      document.removeEventListener("keydown", escape);
      window.removeEventListener("resize", dismiss);
    };
  }, [body, raw, disabled]);
  return <>
    <nav className="plan-source-toolbar" aria-label={uiText("Plan document view")}>
      {documentControls}
      <button type="button" title={uiText("Formatted view")} aria-pressed={!raw} onClick={() => { setRaw(false); onSelect(null); }}>{uiText("Preview")}</button>
      <button type="button" title={uiText("Markdown source")} aria-pressed={raw} onClick={() => { setRaw(true); onSelect(null); }}>{uiText("Raw")}</button>
      {agentControls}
      <small>{uiText("Select text, then choose “Quote to Agent” to request a change.")}</small>
    </nav>
    <div ref={root} className="plan-bound-document" data-testid="plan-review-document">
      {raw ? <pre className="plan-artifact-source" data-review-field="plan-artifact" data-testid="plan-review-source" tabIndex={0}>{body}</pre>
        : blocks.map(block => <section className="plan-review-block" key={block.start}>
          <div data-plan-block data-source-start={block.start} data-source-end={block.end}>
            {block.pages.map((page, index) => page.plain
              ? <pre key={index} className="plan-document-source">{page.source}</pre>
              : <DocumentMarkdown key={index} content={page.markdown} />)}
          </div>
        </section>)}
    </div>
  </>;
}
