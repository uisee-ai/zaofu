import type { PrdSection } from "./prdReadingModel";

export type BriefItem = {
  code: string;
  label: string;
  body: string;
  links: string[];
  source: PrdSection;
};

export function cleanHeading(title: string) {
  return title.replace(/^\s*\d+(?:\.\d+)*[.、)]\s*/, "");
}

export function sectionText(section: PrdSection) {
  return section.content.replace(/^#{1,6}\s+[^\n]*\n?/, "").trim();
}

// Only explicit identifiers are indexed. Prose, code blocks, and unstructured
// documents retain the existing complete reader without inferred links.
function unpack(section: PrdSection): BriefItem[] {
  if (section.plain) return [];
  const rows: BriefItem[] = [];
  let fence = "";
  for (const line of sectionText(section).split("\n")) {
    const marker = /^ {0,3}(`{3,}|~{3,})/.exec(line)?.[1];
    const wasFenced = Boolean(fence);
    if (marker && !wasFenced) fence = marker;
    const m = !fence && /^(?:[-*+]\s+|#{1,6}\s+|\d+\.\s+)?(?:\*\*)?((?:BR|CE|AC)-\d+)\b(.*)$/i.exec(line);
    if (m) {
      const raw = m[2].trim();
      const end = line.includes("**" + m[1]) ? raw.indexOf("**") : -1;
      const text = end >= 0 ? raw.slice(0, end) : raw.split(/[：:]/, 1)[0];
      const body = raw.slice(text.length + (end >= 0 ? 2 : 0)).replace(/^\s*[：:]\s*/, "");
      const links = Array.from(new Set(text.toUpperCase().match(/\b(?:BR|CE)-\d+\b/g) || []));
      const label = text.replace(/^[（(](?:关联|相关|refs?\b)[^）)]*[）)]/i, "").trim();
      rows.push({ code: m[1].toUpperCase(), label: label || text.trim() || body, body, links, source: section });
    } else if (rows.length) rows[rows.length - 1].body += "\n" + line;
    if (wasFenced && marker && marker[0] === fence[0] && marker.length >= fence.length && line.trim() === marker) fence = "";
  }
  return rows;
}

export function buildPrdBrief(sections: PrdSection[]) {
  const goal = sections.find(s => /^(?:目标|业务目标|交付范围|需求背景|goals?\b|scope\b|objectives?\b)/i.test(cleanHeading(s.title)));
  if (!goal || goal.plain || !sectionText(goal)) return null;
  const items = sections.flatMap(unpack);
  const rules = items.filter(x => x.code.startsWith("BR-"));
  const checks = items.filter(x => x.code.startsWith("AC-"));
  const examples = items.filter(x => x.code.startsWith("CE-"));
  const byCode = new Map(items.map(x => [x.code, x]));
  if (!rules.length || !checks.length || items.some(item => !item.label) || byCode.size !== items.length) return null;
  const constraints = sections.filter(s => /非目标|范围外|执行约束|待确认|待决|未决|non[- ]goals|out of scope|open questions|constraints/i.test(s.title));
  return { goal, rules, checks, examples, constraints, byCode };
}
