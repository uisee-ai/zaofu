import { useMemo } from "react";
import { Code2, Eye, FileCode2 } from "lucide-react";
import { MarkdownText } from "../agent-session/MarkdownText";
import type { MainBotRenderedTurn } from "./types";
import { splitArtifacts, usePreviewText, type OpenArtifact } from "./htmlArtifacts";
import "./HtmlArtifacts.css";

export function ArtifactMessage({ turn, isStreaming, onPreviewHtml }: {
  turn: MainBotRenderedTurn; isStreaming?: boolean; onPreviewHtml: OpenArtifact;
}) {
  const tr = usePreviewText();
  const { content, messageId, id } = turn;
  const parts = useMemo(() => isStreaming ? [content] : splitArtifacts(content, messageId || id),
    [content, messageId, id, isStreaming]);
  return <div className="mb-markdown-host">
    {parts.map((part, i) => {
      if (typeof part === "string") return part.trim() ?
        <MarkdownText key={i} className="mb-markdown" content={part} isStreaming={isStreaming}/> : null;
      const format = part.filename.toLowerCase().endsWith(".svg") ? "SVG" : "HTML";
      return <div key={part.id} className="mb-artifact-card">
        <FileCode2 size={19} aria-hidden/>
        <div><strong title={part.title}>{part.title}</strong>
          <span>{part.title !== part.filename && <span className="mb-artifact-filename">{part.filename} · </span>}{part.source.split("\n").length}
            {tr(" 行", " lines")} · {(new Blob([part.source]).size / 1024).toFixed(1)} KB</span></div>
        <button type="button" className="mb-icon-btn" aria-label={tr("查看源码", "View source")}
          title={tr("查看源码", "View source")} onClick={() => onPreviewHtml(part, "source")}><Code2 size={16}/></button>
        <button type="button" className="mb-btn-ghost mb-btn-sm" aria-label={tr("预览 ", "Preview ") + format}
          data-testid="mb-preview-html-btn" onClick={() => onPreviewHtml(part, "preview")}>
          <Eye size={14}/>{tr("预览", "Preview")}</button>
      </div>;
    })}
  </div>;
}
