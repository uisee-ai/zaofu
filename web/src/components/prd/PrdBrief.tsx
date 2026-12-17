import { ArrowUpRight, ChevronRight, GitBranch, FileText } from "lucide-react";
import type { MainBotPrdPreviewDoc } from "../../api/mainBotClient";
import { DocumentMarkdown } from "../agent-session/DocumentMarkdown";
import { buildPrdBrief, cleanHeading, sectionText, type BriefItem } from "./prdBrief";
import type { PrdSection } from "./prdReadingModel";
import "./PrdBrief.css";

interface Props {
  model: NonNullable<ReturnType<typeof buildPrdBrief>>;
  doc: MainBotPrdPreviewDoc;
  zh: boolean;
  changes: number;
  definitions: string;
  onSource: (section: PrdSection) => void;
  onDiff: () => void;
}

export function PrdBrief({ model, doc, zh, changes, definitions, onSource, onDiff }: Props) {
  const { rules, checks, examples, constraints, byCode, goal } = model;
  const counts: [BriefItem[], string][] = [
    [rules, zh ? "业务规则" : "Business rules"],
    [checks, zh ? "验收条件" : "Acceptance criteria"],
    [examples, zh ? "失败反例" : "Failure cases"],
  ];
  const lead = sectionText(goal).split("\n")[0].replace(/，(?:其中)?包含[：:]$/, "。");
  const render = (text: string) => <DocumentMarkdown content={text} definitions={definitions} />;
  const source = (s: PrdSection) => <button type="button" className="pb-open" onClick={() => onSource(s)}>
    {zh ? "定位原文" : "View source section"} <ArrowUpRight size={14} />
  </button>;
  const openItem = (id: string, origin: HTMLElement) => {
    const target = Array.from(origin.closest("article")?.querySelectorAll<HTMLDetailsElement>("details[data-code]") ?? [])
      .find(node => node.dataset.code === id);
    if (target) {
      target.open = true;
      target.querySelector("summary")?.focus({ preventScroll: true });
      target.scrollIntoView({ block: "start" });
    }
  };
  const list = (items: BriefItem[]) => <div className="pb-list">{items.map(item => {
    const related = item.code.startsWith("AC-") ? item.links :
      checks.filter(check => check.links.includes(item.code)).map(check => check.code);
    return <details key={item.code} data-code={item.code}>
      <summary><code>{item.code}</code><strong>{item.label}</strong>
        <ChevronRight size={16} aria-hidden="true" />
      </summary>
      <div className="pb-detail">
        {render(item.body)}
        <div className="pb-related">{related.length > 0 && <span>{zh ? "关联条目" : "References"}</span>}
          {related.map(code => byCode.has(code)
            ? <button type="button" key={code} onClick={event => openItem(code, event.currentTarget)}>{code}</button>
            : <span key={code} className="prd-focus-warning">{code} · {zh ? "未找到" : "Missing"}</span>)}
          {source(item.source)}
        </div>
      </div>
    </details>;
  })}</div>;
  return <div className="pb">
    <div className="pb-caption"><FileText size={15} /> PRD　/　v{doc.revision}
      {changes > 0 && <button type="button" onClick={onDiff}>{zh ? "查看变更" : "View changes"} · {changes} <ArrowUpRight size={14} /></button>}
    </div>
    <h1>{doc.title}</h1>
    <div className="pb-lead">{render(lead)}</div>
    <div className="pb-counts">
      {counts.map(([rows, label]) => {
          return rows.length > 0 && <button type="button" key={label} onClick={e => openItem(rows[0].code, e.currentTarget)}>
            <b>{rows.length}</b>{label}
          </button>;
        })}
    </div>
    <details className="pb-scope"><summary>{zh ? "查看交付范围与目标" : "Goals and scope"}</summary>
      {render(sectionText(goal))}{source(goal)}
    </details>
    <h2>{zh ? "核心业务规则" : "Business rules"}</h2>{list(rules)}
    <h2>{zh ? "验收条件" : "Acceptance criteria"}</h2>
    <p className="pb-hint">{zh ? "展开查看预期结果与关联规则。验收结果以执行证据为准。" : "Expand to see expectations and references. Execution evidence determines acceptance."}</p>
    {list(checks)}
    {examples.length > 0 && <><h2>{zh ? "失败反例" : "Failure cases"}</h2>{list(examples)}</>}
    {constraints.map(s => <div key={s.id} className="pb-limit">
      <h2>{cleanHeading(s.title)}</h2>{render(sectionText(s))}{source(s)}
    </div>)}
    <div className="pb-handoff">
      <h2><GitBranch size={18}/>{zh ? "Agent 交接依据" : "Agent handoff"}</h2>
      <p>{zh ? "本页按编号索引当前版本。复制和交接使用完整 PRD，包含未在概览展开的数据、来源和约束。" :
        "This index links entries in the current revision. Copy and handoff use the complete PRD, including data, sources and constraints."}</p>
      <code>{doc.source_path || doc.artifact_ref}</code><code>{doc.artifact_digest}</code>
    </div>
  </div>;
}
