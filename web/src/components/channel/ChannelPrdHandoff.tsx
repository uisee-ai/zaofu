import { useEffect, useRef, type ReactNode } from "react";
import { ArrowUpRight, CheckCircle2, FileText, Pin } from "lucide-react";
import { flowText, FLOW_LABELS, type ChannelFlow } from "./channelFlow";
import { useTeamText } from "../main-bot/useAgentTeam";
import { channelLabel } from "./ChannelCurrent";
import "./ChannelPrdReview.css";

export function ChannelPrdHandoff({ flow, expanded, stale, onDetails, children }: {
  flow: ChannelFlow; expanded: boolean; stale: boolean; onDetails: () => void; children: ReactNode;
}) {
  const l = useTeamText();
  const anchor = useRef<HTMLElement>(null);
  const summary = flowText(flow.latest?.summary);
  const focus = () => {
    const node = anchor.current;
    if (!node || node.querySelector("dialog:modal")) return;
    node.scrollIntoView({ block: "start", inline: "nearest" });
    if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      node.animate([{ outlineColor: "var(--brand)" }, { outlineColor: "transparent" }], 1100);
    }
  };
  useEffect(() => {
    if (!expanded) return;
    const frame = requestAnimationFrame(focus);
    window.addEventListener("zf:prd-reader-focus", focus);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("zf:prd-reader-focus", focus);
    };
  }, [expanded, stale, flow.hasArtifact]);
  return <section className="prd-response" ref={anchor} aria-label="PRD 评审"
    data-testid={flow.hasArtifact ? "channel-prd-handoff" : undefined}>
    {stale ? <div className="prd-brief" role="status">
      <span>这条评审链接已失效，请核对新版本后再决定。</span>
      <button type="button" className="icon-button" onClick={onDetails}>查看当前 PRD</button>
    </div> : expanded ? children : <div className="prd-brief">
      <span className="prd-glyph">{flow.ready ? <CheckCircle2 size={20}/> : <FileText size={20}/>}</span>
      <div className="prd-summary">
        <strong>PRD · v{flow.revision} · {l(channelLabel(flow.statuses.prd, true), flow.statuses.prd)}</strong>
        <p>{summary || (flow.ready ? "已确认，可继续规划任务。" : "查看需求文档及评审结论")}</p>
      </div>
      <button className="icon-button" type="button" onClick={onDetails}>
        {l("预览", "Preview")} <ArrowUpRight size={14} />
      </button>
    </div>}
  </section>;
}

export function ChannelDocumentIndex({ flow, onDetails, pins }: {
  flow: ChannelFlow; onDetails: () => void; pins: string[];
}) {
  const l = useTeamText();
  const label = (value: string) => l(channelLabel(value, true), value);
  return <section className="prd-index" aria-label={l("话题概览", "Topic overview")}>
    <div><span>{l("当前阶段", "Current stage")}</span><strong>{label(FLOW_LABELS[flow.current])} · {label(flow.statuses[flow.current])}</strong></div>
    {flow.hasArtifact && <button type="button" data-testid="channel-prd-index" onClick={onDetails}>
      <FileText size={16}/><strong>PRD · v{flow.revision}</strong>
      <span>{label(flow.statuses.prd)}</span><ArrowUpRight size={14}/>
    </button>}
    {pins.length > 0 && <details><summary><Pin size={14}/> {l("已置顶", "Pinned")} · {pins.length}</summary>
      {pins.map((text, i) => <p key={i}>{text}</p>)}</details>}
  </section>;
}
