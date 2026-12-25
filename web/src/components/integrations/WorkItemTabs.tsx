import { Boxes, CircleDot, GitBranch } from "lucide-react";
import { useTr } from "./api";
import "./workItems.css";

type Section = "issues" | "features" | "workflows";

export function WorkItemTabs({ active, counts, onOpenPage }: {
  active: Section;
  counts: Partial<Record<Section, number>>;
  onOpenPage: (page: Section) => void;
}) {
  const t = useTr();
  const sections = [
    ["issues", CircleDot, t("工单", "Issues")],
    ["features", Boxes, t("功能", "Features")],
    ["workflows", GitBranch, t("工作流", "Workflows")],
  ] as const;
  return <nav className="wi-tabs" aria-label={t("工作项", "Work items")}>
    {sections.map(([id, Icon, label]) =>
      <button key={id} aria-pressed={id === active} onClick={() => id !== active && onOpenPage(id)}>
        <Icon size={15} />{label} {counts[id] != null && <span>{counts[id]}</span>}
      </button>)}
  </nav>;
}
