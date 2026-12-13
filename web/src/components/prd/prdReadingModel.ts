import { markdownHeadings } from "../channel/prdMarkdownViews.js";
import { prdMarkdownPages } from "../channel/prdMarkdownPages.js";

export type PrdQuote = {
  section: string;
  text: string;
  digest: string;
  view: string;
  start: number;
  end: number;
};

export type PrdSection = {
  id: number;
  title: string;
  page: number;
  line: number;
  content: string;
  plain: boolean;
};

export type PrdChange = { line: number; removed: string[]; added: string[] };

/** Page first to preserve the shared parser limits, especially for indivisible tables/fences. */
export function prdSections(markdown: string, title: string): PrdSection[] {
  const sections: PrdSection[] = [];
  let line = 1;
  for (const [page, { content, plain }] of prdMarkdownPages(markdown).entries()) {
    const headings = plain ? [] : markdownHeadings(content);
    const level = headings.some(h => h.level === 2) ? 2 : headings[0]?.level;
    const starts = headings.filter(h => h.level === level || h.level === 1);
    if (!starts.length || starts[0].start !== 0) starts.unshift({ title, start: 0, level: 0 });
    for (const [index, heading] of starts.entries()) {
      const body = content.slice(heading.start, starts[index + 1]?.start);
      // An initial document title is not the first numbered section.
      const intro = !sections.length && heading.level < 2 && level === 2;
      const id = sections.length ? sections[sections.length - 1].id + 1 : intro ? 0 : 1;
      sections.push({ id, title: heading.title, content: body, plain, line, page });
      line += body.split("\n").length - 1;
    }
  }
  return sections;
}

/** Resolve the existing audience projection back to its source sections in document order.
 * Keep section numbers stable for quotes even if the audience only sees sections 3 and 7. */
export function prdAudienceSections(full: PrdSection[], markdown: string, title: string): PrdSection[] {
  let offset = 0;
  let previousPage = -1;
  let page = -1;
  const visible: PrdSection[] = [];
  for (const section of full) {
    if (!markdown.startsWith(section.content, offset)) continue;
    if (previousPage !== section.page) page++;
    previousPage = section.page;
    visible.push({ ...section, page });
    offset += section.content.length;
  }
  // Keep the projection exact even for documents with unusual mixed heading levels.
  return visible.length && offset === markdown.length ? visible : prdSections(markdown, title);
}

/** Map the verified unified diff to the *new* text. Keep deletion-only hunks too. */
export function prdChanges(diff: string, sections: PrdSection[]): Map<number, PrdChange[]> {
  const changes = new Map<number, PrdChange[]>();
  let line = 0;
  let index = 0;
  let active: PrdChange | undefined;
  for (const row of diff.split("\n")) {
    const hunk = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@/.exec(row);
    if (hunk) {
      line = Number(hunk[1]) + (hunk[2] === "0" ? 1 : 0);
      active = undefined;
      continue;
    }
    if (!line) continue;
    if (row.startsWith(" ")) {
      line++;
      active = undefined;
      continue;
    }
    if (row[0] !== "+" && row[0] !== "-") continue;
    while (sections[index + 1]?.line <= line) {
      index++;
      active = undefined;
    }
    if (!active) {
      const { id } = sections[index];
      const group = changes.get(id) ?? [];
      active = { line, removed: [], added: [] };
      group.push(active);
      changes.set(id, group);
    }
    if (row.startsWith("+")) {
      active.added.push(row.slice(1));
      line++;
    } else {
      active.removed.push(row.slice(1));
    }
  }
  return changes;
}
