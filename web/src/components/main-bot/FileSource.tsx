import { memo, useEffect, useState } from "react";
import type { Token } from "./fileTokens";
import type { ReviewLine } from "./reviewModel";
import { useUiPreferences } from "../../app/UiPreferences";

export type Range = { from: number; to: number; side?: "old" | "new" };
export const PAGE_LINES = 500;

export const FileSource = memo(function FileSource({ path, source, page, range, onSelect, rows }: {
  path: string; source: string; page: number; range?: Range;
  onSelect: (r: Range) => void; rows?: ReviewLine[];
}) {
  const { t } = useUiPreferences();
  const [tokens, setTokens] = useState<Token[][]>();
  useEffect(() => {
    if (rows) return;
    let live = true;
    void import("./fileTokens").then(({highlight}) => {
      if (live) setTokens(highlight(path, source));
    }).catch(() => { /* Plain text remains readable. */ });
    return () => { live = false; };
  }, [source, path, rows]);
  const offset = page * PAGE_LINES;
  const lines = (rows ?? source.split("\n")).slice(offset, offset + PAGE_LINES);
  return <div className="mb-code-sheet mono" data-testid="mb-file-source">
    {lines.map((line, i) => {
      const index = i + offset;
      const row = typeof line === "string" ? undefined : line;
      const n = row ? row.lineNumber : index + 1;
      const selected = range && n && n >= range.from && n <= range.to && range.side === row?.side;
      return <div key={index} data-line={n} data-side={row?.side} className={"mb-source-line " +
        (row?.kind || "") + (selected ? " selected" : "")}>
        {n ? <button type="button" className="mb-line-no" aria-pressed={!!selected}
          aria-label={(row?.side ? t(row.side === "old" ? "Old" : "New") + " " : "") + t("Line {n}").replace("{n}", String(n))}
          onClick={e => {
            const anchor = e.shiftKey && range && !rows ? range.from : n;
            onSelect({ from: Math.min(n, anchor), to: Math.max(n, anchor), side: row?.side });
          }}>{n}</button> : <span />}
        <code>{row ? row.text : tokens?.[index]?.map((part, j) =>
          <span key={j} className={part.style || undefined}>{part.text}</span>) ?? line as string}</code>
      </div>;
    })}
  </div>;
});
