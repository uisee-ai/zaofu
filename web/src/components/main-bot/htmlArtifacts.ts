import { useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";
import type { ReviewLine } from "./reviewModel";

export function usePreviewText() {
  const { language } = useUiPreferences();
  return (zh: string, en: string) => language === "zh-CN" ? zh : en;
}

type Document = { id: string; source: string; title: string; filename: string };
type Part = string | Document;
type Mode = "preview" | "source";
export type OpenArtifact = (doc: Document, mode: Mode) => void;

export function documentTitle(source: string, fallback: string) {
  return /<title\b[^>]*>([^<]{1,256})<\/title>/i.exec(source)?.[1].trim() || fallback;
}

// Only replace whole, complete fences. Keep surrounding Markdown and the original line endings.
export function splitArtifacts(text: string, reply: string): Part[] {
  const fence = /^ {0,3}(\x60{3,}|~{3,})([^\r\n]*)(?:\r?\n|$)/gm;
  const parts: Part[] = [];
  let start = 0, index = 0;
  let open: RegExpExecArray | null;
  while ((open = fence.exec(text))) {
    const close = new RegExp("^ {0,3}" + open[1][0] + "{" + open[1].length + ",}[ \\t]*(?:\\r?\\n|$)", "gm");
    close.lastIndex = fence.lastIndex;
    const end = close.exec(text);
    if (!end) break;
    const lang = open[2].trim().toLowerCase();
    const source = text.slice(fence.lastIndex, end.index).replace(/\r?\n$/, "");
    fence.lastIndex = close.lastIndex;
    if (!/^(?:htm|html|svg)$/.test(lang) || !source.trim()) continue;
    const intro = text.slice(start, open.index);
    if (intro) parts.push(intro);
    // A basename mentioned directly before the fence is a download hint, never a file path.
    const hint = /\x60([a-z0-9_-][a-z0-9_.-]{0,100}\.(?:html?|svg))\x60[^\x60\n]{0,60}\s*$/i.exec(intro.slice(-180))?.[1];
    index++;
    const filename = hint && (lang === "svg") === /\.svg$/i.test(hint) ? hint :
      (index === 1 ? "index" : "preview-" + index) + "." + lang;
    parts.push({ id: reply + "#" + index, filename, source, title: documentTitle(source, filename) });
    start = close.lastIndex;
  }
  if (start < text.length) parts.push(text.slice(start));
  return parts;
}

type History = { doc: Document; revisions: string[] };
type Library = { scope: string; items: History[]; id?: string; mode?: Mode; generation: number };

// Local copies belong to one reply and checkout. No disk writes or implicit version selection by title.
export function useHtmlArtifacts(scope: string, show: () => void) {
  const empty = { scope, items: [], generation: 0 };
  const [state, set] = useState<Library>(empty);
  const current: Library = state.scope === scope ? state : empty;
  if (state.scope !== scope) set(empty);
  const active = current.items.find(item => item.doc.id === current.id);
  const open: OpenArtifact = (doc, mode) => {
    const previous = current.items.find(item => item.doc.id === doc.id);
    const item = previous?.doc.source === doc.source ? previous : { doc, revisions: [doc.source] };
    const items = [...current.items.filter(entry => entry.doc.id !== doc.id), item];
    set({ scope, items, id: doc.id, mode, generation: current.generation + 1 });
    show();
  };
  function save(source: string) {
    set(prev => {
      if (prev.scope !== scope || prev.generation !== current.generation) return prev;
      if (!active) {
        const filename = "index.html";
        const doc = { id: "paste", source, filename, title: documentTitle(source, filename) };
        return { ...prev, id: doc.id, items: [{ doc, revisions: [source] }] };
      }
      return { ...prev, items: prev.items.map(item => item === active ?
        { ...item, revisions: [...item.revisions, source] } : item) };
    });
  }
  return { active, open, save, mode: current.mode, key: JSON.stringify([scope, current.generation]) };
}
export type HtmlArtifacts = ReturnType<typeof useHtmlArtifacts>;

// Keep large or unrelated documents out of the quadratic comparison path.
export function changes(before: string, after: string): ReviewLine[] {
  const a = before.split("\n"), b = after.split("\n");
  let i = 0, n = a.length, m = b.length;
  while (i < n && i < m && a[i] === b[i]) i++;
  let j = i;
  while (i < n && i < m && a[n - 1] === b[m - 1]) { n--; m--; }
  const width = m - j + 1, offset = i * width + j;
  const at = (x: number, y: number) => x * width + y - offset;
  const table = at(n, m) < 300_000 ? new Uint32Array(at(n, m) + 1) : null;
  if (table) {
    for (let x = n - 1; x >= i; x--) {
      for (let y = m - 1; y >= j; y--) {
        table[at(x, y)] = a[x] === b[y] ? table[at(x + 1, y + 1)] + 1 :
          Math.max(table[at(x + 1, y)], table[at(x, y + 1)]);
      }
    }
  }
  const rows: ReviewLine[] = [];
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { i++; j++; continue; }
    const del = i < n && (!table || j >= m || table[at(i + 1, j)] >= table[at(i, j + 1)]);
    const line = del ? i++ : j++;
    rows.push({ file: "", kind: del ? "del" : "add", side: del ? "old" : "new",
      lineNumber: line + 1, text: (del ? "- " : "+ ") + (del ? a : b)[line] });
  }
  return rows;
}
